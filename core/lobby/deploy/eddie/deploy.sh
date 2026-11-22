#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
#
# SPDX-License-Identifier: Apache-2.0

# Deploy the demo lobby to eddie (sandbox.vik.works/benchwrap/), from a rig checkout.
#   core/lobby/deploy/eddie/deploy.sh            code + frontend + router deps, restart the lobby
#   core/lobby/deploy/eddie/deploy.sh --images   also ship capella-puppet:latest and papyrus-puppet:latest
#   core/lobby/deploy/eddie/deploy.sh --models   also (re)ship the pristine models (IFE prepared like fresh.sh)
#   core/lobby/deploy/eddie/deploy.sh --caddy    also install the Caddy snippets + sandbox-demo (needs sudo there;
#                                                keeps the switch states; the demo stays as it was)
# On eddie: ~/benchwrap (tracked files of HEAD), ~/benchwrap-demo/{catalog.toml,pristine,state},
# systemd user unit benchwrap-lobby. Switches: `sudo sandbox-demo benchwrap on|off` (Caddy, the public path) and
# `~/benchwrap/core/lobby/benchwrap-demo on|off` (the lobby; off also stops the instances). Restarting the lobby
# stops running instances (users get the "stopped" banner and can start it again).
set -euo pipefail
HOST=${EDDIE:-eddie}
ROOT=$(git -C "$(dirname "$0")" rev-parse --show-toplevel)
HERE=$ROOT/core/lobby/deploy/eddie
cd "$ROOT"
images=0 models=0 caddy=0
for a in "$@"; do case $a in --images) images=1;; --models) models=1;; --caddy) caddy=1;;
  *) echo "unknown option $a" >&2; exit 2;; esac; done
[ -z "$(git status --porcelain --untracked-files=no)" ] || echo "note: uncommitted changes are NOT deployed (HEAD is)"

(cd core/app/frontend && npm run build >/dev/null)
ssh "$HOST" 'mkdir -p ~/benchwrap ~/benchwrap-demo ~/.config/systemd/user'
# HEAD's tracked files; files deleted from the repo are removed by a fresh unpack (venvs are rebuilt by uv sync)
git archive --format=tar HEAD | ssh "$HOST" 'rm -rf ~/benchwrap.new && mkdir ~/benchwrap.new && tar -x -C ~/benchwrap.new'
rsync -a core/app/frontend/dist/ "$HOST":benchwrap.new/core/app/frontend/dist/
rsync -a core/app/router/node_modules/ "$HOST":benchwrap.new/core/app/router/node_modules/
scp -q "$HERE/catalog.toml" "$HOST":benchwrap-demo/catalog.toml
scp -q "$HERE/benchwrap-lobby.service" "$HOST":.config/systemd/user/benchwrap-lobby.service

if [ $images = 1 ]; then
  for i in capella-puppet:latest papyrus-puppet:latest; do podman save "$i" | ssh "$HOST" podman load; done
fi
if [ $models = 1 ]; then
  t=$(mktemp -d); trap 'rm -rf "$t"' EXIT
  cp -r "models/In-Flight Entertainment System" "$t/IFE"
  (cd "$t/IFE" && printf '*.capella text eol=lf\n*.capellafragment text eol=lf\n*.aird text eol=lf\n*.afm text eol=lf\n' > .gitattributes \
    && git init -q && git add -A && git -c user.name=Import -c user.email=import@puppet.local commit -qm "Import the IFE sample" \
    && git branch -M main)
  cp -r models/papyrus/SysMLDemo "$t/SysMLDemo"
  rsync -a --delete "$t/" "$HOST":benchwrap-demo/pristine/
fi
if [ $caddy = 1 ]; then
  scp -q "$HERE"/caddy/*.caddy "$HERE/caddy/sandbox-demo" "$HOST":/tmp/
  ssh "$HOST" 'set -e; cd /tmp; for f in fishermans-eyes.on fishermans-eyes.off benchwrap.on benchwrap.off; do
      sudo install -m 644 $f.caddy /etc/caddy/sandbox/$f.caddy; rm $f.caddy; done
    [ -L /etc/caddy/sandbox/benchwrap.caddy ] || sudo ln -sfn benchwrap.off.caddy /etc/caddy/sandbox/benchwrap.caddy
    sudo install -m 755 sandbox-demo /usr/local/sbin/sandbox-demo; rm sandbox-demo
    sudo caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile && sudo systemctl reload caddy && sudo sandbox-demo status'
fi

ssh "$HOST" 'set -e; systemctl --user stop benchwrap-lobby 2>/dev/null || true
  rm -rf ~/benchwrap.old; [ -d ~/benchwrap ] && mv ~/benchwrap ~/benchwrap.old; mv ~/benchwrap.new ~/benchwrap
  systemctl --user daemon-reload && systemctl --user enable --now benchwrap-lobby
  for i in $(seq 120); do curl -sf localhost:8790/lobby/api/health >/dev/null && break; sleep 1; done
  curl -s localhost:8790/lobby/api/models | head -c 300; echo; rm -rf ~/benchwrap.old'
