# SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
#
# SPDX-License-Identifier: Apache-2.0

"""uv run benchwrap-lobby  (settings: environment variables, see "Demo lobby" in README.md)."""

from __future__ import annotations

import logging

import uvicorn

from .config import load_settings
from .main import create_app


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    s = load_settings()
    # proxy_headers off: the lobby reads X-Forwarded-For itself, and only from BENCHWRAP_TRUSTED_PROXIES
    uvicorn.run(create_app(s), host=s.host, port=s.port, proxy_headers=False, server_header=False,
                timeout_graceful_shutdown=5, log_level="warning")


if __name__ == "__main__":
    main()
