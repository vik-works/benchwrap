#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
#
# SPDX-License-Identifier: Apache-2.0

# Start a puppet container on a fresh scratch copy of the IFE model. usage: [IMAGE=capella-puppet:tag] tools/capella/scripts/fresh.sh <name> <port> <mode>
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../../.." && pwd)"
NAME=$1 PORT=$2 MODE=$3
SCR="${SCRATCH:-/tmp/claude-1000}/$NAME"
rm -rf "$SCR" && mkdir -p "$SCR"
cp -r "$ROOT/models/In-Flight Entertainment System" "$SCR/IFE"
# keep the project's real name: rich text and Sirius image styles use workspace paths ("<project>/images/...")
# git as historian (multiplayer M4): the model lives in a repo; the sample ships CRLF, the puppet writes LF, so normalize
# to LF in the repo or the first save would rewrite every line
( cd "$SCR/IFE" && printf '*.capella text eol=lf\n*.capellafragment text eol=lf\n*.aird text eol=lf\n*.afm text eol=lf\n' > .gitattributes \
  && git init -q && git add -A && git -c user.name="Import" -c user.email="import@puppet.local" \
     commit -qm "Import In-Flight Entertainment System sample" \
  && git branch -M main )
# a bare repo standing in for the team's shared remote (collab manager / GitLab): the historian pushes there
rm -rf "$SCR-origin.git" && git init -q --bare -b main "$SCR-origin.git" \
  && git -C "$SCR/IFE" remote add origin "$SCR-origin.git" && git -C "$SCR/IFE" push -q -u origin main
docker rm -f "$NAME" >/dev/null 2>&1 || true
docker run -d --name "$NAME" -e PUPPET_MODE="$MODE" -p "$PORT:8642" -v "$SCR:/models" "${IMAGE:-capella-puppet}" >/dev/null 2>&1
for _ in $(seq 90); do curl -sf "localhost:$PORT/health" >/dev/null && break; sleep 2; done
curl -s -X POST "localhost:$PORT/import?path=%2Fmodels%2FIFE" >/dev/null
curl -s -X POST "localhost:$PORT/open?aird=%2FIn-Flight%20Entertainment%20System%2FIn-Flight%20Entertainment%20System.aird"; echo
