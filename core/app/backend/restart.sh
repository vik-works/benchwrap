#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
#
# SPDX-License-Identifier: Apache-2.0

# (Re)start ONE backend: the one on the given port (default 8710), leaving others (e.g. a test stack) alone.
#   core/app/backend/restart.sh                       # live: port 8710, puppet 8642, model /tmp/claude-1000/pm-app/IFE
#   PUPPET_URL=http://localhost:8643 PUPPET_MODEL_DIR=/tmp/claude-1000/pm-test/IFE core/app/backend/restart.sh 8711
# Settings: core/app/backend/benchwrap.env (see benchwrap.env.example), or BENCHWRAP_ENV=<file>.
# Only that port's server and its uv parent are stopped (by PID), so two historians never commit the same model.
set -euo pipefail
cd "$(dirname "$0")"
PORT=${1:-8710}
pids=$(ss -ltnpH "sport = :$PORT" 2>/dev/null | grep -o 'pid=[0-9]*' | cut -d= -f2 | sort -u || true)
for p in $pids; do
  parent=$(ps -o ppid= -p "$p" | tr -d ' ' || true)
  if [ -n "$parent" ] && ps -o args= -p "$parent" | grep -Eq '^uv run uvicorn (benchwrap|capella_app)'; then
    pids="$pids $parent"
  fi
done
if [ -n "${pids// /}" ]; then
  kill $pids 2>/dev/null || true
  for _ in $(seq 20); do
    alive=$(ps -o pid= -p ${pids// /,} 2>/dev/null || true)
    [ -z "$alive" ] && break
    sleep 0.25
  done
  [ -n "${alive:-}" ] && kill -9 $alive 2>/dev/null || true
fi
# deployment settings (benchwrap.env.example documents them); what the environment already sets wins
ENV_FILE=${BENCHWRAP_ENV:-benchwrap.env}
if [ -f "$ENV_FILE" ]; then
  while IFS='=' read -r key value; do
    if [[ -z "$key" || "$key" == \#* ]]; then continue; fi
    if [ -z "${!key+x}" ]; then export "$key=$value"; fi
  done < "$ENV_FILE"
fi
LOG=${BACKEND_LOG:-/tmp/claude-1000/backend-$PORT.log}
nohup uv run uvicorn benchwrap.main:app --port "$PORT" > "$LOG" 2>&1 &
for _ in $(seq 40); do curl -sf "localhost:$PORT/api/status" >/dev/null && break; sleep 0.5; done
curl -sf "localhost:$PORT/api/status" >/dev/null && echo "backend on :$PORT (log $LOG)" || { echo "backend on :$PORT did not come up; see $LOG"; exit 1; }
