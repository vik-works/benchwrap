# SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
#
# SPDX-License-Identifier: Apache-2.0

# BenchWrap in one container: the Capella puppet image plus the backend, the built web UI and the layout helpers.
# One model per container, served on :8080. Build from the repository root after the puppet image:
#   tools/capella/scripts/image-app.sh            (BASE=<puppet image>, TAG=<this image>)
# Run (see tools/capella/docker/serve.sh for the options):
#   podman run --rm -p 8080:8080 -v "$PWD/My Model:/models/My Model:ro" <image>

ARG BASE=localhost/capella-puppet:latest

# --- the web UI and the Node helpers (ELK layout, edge routing)
FROM docker.io/library/node:24-bookworm-slim AS web
ARG VERSION=dev
WORKDIR /src
COPY core/app/frontend/package.json core/app/frontend/package-lock.json core/app/frontend/
RUN cd core/app/frontend && npm ci --no-audit --no-fund
COPY core/app/router/package.json core/app/router/package-lock.json core/app/router/
RUN cd core/app/router && npm ci --omit=dev --no-audit --no-fund
COPY core/app/frontend core/app/frontend
COPY core/scripts core/scripts
RUN cd core/app/frontend && BENCHWRAP_VERSION="${VERSION}" npm run build

# --- uv, for the backend's virtual environment
FROM ghcr.io/astral-sh/uv:0.9.16 AS uv

FROM ${BASE}
ARG VERSION=dev
ARG REVISION=unknown
RUN apt-get update && apt-get install -y --no-install-recommends git unzip \
    && rm -rf /var/lib/apt/lists/* \
    && git config --system user.name "BenchWrap" && git config --system user.email "benchwrap@localhost" \
    && git config --system init.defaultBranch main && git config --system --add safe.directory '*'
COPY --from=uv /uv /usr/local/bin/uv
COPY --from=web /usr/local/bin/node /usr/local/bin/node
# the backend with its own Python (uv-managed, pinned by uv.lock), laid out as in the repository
ENV UV_PYTHON_INSTALL_DIR=/opt/python UV_LINK_MODE=copy UV_COMPILE_BYTECODE=1
WORKDIR /opt/benchwrap
COPY core/app/backend/pyproject.toml core/app/backend/uv.lock core/app/backend/
RUN cd core/app/backend && uv sync --frozen --no-dev --no-install-project --python 3.13
COPY core/app/backend core/app/backend
RUN cd core/app/backend && uv sync --frozen --no-dev --python 3.13
COPY core/scripts core/scripts
COPY tools/capella/adapter tools/capella/adapter
COPY --from=web /src/core/app/router core/app/router
COPY --from=web /src/core/app/frontend/dist core/app/frontend/dist
COPY VERSION ./
RUN echo "${VERSION}" > BUILD
COPY tools/capella/docker/serve.sh /usr/local/bin/benchwrap-serve
RUN chmod +x /usr/local/bin/benchwrap-serve && mkdir -p /work

EXPOSE 8080
ENTRYPOINT ["/usr/local/bin/benchwrap-serve"]
LABEL org.opencontainers.image.title="BenchWrap (Capella)" \
      org.opencontainers.image.description="BenchWrap in one container: a Capella model in the browser, for several people at once" \
      org.opencontainers.image.vendor="vikworks UG (haftungsbeschränkt)" \
      org.opencontainers.image.source="https://github.com/vik-works/benchwrap" \
      org.opencontainers.image.revision="${REVISION}" \
      org.opencontainers.image.version="${VERSION}" \
      org.opencontainers.image.licenses="Apache-2.0 AND EPL-2.0 AND EPL-1.0"
