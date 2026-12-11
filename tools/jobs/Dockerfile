# SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
#
# SPDX-License-Identifier: Apache-2.0

# The intake image: what runs a job on an untrusted file (core/jobs, benchwrap_jobs.container), one container per job.
# Python, benchwrap_jobs, PyMuPDF, and the importer plugins a deployment adds at build time. Built by
# tools/jobs/scripts/image-jobs.sh; not published (core/docs/licensing-and-releases.md, "The intake image": PyMuPDF
# is AGPL-3.0).
#
#   PLUGINS       pip requirements of importer plugins, e.g. "my-importer" (resolved from the plugins
#                 build context first, then PyPI)
#   --build-context plugins=<dir>   wheels (and an optional requirements.txt) to install; empty by default
# Python 3.13: the PDF stages run about a fifth faster than on 3.12
ARG PYTHON_IMAGE=docker.io/library/python:3.13-slim-bookworm

FROM scratch AS plugins

FROM ${PYTHON_IMAGE} AS build
ARG PYMUPDF_VERSION=2.2
ARG PLUGINS=""
ENV PIP_DISABLE_PIP_VERSION_CHECK=1 PIP_NO_CACHE_DIR=1 PYTHONDONTWRITEBYTECODE=1
RUN python -m venv /opt/jobs
COPY --from=plugins / /plugins/
COPY tools/jobs/contents.py /tmp/contents.py
RUN set -e; \
    wheels=$(find /plugins -maxdepth 1 -name '*.whl' | sort); \
    req=; [ -f /plugins/requirements.txt ] && req="-r /plugins/requirements.txt"; \
    /opt/jobs/bin/pip install --find-links /plugins "pymupdf==${PYMUPDF_VERSION}" $wheels $req $PLUGINS; \
    /opt/jobs/bin/pip uninstall -y pip; \
    /opt/jobs/bin/python -c "import pymupdf; print('pymupdf', pymupdf.VersionBind)"; \
    /opt/jobs/bin/python /tmp/contents.py /opt/jobs/contents.txt
COPY core/jobs/benchwrap_jobs /opt/jobs/lib/benchwrap_jobs/benchwrap_jobs
# bytecode compiled here: the root filesystem is read-only at run time, so a job would compile every module again
RUN echo /opt/jobs/lib/benchwrap_jobs > "$(/opt/jobs/bin/python -c 'import sysconfig; print(sysconfig.get_paths()["purelib"])')/benchwrap_jobs.pth" \
 && /opt/jobs/bin/python -m compileall -q -j 0 /opt/jobs/lib

FROM ${PYTHON_IMAGE}
ARG REVISION=unknown
ARG VERSION=dev
LABEL org.opencontainers.image.title="benchwrap-intake" \
      org.opencontainers.image.description="BenchWrap's sandbox for jobs on uploaded files and importer plugins (internal use, not distributed)" \
      org.opencontainers.image.revision="${REVISION}" org.opencontainers.image.version="${VERSION}" \
      org.opencontainers.image.licenses="Apache-2.0 AND AGPL-3.0-only"
COPY --from=build /opt/jobs /opt/jobs
COPY LICENSE NOTICE /usr/share/benchwrap/
COPY LICENSES /usr/share/benchwrap/LICENSES
# an unprivileged user (benchwrap_jobs.container maps the backend's own user onto it: --userns=keep-id:uid=10001);
# no package manager and no shell left at run time: a job needs neither
RUN groupadd -g 10001 job && useradd -u 10001 -g 10001 -M -d /tmp -s /usr/sbin/nologin job \
 && mv /opt/jobs/contents.txt /usr/share/benchwrap/contents.txt \
 && rm -rf /var/lib/apt /var/cache/apt /var/lib/dpkg /usr/bin/apt* /usr/bin/dpkg* /usr/local/bin/pip* \
           /usr/local/lib/python3.*/site-packages/pip* /usr/local/lib/python3.*/ensurepip \
           /usr/local/lib/python3.*/idlelib /usr/local/lib/python3.*/tkinter /usr/local/lib/python3.*/turtledemo \
 && rm -f /bin/bash /usr/bin/bash /bin/sh /usr/bin/sh /bin/dash /usr/bin/dash /bin/rbash /usr/bin/rbash
ENV PATH=/opt/jobs/bin:/usr/local/bin:/usr/bin:/bin PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 HOME=/tmp
USER 10001:10001
WORKDIR /tmp
ENTRYPOINT []
CMD ["python", "-I", "-m", "benchwrap_jobs.worker"]
