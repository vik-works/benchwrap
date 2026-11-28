# SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
#
# SPDX-License-Identifier: Apache-2.0

# benchwrap puppet image: Eclipse Capella with its common add-ons, Xvfb, and the puppet bundle (compiled here, against
# this very Capella). No xpra, no window manager, no desktop.
#
#   docker build -f tools/capella/docker/Dockerfile -t capella-puppet .
#   docker build -f tools/capella/docker/Dockerfile --build-context downloads=vendor/downloads -t capella-puppet .   # reuse local downloads
#   docker run --rm -p 8642:8642 -v $PWD/models:/models capella-puppet
#
# Capella and the add-ons are downloaded from where their authors publish them and checked against the checksums pinned
# in tools/capella/docker/<version>/sources.txt; nothing of theirs is in the repository. The image does contain them: it
# lists them in /usr/share/benchwrap/capella-contents.txt, and each keeps its own licence files in /opt/capella.

ARG CAPELLA_VERSION=7.0.1

# Optional local cache of the downloads (--build-context downloads=<dir>); empty otherwise.
FROM scratch AS downloads

FROM ubuntu:22.04 AS runtime
ENV DEBIAN_FRONTEND=noninteractive
# GTK3 for SWT, Xvfb as the "screen", a fixed font set so label metrics are reproducible. librsvg2-common and
# shared-mime-info: GTK draws its theme from SVG assets; without the loader it warns "Could not load a pixbuf" (seen just
# before SWT failed on a null theme colour and every diagram export of that instance broke, 2026-11-22).
RUN apt-get update && apt-get install -y --no-install-recommends \
      xvfb xauth libgtk-3-0 libxtst6 libwebkit2gtk-4.0-37 \
      librsvg2-common shared-mime-info \
      fonts-dejavu-core fonts-liberation fontconfig \
      curl ca-certificates procps \
    && rm -rf /var/lib/apt/lists/*

FROM runtime AS capella
ARG CAPELLA_VERSION
# all (default) | none | a comma-separated selection from sources.txt, e.g. PVMT,Requirements
ARG DROPINS=all
COPY --from=downloads / /tmp/downloads/
COPY tools/capella/docker/install-capella.sh tools/capella/docker/${CAPELLA_VERSION}/sources.txt /tmp/install/
RUN bash /tmp/install/install-capella.sh /tmp/install/sources.txt "${DROPINS}" && rm -rf /tmp/downloads /tmp/install
# The puppet (core bundle + Capella bundle), compiled against the Capella just installed (its bundled JDK).
COPY core/puppet /src/core/puppet
COPY core/scripts/build-core.sh /src/core/scripts/
COPY tools/capella/puppet /src/tools/capella/puppet
COPY tools/capella/scripts/build.sh /src/tools/capella/scripts/
# JAVA_RELEASE/BREE: an older Capella (5.1: JRE 14, no javac) is compiled for with Ubuntu's JDK 17 (--release 14)
ARG JAVA_RELEASE=17
ARG BREE=
RUN if [ ! -x /opt/capella/jre/bin/javac ]; then \
      apt-get update && apt-get install -y --no-install-recommends openjdk-17-jdk-headless && rm -rf /var/lib/apt/lists/*; \
      export JDK_BIN=/usr/lib/jvm/java-17-openjdk-amd64/bin; fi \
 && CAPELLA_HOME=/opt/capella JAVA_RELEASE="$JAVA_RELEASE" BREE="$BREE" bash /src/tools/capella/scripts/build.sh

FROM runtime
ARG CAPELLA_VERSION
ARG REVISION=unknown
ARG VERSION=dev
COPY --from=capella /opt/capella /opt/capella
# Register the bundles directly in the simpleconfigurator (deterministic; avoids dropins reconciliation at startup).
# (symbolic name and version from each jar's name: benchwrap.<name>_<Bundle-Version>.jar)
COPY --from=capella /src/build/benchwrap.*.jar /opt/capella/plugins/
# Capella's capella.ini names its logback.xml by a path relative to the working directory, so it is never found and
# logback falls back to DEBUG-everything on the console (JGit floods the journal); use ours, by absolute path.
COPY tools/capella/docker/logback.xml /opt/capella/configuration/benchwrap-logback.xml
ARG XMX=3000m
ARG XMS=256m
RUN for j in /opt/capella/plugins/benchwrap.*.jar; do n=$(basename "$j" .jar); \
      printf '%s,%s,plugins/%s.jar,4,false\n' "${n%_*}" "${n##*_}" "$n"; done \
      >> /opt/capella/configuration/org.eclipse.equinox.simpleconfigurator/bundles.info \
 && sed -i -e "s/^-Xmx.*/-Xmx${XMX}/" -e "s/^-Xms.*/-Xms${XMS}/" \
      -e 's|^-Dlogback.configurationFile=.*|-Dlogback.configurationFile=/opt/capella/configuration/benchwrap-logback.xml|' \
      /opt/capella/capella.ini \
 && { grep -q -- '^-Dlogback.configurationFile=' /opt/capella/capella.ini \
      || echo '-Dlogback.configurationFile=/opt/capella/configuration/benchwrap-logback.xml' >> /opt/capella/capella.ini; } \
 && grep -qx -- '-Dlogback.configurationFile=/opt/capella/configuration/benchwrap-logback.xml' /opt/capella/capella.ini \
 && printf -- '-XX:G1PeriodicGCInterval=15000\n-XX:MaxHeapFreeRatio=30\n-XX:MinHeapFreeRatio=10\n' >> /opt/capella/capella.ini

# What this image is and contains: our licence and notice, every licence text we refer to, and the list of the
# third-party software installed above (each also keeps its own licence files under /opt/capella).
COPY LICENSE NOTICE /usr/share/benchwrap/
COPY LICENSES /usr/share/benchwrap/LICENSES
COPY --from=capella /opt/capella-contents.txt /usr/share/benchwrap/capella-contents.txt

COPY tools/capella/docker/entrypoint.sh /entrypoint.sh
RUN chmod +x /entrypoint.sh && mkdir -p /workspace /models

LABEL org.opencontainers.image.title="benchwrap puppet (Capella ${CAPELLA_VERSION})" \
      org.opencontainers.image.description="Headless Eclipse Capella with the benchwrap puppet bundle; see /usr/share/benchwrap" \
      org.opencontainers.image.vendor="vikworks UG (haftungsbeschränkt)" \
      org.opencontainers.image.source="https://github.com/vik-works/benchwrap" \
      org.opencontainers.image.revision="${REVISION}" \
      org.opencontainers.image.version="${VERSION}" \
      org.opencontainers.image.licenses="Apache-2.0 AND EPL-2.0 AND EPL-1.0"

ENV PUPPET_MODE=workbench PUPPET_PORT=8642
EXPOSE 8642
ENTRYPOINT ["/entrypoint.sh"]
