# SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
#
# SPDX-License-Identifier: Apache-2.0

# benchwrap puppet image for Eclipse Papyrus: Papyrus Desktop with the SysML 1.6 add-on, Xvfb, and the Papyrus puppet
# bundle (compiled here, against this very Papyrus). No xpra, no window manager, no desktop.
#
#   tools/papyrus/scripts/image-papyrus.sh                       # -> papyrus-puppet:latest (uses vendor/downloads as a cache)
#   docker run --rm -p 8650:8642 -v $PWD/models:/models papyrus-puppet
#
# Papyrus and SysML 1.6 are downloaded from where their authors publish them and checked against the checksums pinned
# in tools/papyrus/docker/<version>/sources.txt; nothing of theirs is in the repository. The image does contain them: it
# lists them in /usr/share/benchwrap/papyrus-contents.txt, and each keeps its own licence files in /opt/papyrus.

ARG PAPYRUS_VERSION=7.1.0

# Optional local cache of the downloads (--build-context downloads=<dir>); empty otherwise.
FROM scratch AS downloads

FROM ubuntu:22.04 AS runtime
ENV DEBIAN_FRONTEND=noninteractive
# GTK3 for SWT, Xvfb as the "screen", a fixed font set so label metrics are reproducible: DejaVu as fontconfig's
# fallback and, for the labels, Google's Croscore fonts 1.31 under the Apache License 2.0 (Arimo: Arial's metrics,
# Cousine: Courier New's, Tinos: Times New Roman's), from ChromiumOS' mirror, pinned by checksum. Ubuntu's
# fonts-croscore is a later release under the SIL OFL; Liberation 2 is derived from these.
ARG CROSCORE=croscorefonts-1.31.0
ARG CROSCORE_SHA256=672c3487883ec1ef83d9254240d4327b014212abc823d06d15816095867315e1
RUN apt-get update && apt-get install -y --no-install-recommends \
      xvfb xauth libgtk-3-0 libxtst6 libwebkit2gtk-4.0-37 \
      fonts-dejavu-core fontconfig bzip2 \
      curl ca-certificates procps \
    && rm -rf /var/lib/apt/lists/* \
    && curl -fsSL -o /tmp/croscore.tar.bz2 \
      "https://commondatastorage.googleapis.com/chromeos-localmirror/distfiles/${CROSCORE}.tar.bz2" \
    && echo "${CROSCORE_SHA256}  /tmp/croscore.tar.bz2" | sha256sum -c - \
    && mkdir -p /usr/share/fonts/truetype/croscore \
    && tar -xjf /tmp/croscore.tar.bz2 -C /usr/share/fonts/truetype/croscore --strip-components=1 \
      --no-same-owner --no-same-permissions \
    && chmod 755 /usr/share/fonts/truetype/croscore && chmod 644 /usr/share/fonts/truetype/croscore/* \
    && rm /tmp/croscore.tar.bz2
# "Liberation Sans/Mono/Serif", which older models' style sheets name, are drawn with their metric twins Arimo,
# Cousine and Tinos: fontconfig for SWT, the puppet for the figures' fonts (FontAliases).
COPY tools/papyrus/docker/fonts-aliases.conf /etc/fonts/conf.d/30-benchwrap-aliases.conf
# The archive's files are owner-only (uid 39805, mode 640): the hardened container runs the puppet as an unprivileged
# user, which then cannot read them and Pango falls back to DejaVu Sans (wider: labels overflow). Hence the modes
# above and this check as a user other than root.
RUN fc-cache -f && fc-list : family | grep -qx Arimo && fc-list : family | grep -qx Cousine \
    && su nobody -s /bin/sh -c 'cat /usr/share/fonts/truetype/croscore/*.ttf > /dev/null'

FROM runtime AS papyrus
ARG PAPYRUS_VERSION
RUN apt-get update && apt-get install -y --no-install-recommends xz-utils && rm -rf /var/lib/apt/lists/*
COPY --from=downloads / /tmp/downloads/
COPY tools/papyrus/docker/install-papyrus.sh tools/papyrus/docker/${PAPYRUS_VERSION}/sources.txt /tmp/install/
RUN bash /tmp/install/install-papyrus.sh /tmp/install/sources.txt && rm -rf /tmp/downloads /tmp/install
# The puppet (core bundle + Papyrus bundle), compiled against the Papyrus just installed (its bundled JDK).
COPY core/puppet /src/core/puppet
COPY core/scripts/build-core.sh /src/core/scripts/
COPY tools/papyrus/puppet /src/tools/papyrus/puppet
COPY tools/papyrus/scripts/build-papyrus.sh /src/tools/papyrus/scripts/
RUN PAPYRUS_HOME=/opt/papyrus bash /src/tools/papyrus/scripts/build-papyrus.sh

# The fonts the SVG export embeds: Latin subsets as WOFF2 (tools/papyrus/docker/svg-fonts.sh), with their licences.
FROM runtime AS svgfonts
RUN apt-get update && apt-get install -y --no-install-recommends python3-fonttools python3-brotli \
    && rm -rf /var/lib/apt/lists/*
COPY tools/papyrus/docker/svg-fonts.sh /tmp/
RUN bash /tmp/svg-fonts.sh /out

FROM runtime
ARG PAPYRUS_VERSION
ARG REVISION=unknown
ARG VERSION=dev
COPY --from=papyrus /opt/papyrus /opt/papyrus
# Register the bundles directly in the simpleconfigurator (deterministic; avoids dropins reconciliation at startup).
# (symbolic name and version from each jar's name: benchwrap.<name>_<Bundle-Version>.jar)
COPY --from=papyrus /src/build/papyrus/benchwrap.*.jar /opt/papyrus/plugins/
ARG XMX=2048m
ARG XMS=256m
RUN for j in /opt/papyrus/plugins/benchwrap.*.jar; do n=$(basename "$j" .jar); \
      printf '%s,%s,plugins/%s.jar,4,false\n' "${n%_*}" "${n##*_}" "$n"; done \
      >> /opt/papyrus/configuration/org.eclipse.equinox.simpleconfigurator/bundles.info \
 && sed -i -e "s/^-Xmx.*/-Xmx${XMX}/" -e "s/^-Xms.*/-Xms${XMS}/" -e '/^-showsplash$/,+1d' /opt/papyrus/papyrus-desktop.ini \
 && printf -- '-XX:G1PeriodicGCInterval=15000\n-XX:MaxHeapFreeRatio=30\n-XX:MinHeapFreeRatio=10\n' >> /opt/papyrus/papyrus-desktop.ini

COPY LICENSE NOTICE /usr/share/benchwrap/
COPY LICENSES /usr/share/benchwrap/LICENSES
COPY --from=papyrus /opt/papyrus-contents.txt /usr/share/benchwrap/papyrus-contents.txt
COPY --from=svgfonts /out /usr/share/benchwrap/fonts

COPY tools/papyrus/docker/entrypoint.sh /entrypoint.sh
RUN chmod +x /entrypoint.sh && mkdir -p /workspace /models

LABEL org.opencontainers.image.title="benchwrap puppet (Papyrus ${PAPYRUS_VERSION} + SysML 1.6)" \
      org.opencontainers.image.description="Headless Eclipse Papyrus with SysML 1.6 and the benchwrap puppet bundle; see /usr/share/benchwrap" \
      org.opencontainers.image.vendor="vikworks UG (haftungsbeschränkt)" \
      org.opencontainers.image.source="https://github.com/vik-works/benchwrap" \
      org.opencontainers.image.revision="${REVISION}" \
      org.opencontainers.image.version="${VERSION}" \
      org.opencontainers.image.licenses="Apache-2.0 AND EPL-2.0"

ENV PUPPET_PORT=8642
EXPOSE 8642
ENTRYPOINT ["/entrypoint.sh"]
