#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
#
# SPDX-License-Identifier: Apache-2.0

# Build the one-container image (tools/capella/docker/Dockerfile.app) on top of a puppet image (image.sh).
#   tools/capella/scripts/image-app.sh                     # capella-puppet:latest -> benchwrap:latest
#   BASE=ghcr.io/vik-works/benchwrap/puppet-capella:0.3.0-capella-7.0.1 TAG=ghcr.io/vik-works/benchwrap:0.3.0 \
#     VERSION=0.3.0 tools/capella/scripts/image-app.sh
# Extra arguments go to the build command.
set -euo pipefail
cd "$(dirname "$0")/../../.."
ENGINE=${ENGINE:-$(command -v podman || command -v docker)}
exec "$ENGINE" build -f tools/capella/docker/Dockerfile.app \
  --build-arg "BASE=${BASE:-localhost/capella-puppet:latest}" \
  --build-arg "REVISION=$(git rev-parse HEAD)" \
  --build-arg "VERSION=${VERSION:-$(python3 core/scripts/version.py)}" \
  -t "${TAG:-benchwrap:latest}" "$@" .
