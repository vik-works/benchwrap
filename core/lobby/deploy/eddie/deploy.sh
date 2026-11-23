#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
#
# SPDX-License-Identifier: Apache-2.0

# Deploy the demo lobby to eddie (sandbox.vik.works/benchwrap/), from a rig checkout.
#   core/lobby/deploy/eddie/deploy.sh            code + frontend + router deps + venvs, restart the lobby
#   core/lobby/deploy/eddie/deploy.sh --images   also load capella-puppet:latest and papyrus-puppet:latest into benchwrap's podman
#   core/lobby/deploy/eddie/deploy.sh --models   also (re)ship the pristine models (IFE prepared like fresh.sh)
#   core/lobby/deploy/eddie/deploy.sh --caddy    also install the Caddy snippets + sandbox-demo (keeps the switch states)
#   core/lobby/deploy/eddie/deploy.sh --reporter also build (podman, HEAD's core/reporter) and install the "Report an issue"
#                                                relay: /usr/local/lib/benchwrap-reporter/, the system unit
#                                                benchwrap-reporter; the operator creates its token and room id once
#                                                (core/reporter/SETUP.md)
#   core/lobby/deploy/eddie/deploy.sh --setup    first time: the service account, /srv dirs, egress firewall, slice limits
#   core/lobby/deploy/eddie/deploy.sh --force    deploy even while people are connected (it lists them and refuses
#                                                otherwise: the lobby restart stops their instances)
#
# Layout on eddie:
#   benchwrap            service account: nologin, no sudo, linger, own rootless podman (images, containers);
#                        owns only ~/state (instances, logs, the lobby switch) and its container storage
#   /srv/benchwrap       HEAD's tracked files, the built frontend, the router's node_modules, venvs on /usr/bin/python3.13
#   /srv/benchwrap-demo  catalog.toml + pristine models
#   (both /srv dirs belong to the deploying admin and are read-only for benchwrap: it cannot change its own code)
#   nftables             table inet benchwrap_egress: benchwrap may send on loopback only (no internet, LAN, WireGuard)
#   user-<uid>.slice     CPUWeight=30, MemoryMax=12G (rek and the rest of eddie win under load)
# Switches: `sudo sandbox-demo benchwrap on|off` (Caddy, the public path) and the lobby's own (off also stops instances):
#   sudo -u benchwrap BENCHWRAP_STATE=/home/benchwrap/state BENCHWRAP_LOBBY_PORT=8791 /srv/benchwrap/core/lobby/benchwrap-demo on|off|status
# Restarting the lobby stops running instances (users get the "stopped" banner; a new start resumes their kept work).
set -euo pipefail
HOST=${EDDIE:-eddie}
ROOT=$(git -C "$(dirname "$0")" rev-parse --show-toplevel)
HERE=$ROOT/core/lobby/deploy/eddie
cd "$ROOT"
images=0 models=0 caddy=0 setup=0 reporter=0 force=0
for a in "$@"; do case $a in --images) images=1;; --models) models=1;; --caddy) caddy=1;; --setup) setup=1;; --reporter) reporter=1;;
  --force) force=1;; *) echo "unknown option $a" >&2; exit 2;; esac; done

