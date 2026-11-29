#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
#
# SPDX-License-Identifier: Apache-2.0

# Build the puppet image (locally with podman or docker, and in CI).
#   tools/capella/scripts/image.sh                         # -> capella-puppet:latest
#   TAG=capella-puppet:next tools/capella/scripts/image.sh
#   VERSION=0.1.0 TAG=ghcr.io/vik-works/benchwrap/puppet-capella:0.1.0 tools/capella/scripts/image.sh --build-arg DROPINS=PVMT
# Extra arguments go to the build command. vendor/downloads, if present, is a local cache of the pinned downloads.
set -euo pipefail
cd "$(dirname "$0")/../../.."
ENGINE=${ENGINE:-$(command -v podman || command -v docker)}
args=(
  -f tools/capella/docker/Dockerfile
  # javac compiles against ~1,550 Capella jars and keeps them all open; build steps default to 1024 files
  --ulimit nofile=65536:65536
  --build-arg "REVISION=$(git rev-parse HEAD)"
  --build-arg "VERSION=${VERSION:-dev}"
)
if [ -d vendor/downloads ]; then
  args+=(--build-context downloads=vendor/downloads)
fi
exec "$ENGINE" build "${args[@]}" -t "${TAG:-capella-puppet:latest}" "$@" .
