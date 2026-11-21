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

exec /opt/papyrus/papyrus-desktop \
  -application benchwrap.papyrus.puppet.app \
  -data /workspace \
  -nosplash -consoleLog \
  "$@"
