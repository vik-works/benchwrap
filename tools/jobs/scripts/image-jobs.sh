#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
#
# SPDX-License-Identifier: Apache-2.0

# Build the intake image (locally with podman or docker): the sandbox jobs on uploaded files and importer plugins run
# in (benchwrap_jobs.container, BENCHWRAP_JOB_RUNNER=container). Not published: core/docs/licensing-and-releases.md.
#   tools/jobs/scripts/image-jobs.sh                                    # -> localhost/benchwrap-intake:latest
#   TAG=localhost/benchwrap-intake:dev PLUGIN_DIR=~/wheels PLUGINS="my-importer" tools/jobs/scripts/image-jobs.sh
# PLUGIN_DIR: a directory of wheels (and an optional requirements.txt) of the importer plugins to install; PLUGINS:
# pip requirements, resolved from PLUGIN_DIR first. Extra arguments go to the build command.
set -euo pipefail
cd "$(dirname "$0")/../../.."
ENGINE=${ENGINE:-$(command -v podman || command -v docker)}
empty=
if [ -n "${PLUGIN_DIR:-}" ]; then
  plugins=$PLUGIN_DIR
else
  empty=$(mktemp -d)
  trap 'rm -rf "$empty"' EXIT
  plugins=$empty
fi
args=(
  -f tools/jobs/Dockerfile
  --build-context "plugins=$plugins"
  --build-arg "PLUGINS=${PLUGINS:-}"
  --build-arg "REVISION=$(git rev-parse HEAD 2>/dev/null || echo unknown)"
  --build-arg "VERSION=${VERSION:-dev}"
)
"$ENGINE" build "${args[@]}" -t "${TAG:-localhost/benchwrap-intake:latest}" "$@" .
