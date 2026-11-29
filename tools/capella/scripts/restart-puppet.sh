#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
#
# SPDX-License-Identifier: Apache-2.0

# Restart a puppet container on its EXISTING scratch model (keeps the model, its git history and origin).
# Use after rebuilding the image. usage: tools/capella/scripts/restart-puppet.sh <name> <port> <mode>
set -euo pipefail
NAME=$1 PORT=$2 MODE=$3
SCR="${SCRATCH:-/tmp/claude-1000}/$NAME"
test -d "$SCR/IFE/.git" || { echo "no model at $SCR/IFE (use tools/capella/scripts/fresh.sh first)"; exit 1; }
docker rm -f "$NAME" >/dev/null 2>&1 || true
docker run -d --name "$NAME" -e PUPPET_MODE="$MODE" -p "$PORT:8642" -v "$SCR:/models" "${IMAGE:-capella-puppet}" >/dev/null 2>&1
for _ in $(seq 90); do curl -sf "localhost:$PORT/health" >/dev/null && break; sleep 2; done
curl -s -X POST "localhost:$PORT/import?path=%2Fmodels%2FIFE" >/dev/null
curl -s -X POST "localhost:$PORT/open?aird=%2FIn-Flight%20Entertainment%20System%2FIn-Flight%20Entertainment%20System.aird"; echo
