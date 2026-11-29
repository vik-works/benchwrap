#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
#
# SPDX-License-Identifier: Apache-2.0

# BenchWrap in one container (Dockerfile.app): one Capella model in the browser on :8080.
#
#   /models               a Capella project (a folder with .project and an .aird), or a folder of them;
#                         nothing mounted: Capella's In-Flight Entertainment System sample
#   BENCHWRAP_MODEL       which project of a folder (its folder name); default: the first
#   /work                 where the model is edited: a copy of the project, a git repository with an "Import"
#                         commit and then one commit per change. Mount a volume here to keep it between runs (a
#                         copy that is already there is continued, never overwritten).
#   BENCHWRAP_IN_PLACE=1  edit the mounted project itself instead of a copy (mount it writable). If it is a git
#                         repository, the history goes on a branch "benchwrap"; that needs a clean working tree.
#   AGENT_BASE_URL, AGENT_MODEL, AGENT_API_KEY   the assistant's endpoint (any OpenAI-compatible one); off without
#   PORT                  default 8080
set -euo pipefail
PORT=${PORT:-8080}
SRC=/models
WORK=${BENCHWRAP_WORK:-/work}
log() { echo "benchwrap: $*" >&2; }

# --- which project
projects=()
if [ -f "$SRC/.project" ]; then
  projects=("$SRC")
else
  while IFS= read -r -d '' p; do projects+=("$(dirname "$p")"); done \
    < <(find "$SRC" -mindepth 2 -maxdepth 2 -name .project -print0 2>/dev/null | sort -z)
fi
if [ ${#projects[@]} -eq 0 ]; then
  sample=$(find /opt/capella-samples -name 'IFE*.zip' | head -1)
  [ -n "$sample" ] || { log "no Capella project under $SRC, and no sample in this image"; exit 1; }
  log "no project under $SRC: opening Capella's sample (In-Flight Entertainment System)"
  rm -rf /tmp/sample && mkdir -p /tmp/sample && unzip -q "$sample" -d /tmp/sample
  projects=("$(dirname "$(find /tmp/sample -mindepth 2 -maxdepth 2 -name .project | head -1)")")
  BENCHWRAP_IN_PLACE=0
fi
pick=${projects[0]}
if [ -n "${BENCHWRAP_MODEL:-}" ]; then
  pick=
  for p in "${projects[@]}"; do [ "$(basename "$p")" = "$BENCHWRAP_MODEL" ] && pick=$p; done
  [ -n "$pick" ] || { log "no project \"$BENCHWRAP_MODEL\" under $SRC; there are: $(for p in "${projects[@]}"; do printf '"%s" ' "$(basename "$p")"; done)"; exit 1; }
elif [ ${#projects[@]} -gt 1 ]; then
  log "${#projects[@]} projects under $SRC, opening \"$(basename "$pick")\" (choose with -e BENCHWRAP_MODEL=<folder name>)"
fi
aird=$(find "$pick" -maxdepth 1 -name '*.aird' | sort | head -1)
[ -n "$aird" ] || { log "no .aird in \"$pick\""; exit 1; }
# the Eclipse project's name (the model handle's first segment) is the one in .project, not the folder's
pname=$(sed -n 's:.*<name>\(.*\)</name>.*:\1:p' "$pick/.project" | head -1)
[ -n "$pname" ] || pname=$(basename "$pick")

# --- where it is edited
if [ "${BENCHWRAP_IN_PLACE:-0}" = 1 ]; then
  dir=$pick
  [ -w "$dir" ] || { log "BENCHWRAP_IN_PLACE=1 needs the project mounted writable"; exit 1; }
  if git -C "$dir" rev-parse --git-dir >/dev/null 2>&1; then
    [ -z "$(git -C "$dir" status --porcelain)" ] || { log "$dir has uncommitted changes: commit or stash them first"; exit 1; }
    git -C "$dir" checkout -q -B benchwrap
    log "editing $dir in place, history on its branch \"benchwrap\""
  fi
else
  dir=$WORK/$(basename "$pick")
  if [ -d "$dir" ]; then
    log "continuing the copy in $dir"
  else
    mkdir -p "$WORK" && cp -a "$pick" "$dir"
    rm -rf "$dir/.git"
    log "working on a copy in $dir (your files stay as they are)"
  fi
fi
if ! git -C "$dir" rev-parse --git-dir >/dev/null 2>&1; then
  # the sample ships CRLF and Capella writes LF: normalise in the repository, or the first save rewrites every line
  printf '*.capella text eol=lf\n*.capellafragment text eol=lf\n*.aird text eol=lf\n*.airdfragment text eol=lf\n*.afm text eol=lf\n' \
    > "$dir/.gitattributes"
  git -C "$dir" init -q && git -C "$dir" add -A
  git -C "$dir" -c user.name=Import -c user.email=import@localhost commit -qm "Import $pname"
fi

# --- the puppet (headless Capella) on 127.0.0.1:8642, then the backend with the web UI
/entrypoint.sh > /tmp/puppet.log 2>&1 &
puppet=$!
trap 'kill $puppet 2>/dev/null || true' EXIT
for _ in $(seq 180); do curl -sf localhost:8642/health >/dev/null && break
  kill -0 $puppet 2>/dev/null || { log "Capella stopped:"; tail -30 /tmp/puppet.log >&2; exit 1; }; sleep 1; done
curl -sf localhost:8642/health >/dev/null || { log "Capella did not come up:"; tail -30 /tmp/puppet.log >&2; exit 1; }
log "Capella is up; opening $pname (this takes a moment for a large model)"
export PUPPET_URL=http://127.0.0.1:8642 PUPPET_PROJECT=$dir PUPPET_MODEL_DIR=$dir
export PUPPET_MODEL="/$pname/$(basename "$aird")"
export BENCHWRAP_DIST=/opt/benchwrap/core/app/frontend/dist
cd /opt/benchwrap/core/app/backend
log "open http://localhost:$PORT"
.venv/bin/uvicorn benchwrap.main:app --host 0.0.0.0 --port "$PORT" --no-access-log &
backend=$!
trap 'kill $backend $puppet 2>/dev/null || true' EXIT TERM INT
wait -n $backend $puppet
