# SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
#
# SPDX-License-Identifier: Apache-2.0

"""Pick the adapter for the puppet at PUPPET_URL, from its /capabilities (core/docs/puppet-api.md §4).

The adapters live with their tools, not here: every ``tools/<tool>/adapter/*.py`` of the checkout (or of the
directories in ``BENCHWRAP_TOOLS``, ``os.pathsep``-separated, each holding ``<tool>/adapter/``) is loaded at first use.
A module registers its adapter class as ``ADAPTER``; the class names its tool (``tool = "..."``, the /capabilities
``tool``). For a puppet without /capabilities (older images) each adapter may recognise it in
``fallback_capabilities(http, health)``; the adapters are asked in ``fallback_rank`` order.
"""

from __future__ import annotations

import importlib.util
import os
import sys
import threading
from pathlib import Path

import httpx

from .base import Adapter, no_route

#: <repo>/tools, seen from <repo>/core/app/backend/benchwrap/adapters/__init__.py
TOOLS_DIR = Path(__file__).resolve().parents[5] / "tools"

_lock = threading.Lock()
_adapters: dict[str, type[Adapter]] | None = None


def _tool_dirs() -> list[Path]:
    env = os.environ.get("BENCHWRAP_TOOLS")
    return [Path(p) for p in env.split(os.pathsep) if p] if env else [TOOLS_DIR]


def adapters() -> dict[str, type[Adapter]]:
    """tool name -> adapter class, from every tools/<tool>/adapter/*.py found."""
    global _adapters
    with _lock:
        if _adapters is None:
            found: dict[str, type[Adapter]] = {}
            for base in _tool_dirs():
                for path in sorted(base.glob("*/adapter/*.py")):
                    if path.name.startswith("_"):
                        continue
                    name = f"benchwrap_tool_{path.parent.parent.name}_{path.stem}"
                    spec = importlib.util.spec_from_file_location(name, path)
                    if spec is None or spec.loader is None:
                        continue
                    module = importlib.util.module_from_spec(spec)
                    sys.modules[name] = module
                    spec.loader.exec_module(module)
                    cls = getattr(module, "ADAPTER", None)
                    if isinstance(cls, type) and issubclass(cls, Adapter):
                        found[cls.tool] = cls
            _adapters = found
        return _adapters


def capabilities(http: httpx.Client) -> dict:
    """The puppet's /capabilities. Without the route (older images): what an adapter recognises from /health.
    Raises httpx.HTTPError while the puppet is down."""
    r = http.get("/capabilities", timeout=10)
    if r.status_code < 400:
        return r.json()
    if not no_route(r) and r.status_code != 404:
        r.raise_for_status()
    health = http.get("/health", timeout=10).json()
    for cls in sorted(adapters().values(), key=lambda c: c.fallback_rank):
        caps = cls.fallback_capabilities(http, health)
        if caps is not None:
            return caps
    return {"tool": "generic", "fallback": True}


def select(http: httpx.Client) -> Adapter:
    caps = capabilities(http)
    cls = adapters().get(caps.get("tool") or "", Adapter)
    return cls(caps)
