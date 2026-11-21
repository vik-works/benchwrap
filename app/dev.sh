#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
#
# SPDX-License-Identifier: Apache-2.0

# Start the UI against a running puppet (default http://localhost:8642, e.g. `scripts/fresh.sh pm-app 8642 workbench`).
# backend: FastAPI on :8710, frontend: Vite on :5173 (proxies /api to the backend). Ctrl-C stops both.
set -euo pipefail
cd "$(dirname "$0")"
(cd backend && uv run uvicorn capella_app.main:app --port 8710) &
BACK=$!
trap 'kill $BACK 2>/dev/null' EXIT
cd frontend && { [ -d node_modules ] || npm install; } && npx vite --port 5173 --strictPort