# who is connected: the lobby's state/sessions.json (private, refreshed every 2 s; older than a minute = lobby down)
sessions=$(ssh "$HOST" 'sudo cat /home/benchwrap/state/sessions.json 2>/dev/null' || true)
busy=$(python3 -c '
import json, sys, time
from datetime import datetime
try:
    d = json.loads(sys.argv[1])
except ValueError:
    sys.exit(0)
if time.time() - datetime.fromisoformat(d["at"]).timestamp() > 60:
    sys.exit(0)
for i in d["instances"]:
    if i["users"]:
        print(f"  {i["id"]}: {i["users"]} connected ({", ".join(i["names"])}), last activity {i["idleSeconds"]} s ago")
' "$sessions")
if [ -n "$busy" ]; then
  echo "connected now (the lobby restart stops their instances; their work is kept for a resume):"; echo "$busy"
  if [ $force = 0 ]; then echo "refusing: deploy later, or with --force (make deploy FORCE=1)" >&2; exit 1; fi
  echo "--force: deploying anyway"
fi
[ -z "$(git status --porcelain --untracked-files=no)" ] || echo "note: uncommitted changes are NOT deployed (HEAD is)"
AS_BW='sudo -u benchwrap env XDG_RUNTIME_DIR=/run/user/$(id -u benchwrap)'

if [ $setup = 1 ]; then
  scp -q "$HERE/nftables-benchwrap.nft" "$HOST":/tmp/nftables-benchwrap.nft
  ssh "$HOST" 'set -e; cd /tmp
    id benchwrap >/dev/null 2>&1 || sudo useradd --create-home --shell /usr/sbin/nologin --comment "benchwrap demo" benchwrap
    sudo chmod 700 /home/benchwrap && sudo loginctl enable-linger benchwrap
    sudo install -d -o "$USER" -g "$USER" -m 755 /srv/benchwrap /srv/benchwrap-demo
    if ! sudo nft list table inet benchwrap_egress >/dev/null 2>&1; then
      sudo nft -c -f nftables-benchwrap.nft && sudo nft -f nftables-benchwrap.nft
      sudo cp -a /etc/nftables.conf /etc/nftables.conf.pre-benchwrap
      grep -v "^# SPDX\|^#$" nftables-benchwrap.nft | sudo tee -a /etc/nftables.conf >/dev/null
      sudo nft -c -f /etc/nftables.conf
    fi
    rm nftables-benchwrap.nft
    sudo systemctl set-property "user-$(id -u benchwrap).slice" CPUWeight=30 MemoryMax=12G'
fi

# the version of what ships (HEAD), baked into the frontend and written to the tree as BUILD
BENCHWRAP_VERSION=$(python3 core/scripts/version.py --head); export BENCHWRAP_VERSION
(cd core/app/frontend && npm run build >/dev/null)
# HEAD's tracked files into a fresh tree (files deleted from the repo disappear); venvs are built there by the admin
# (benchwrap has no network) on the system Python, so nothing points into the admin's home
git archive --format=tar HEAD | ssh "$HOST" 'sudo rm -rf /srv/benchwrap.new && sudo install -d -o "$USER" -g "$USER" -m 755 /srv/benchwrap.new && tar -x -C /srv/benchwrap.new'
echo "$BENCHWRAP_VERSION" | ssh "$HOST" 'cat > /srv/benchwrap.new/BUILD'  # the version (the tree has no .git)
rsync -a core/app/frontend/dist/ "$HOST":/srv/benchwrap.new/core/app/frontend/dist/
rsync -a core/app/router/node_modules/ "$HOST":/srv/benchwrap.new/core/app/router/node_modules/
ssh "$HOST" 'chmod -R go+rX,go-w /srv/benchwrap.new'
scp -q "$HERE/catalog.toml" "$HOST":/srv/benchwrap-demo/catalog.toml

if [ $images = 1 ]; then
  for i in capella-puppet:latest papyrus-puppet:latest; do podman save "$i" | ssh "$HOST" "cd /tmp && $AS_BW podman load"; done
fi
if [ $models = 1 ]; then
  t=$(mktemp -d); trap 'rm -rf "$t"' EXIT
  cp -r "models/In-Flight Entertainment System" "$t/IFE"
  (cd "$t/IFE" && printf '*.capella text eol=lf\n*.capellafragment text eol=lf\n*.aird text eol=lf\n*.afm text eol=lf\n' > .gitattributes \
    && git init -q && git add -A && git -c user.name=Import -c user.email=import@puppet.local commit -qm "Import the IFE sample" \
    && git branch -M main)
  cp -r models/papyrus/SysMLDemo "$t/SysMLDemo"
  rsync -a --delete --chmod=Dgo+rx,Fgo+r "$t/" "$HOST":/srv/benchwrap-demo/pristine/
fi
if [ $caddy = 1 ]; then
  scp -q "$HERE"/caddy/*.caddy "$HERE/caddy/sandbox-demo" "$HERE/wake-rig1" "$HOST":/tmp/
  ssh "$HOST" 'set -e; cd /tmp; for f in fishermans-eyes.on fishermans-eyes.off benchwrap.on benchwrap.off; do
      sudo install -m 644 $f.caddy /etc/caddy/sandbox/$f.caddy; rm $f.caddy; done
    # the gateway of the assistant (a top-level site: 127.0.0.1:8085 -> giq on rig1, allowlisted)
    sudo install -m 644 llm-gateway.caddy /etc/caddy/llm-gateway.caddy; rm llm-gateway.caddy
    # its giq app key (usage per app): kept if there, else empty (anonymous) until the operator writes it
    sudo test -e /etc/caddy/llm-gateway.key.caddy || sudo install -o root -g caddy -m 640 /dev/null /etc/caddy/llm-gateway.key.caddy
    grep -q "^import /etc/caddy/llm-gateway.caddy" /etc/caddy/Caddyfile || {
      sudo cp -a /etc/caddy/Caddyfile /etc/caddy/Caddyfile.pre-llm-gateway
      printf "\n# benchwrap demo: the gateway of the assistant to the language model on rig1\nimport /etc/caddy/llm-gateway.caddy\n" | sudo tee -a /etc/caddy/Caddyfile >/dev/null; }
    [ -L /etc/caddy/sandbox/benchwrap.caddy ] || sudo ln -sfn benchwrap.off.caddy /etc/caddy/sandbox/benchwrap.caddy
    sudo install -m 755 sandbox-demo /usr/local/sbin/sandbox-demo; rm sandbox-demo
    sudo install -m 755 wake-rig1 /usr/local/bin/wake-rig1; rm wake-rig1  # wake the GPU box for the assistant
    sudo caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile && sudo systemctl reload caddy && sudo sandbox-demo status'
fi
if [ $caddy = 1 ]; then
  # the operator's activity report, with the other admin tools: sudo benchwrap-activity [--since YYYY-MM-DD] [--html f]
  scp -q core/lobby/benchwrap-activity "$HOST":/tmp/benchwrap-activity
  ssh "$HOST" 'sudo install -m 755 /tmp/benchwrap-activity /usr/local/sbin/benchwrap-activity; rm /tmp/benchwrap-activity'
fi

if [ $reporter = 1 ]; then
  # HEAD's sources, as for the rest; a static binary, so eddie needs no Go
  rt=$(mktemp -d)
  git archive --format=tar HEAD core/reporter | tar -x -C "$rt"
  GOARCH=${REPORTER_GOARCH:-amd64} "$rt/core/reporter/build.sh" >/dev/null
  scp -q "$rt/core/reporter/build/benchwrap-reporter" "$HERE/benchwrap-reporter.service" "$HOST":/tmp/
  rm -rf "$rt"
  ssh "$HOST" 'set -e; cd /tmp
    sudo install -d -o root -g root -m 755 /usr/local/lib/benchwrap-reporter /etc/benchwrap-reporter
    sudo install -o root -g root -m 755 benchwrap-reporter /usr/local/lib/benchwrap-reporter/benchwrap-reporter
    sudo install -o root -g root -m 644 benchwrap-reporter.service /etc/systemd/system/benchwrap-reporter.service
    rm benchwrap-reporter benchwrap-reporter.service
    sudo systemctl daemon-reload && sudo systemctl enable benchwrap-reporter
    if sudo test -s /etc/benchwrap-reporter/matrix-token && sudo test -s /etc/benchwrap-reporter/env; then
      sudo systemctl restart benchwrap-reporter
      for i in $(seq 10); do curl -sf localhost:8793/token >/dev/null && break; sleep 1; done
      if curl -sf localhost:8793/token >/dev/null; then echo "reporter: up"
      else sudo journalctl -u benchwrap-reporter -n 15 --no-pager >&2; exit 1; fi
    else
      echo "reporter: installed, not started: create /etc/benchwrap-reporter/matrix-token and env (core/reporter/SETUP.md)"
    fi'
fi

scp -q "$HERE/benchwrap-lobby.service" "$HOST":/tmp/benchwrap-lobby.service
ssh "$HOST" 'set -e; cd /tmp; U=$(id -u benchwrap)
  sudo install -d -o benchwrap -g benchwrap -m 700 /home/benchwrap/.config /home/benchwrap/.config/systemd /home/benchwrap/.config/systemd/user
  sudo install -o benchwrap -g benchwrap -m 644 benchwrap-lobby.service /home/benchwrap/.config/systemd/user/; rm benchwrap-lobby.service
  sudo systemctl --user -M benchwrap@ stop benchwrap-lobby 2>/dev/null || true
  sudo rm -rf /srv/benchwrap.old; if [ -d /srv/benchwrap ]; then sudo mv /srv/benchwrap /srv/benchwrap.old; fi; sudo mv /srv/benchwrap.new /srv/benchwrap
  # venvs at their final path (a venv bakes its own path into its scripts and its project link: never move one)
  for p in core/app/backend core/lobby; do
    (cd /srv/benchwrap/$p && UV_PYTHON_DOWNLOADS=never ~/.local/bin/uv sync -q --frozen --python /usr/bin/python3.13); done
  chmod -R go+rX,go-w /srv/benchwrap
  sudo systemctl --user -M benchwrap@ daemon-reload && sudo systemctl --user -M benchwrap@ enable --now benchwrap-lobby
  # a first install starts switched on; a lobby someone switched off stays off
  sudo test -e /home/benchwrap/state || sudo -u benchwrap env BENCHWRAP_STATE=/home/benchwrap/state BENCHWRAP_LOBBY_PORT=8791 /srv/benchwrap/core/lobby/benchwrap-demo on >/dev/null 2>&1 || true
  for i in $(seq 60); do curl -sf localhost:8791/lobby/api/health >/dev/null && break; sleep 1; done
  if ! curl -sf localhost:8791/lobby/api/health >/dev/null; then
    echo "lobby did not come up (old tree kept at /srv/benchwrap.old):" >&2
    sudo journalctl _UID=$U -n 15 --no-pager >&2; exit 1
  fi
  curl -s localhost:8791/lobby/api/models | head -c 300; echo; sudo rm -rf /srv/benchwrap.old'
