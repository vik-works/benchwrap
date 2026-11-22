#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
#
# SPDX-License-Identifier: Apache-2.0

# Builds benchwrap-reporter in a pinned Go container (no Go needed on the host):
#   core/reporter/build.sh          vet, test, then build core/reporter/build/benchwrap-reporter (static, linux/amd64)
#   core/reporter/build.sh test     vet and test only
# GOARCH=arm64 core/reporter/build.sh  for another architecture. The binary is not committed (build/ is ignored).
set -euo pipefail
HERE=$(cd "$(dirname "$0")" && pwd)
# golang:1.27.3-alpine (released 2026-11-05), pinned by digest (linux/amd64)
IMAGE=${GO_IMAGE:-docker.io/library/golang:1.27.3-alpine@sha256:fa3d596898d9f126af7c01d14ee7597bab3f39cccf392ef36b69fe77cd681f18}
run() {
  podman run --rm --network=none -v "$HERE":/src:Z -w /src \
    -e CGO_ENABLED=0 -e TARGET_ARCH="${GOARCH:-amd64}" -e GOFLAGS=-mod=mod -e GOCACHE=/tmp/gocache \
    -e GOTOOLCHAIN=local -e GOPROXY=off -e GOTELEMETRY=off \
    "$IMAGE" sh -c "$1"
}
if [ "${1:-}" = test ]; then
  run 'go vet ./... && go test -count=1 ./...'
  exit
fi
run 'go vet ./... && go test -count=1 ./... && mkdir -p build &&
  GOOS=linux GOARCH=$TARGET_ARCH go build -trimpath -buildvcs=false -ldflags="-s -w -buildid=" -o build/benchwrap-reporter . && ls -l build/benchwrap-reporter'
