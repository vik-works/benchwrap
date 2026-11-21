# SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
#
# SPDX-License-Identifier: Apache-2.0

# Capella RPC puppet: Capella + Xvfb + the puppet bundle. No xpra, no window manager, no desktop.
#   docker build -f docker/Dockerfile -t capella-puppet .
#   docker run --rm -p 8642:8642 -v $PWD/models:/models capella-puppet
FROM ubuntu:22.04

ENV DEBIAN_FRONTEND=noninteractive
# GTK3 for SWT, Xvfb as the "screen", a fixed font set so label metrics are reproducible.
RUN apt-get update && apt-get install -y --no-install-recommends \
      xvfb xauth libgtk-3-0 libxtst6 libwebkit2gtk-4.0-37 \
      fonts-dejavu-core fonts-liberation fontconfig \
      curl ca-certificates procps \
    && rm -rf /var/lib/apt/lists/*

COPY vendor/capella /opt/capella

# Register the bundle directly in the simpleconfigurator (deterministic; avoids dropins reconciliation at startup).
COPY build/modelspaces.capella.puppet_0.1.0.jar /opt/capella/plugins/
ARG XMX=3000m
ARG XMS=256m
RUN echo 'modelspaces.capella.puppet,0.1.0,plugins/modelspaces.capella.puppet_0.1.0.jar,4,false' \
      >> /opt/capella/configuration/org.eclipse.equinox.simpleconfigurator/bundles.info \
 && sed -i -e "s/^-Xmx.*/-Xmx${XMX}/" -e "s/^-Xms.*/-Xms${XMS}/" /opt/capella/capella.ini \
 && printf -- '-XX:G1PeriodicGCInterval=15000\n-XX:MaxHeapFreeRatio=30\n-XX:MinHeapFreeRatio=10\n' >> /opt/capella/capella.ini

COPY docker/entrypoint.sh /entrypoint.sh
RUN chmod +x /entrypoint.sh && mkdir -p /workspace /models

ENV PUPPET_MODE=workbench PUPPET_PORT=8642
EXPOSE 8642
ENTRYPOINT ["/entrypoint.sh"]
