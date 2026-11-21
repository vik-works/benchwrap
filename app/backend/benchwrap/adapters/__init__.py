# SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
#
# SPDX-License-Identifier: Apache-2.0

"""Pick the adapter for the puppet at PUPPET_URL, from its /capabilities (docs/puppet-api.md §4)."""

from __future__ import annotations

import httpx

from .base import Adapter, no_route
from .capella import CAPABILITIES as CAPELLA_CAPABILITIES, CapellaAdapter
from .papyrus import PapyrusAdapter

ADAPTERS: dict[str, type[Adapter]] = {"capella": CapellaAdapter, "papyrus": PapyrusAdapter}


def capabilities(http: httpx.Client) -> dict:
    """The puppet's /capabilities. Without the route (older images): a Capella puppet, unless /health says otherwise.
    Raises httpx.HTTPError while the puppet is down."""
    r = http.get("/capabilities", timeout=10)
    if r.status_code < 400:
        return r.json()
    if not no_route(r) and r.status_code != 404:
        r.raise_for_status()
    health = http.get("/health", timeout=10).json()
    if health.get("product") == "papyrus":
        return {"tool": "papyrus", "toolName": "Papyrus SysML", "modelHandle": "di", "modelFiles": [".di"],
                "features": PapyrusAdapter.probe(http), "probed": True}
    return {**CAPELLA_CAPABILITIES, "fallback": True}


def select(http: httpx.Client) -> Adapter:
    caps = capabilities(http)
    cls = ADAPTERS.get(caps.get("tool") or "capella", CapellaAdapter)
    return cls(caps)
