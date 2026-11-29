#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
#
# SPDX-License-Identifier: Apache-2.0

set -euo pipefail
export DISPLAY=:99
# A container restart keeps /tmp: drop the stale lock or Xvfb refuses to start ("server already active").
rm -f /tmp/.X99-lock /tmp/.X11-unix/X99
Xvfb :99 -screen 0 1920x1080x24 -nolisten tcp >/tmp/xvfb.log 2>&1 &
for _ in $(seq 50); do [ -e /tmp/.X11-unix/X99 ] && break; sleep 0.1; done
[ -e /tmp/.X11-unix/X99 ] || { echo "Xvfb did not start:"; cat /tmp/xvfb.log; exit 1; }

# Papyrus does not stop on SIGTERM by itself (podman/docker stop would wait and then SIGKILL): run it as a child and
# turn TERM/INT into the puppet's /shutdown (closes the workbench cleanly), then wait for it to exit.
/opt/papyrus/papyrus-desktop \
  -application benchwrap.papyrus.puppet.app \
  -data /workspace \
  -nosplash -consoleLog \
  "$@" &
child=$!
stop() {
  curl -s -m 5 -X POST "http://localhost:${PUPPET_PORT:-8642}/shutdown" >/dev/null 2>&1 || kill -TERM "$child" 2>/dev/null
  for _ in $(seq 80); do kill -0 "$child" 2>/dev/null || break; sleep 0.1; done
  kill -0 "$child" 2>/dev/null && kill -KILL "$child" 2>/dev/null
}
trap stop TERM INT
# wait returns early when a trapped signal arrives; wait again for the child's real exit status
wait "$child" || true
wait "$child" 2>/dev/null
