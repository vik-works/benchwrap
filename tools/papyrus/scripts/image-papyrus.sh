#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
#
# SPDX-License-Identifier: Apache-2.0

# Build the Papyrus puppet image (locally with podman or docker).
#   tools/papyrus/scripts/image-papyrus.sh                          # -> papyrus-puppet:latest
#   TAG=papyrus-puppet:next tools/papyrus/scripts/image-papyrus.sh
# Extra arguments go to the build command. vendor/downloads, if present, is a local cache of the pinned downloads.
set -euo pipefail
cd "$(dirname "$0")/../../.."
ENGINE=${ENGINE:-$(command -v podman || command -v docker)}
args=(
  -f tools/papyrus/docker/Dockerfile
  # javac compiles against ~1,900 Papyrus jars and keeps them all open; build steps default to 1024 files
  --ulimit nofile=65536:65536
  --build-arg "REVISION=$(git rev-parse HEAD 2>/dev/null || echo unknown)"
  --build-arg "VERSION=${VERSION:-dev}"
)
if [ -d vendor/downloads ]; then
  args+=(--build-context downloads=vendor/downloads)
fi
exec "$ENGINE" build "${args[@]}" -t "${TAG:-papyrus-puppet:latest}" "$@" .
