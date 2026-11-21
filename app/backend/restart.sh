#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
#
# SPDX-License-Identifier: Apache-2.0

# (Re)start the backend on :8710, making sure no older instance survives (two historians would commit twice).
# Matches are anchored to the start of the command line, so the shell running this script is never matched.
cd "$(dirname "$0")"
PAT='^(uv run uvicorn capella_app|/\S+/app/backend/\.venv/bin/python \S+/bin/uvicorn capella_app)'
pkill -f "$PAT"; sleep 1; pkill -9 -f "$PAT"; sleep 0.5
nohup uv run uvicorn capella_app.main:app --port 8710 > "${BACKEND_LOG:-/tmp/claude-1000/backend.log}" 2>&1 &
for _ in $(seq 30); do curl -sf localhost:8710/api/status >/dev/null && break; sleep 0.5; done
echo "backend instances: $(pgrep -fc '^/\S+/app/backend/\.venv/bin/python \S+/bin/uvicorn capella_app')"
