# SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
#
# SPDX-License-Identifier: Apache-2.0

"""What differs between puppets (core/docs/puppet-api.md §4): one adapter per modelling tool.

The backend (main.py, historian.py, router.py) speaks the puppet HTTP contract only. Everything tool-specific lives
in an adapter: the model handle and how the model is opened, the assistant's vocabulary and how it creates elements,
ELK builder options, the file names of an import, the history wording per route, and (for a puppet that is still
growing into the contract) small response-shape translations and stand-ins for routes it does not have yet.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Callable

import httpx
from fastapi import HTTPException

# puppet(method, route, *, content=None, raw=False, client_id=None, user=None, **params) -> json | Response
Puppet = Callable[..., Any]

#: route -> history wording, for feed entries that carry no details (notation-only changes)
ROUTE_FACTS = {
    "/layout": "Lay out diagram",
    "/createDiagram": "Create diagram",
    "/route": "Route edges in diagram",
    "/autoRoute": "Route edges in diagram",
    "/pin": "Pin / unpin elements in diagram",
    "/move": "Move elements in diagram",
}

NOT_HANDLED = object()


def no_route(r: httpx.Response) -> bool:
    """The puppet does not know this path (as opposed to a 404 about an id)."""
    if r.status_code != 404:
        return False
    try:
        return str(r.json().get("error", "")).startswith("no route")
    except ValueError:
        return False


class Adapter:
    tool = "generic"
    tool_name = "Puppet"
    tool_version: str | None = None
    handle = "model"
    model_files: list[str] = []
    default_model = ""
    default_project = ""
    #: routes whose feed entries mean "the representation list changed"
    diagram_list_routes: tuple[str, ...] = ("/createDiagram", "/delete")
    #: feed routes that are undos / imports / auxiliary (folded into the previous gesture)
    undo_prefixes: tuple[str, ...] = ("/undo",)
    import_prefixes: tuple[str, ...] = ("/import",)
    auxiliary_routes: tuple[str, ...] = ("/autoRoute",)
    route_facts: dict[str, str] = ROUTE_FACTS
    #: substrings (case-insensitive) of a diagram kind that make it a sequence diagram
    sequence_kinds: list[str] = []

    # ------------------------------------------------------------------ assistant vocabulary
    system_prompt = "You are a modelling assistant."
    #: for the assistant's workflow prompt (agent.py): where a name may be found more than once, and what a change
    #: request may leave out
    ambiguity_hint = "places"
    missing_hint = "where to put a new element, which name"
    type_hint = "optional metaclass name"
    creatable_hint = "The element types the tool allows to create directly under this parent."
    search_fields = ("id", "name", "type", "path")

    #: order in which the adapters are asked to recognise a puppet without /capabilities (lower first)
    fallback_rank = 100

    @classmethod
    def fallback_capabilities(cls, http: httpx.Client, health: dict) -> dict | None:
        """The capabilities of a puppet too old for /capabilities, if it is this adapter's tool (from its /health)."""
        return None

    def __init__(self, caps: dict) -> None:
        self.caps = caps
        self.tool_name = caps.get("toolName") or self.tool_name
        self.tool_version = caps.get("toolVersion") or self.tool_version
        self.handle = caps.get("modelHandle") or self.handle
        self.model_files = caps.get("modelFiles") or self.model_files
        self.features = set(caps.get("features") or [])
        kinds = (caps.get("diagramKinds") or {}).get("sequence")
        if kinds:
            self.sequence_kinds = list(kinds)

    # ------------------------------------------------------------------ what the frontend gets
    def capabilities(self) -> dict:
        """The puppet's /capabilities, completed with what the adapter knows (relayed in /api/status)."""
        out = dict(self.caps)
        out.update(tool=self.tool, toolName=self.tool_name, toolVersion=self.tool_version, modelHandle=self.handle,
                   modelFiles=self.model_files, features=sorted(self.features))
        out.setdefault("diagramKinds", {})
        out["diagramKinds"] = {**out["diagramKinds"], "sequence": self.sequence_kinds}
        out["diagramListRoutes"] = list(self.diagram_list_routes)
        return out

    # ------------------------------------------------------------------ model handle, startup
    def handle_params(self, model: str) -> dict:
        """The model handle parameter: ``model`` (puppets accept their tool's own name, ``aird`` or ``di``, as an
        alias). A puppet too old for /capabilities knows only its tool's own name (the adapter's ``handle``)."""
        return {self.handle: model} if self.caps.get("fallback") else {"model": model}

    def model_of(self, entry: dict) -> str | None:
        """The handle in a /models entry (``model`` after the rename, the tool's own name before)."""
        return entry.get("model") or entry.get(self.handle) or entry.get("aird")

    def ensure_open(self, http: httpx.Client, model: str, project: str) -> None:
        models = http.get("/models").json()
        if not any(self.model_of(m) == model and m.get("open") for m in models):
            if not any(self.model_of(m) == model for m in models):
                http.post("/import", params={"path": project}, timeout=300)
            http.post("/open", params=self.handle_params(model), timeout=300)

    # ------------------------------------------------------------------ model federation (feature "resources")
    def resources(self, puppet: Puppet) -> dict:
        """The open model's files (/resources): {model, resources:[{uri, path, kind, readOnly, dirty, roots, parent?}]}."""
        return puppet("GET", "/resources")

    def root_models(self, http: httpx.Client) -> list[dict]:
        """The workspace's root models from /models: {model, name, project, open}, controlled fragments left out."""
        out = []
        for m in http.get("/models").json():
            h = self.model_of(m)
            if not h or m.get("fragment"):
                continue
            parts = h.strip("/").split("/")
            out.append({"model": h, "name": m.get("name") or Path(h).stem, "project": m.get("project") or parts[0],
                        "open": bool(m.get("open"))})
        return out

    def model_switched(self, model: str) -> None:
        """The backend now serves another model: drop what the adapter cached about the previous one."""

    # ------------------------------------------------------------------ transport
    def send(self, http: httpx.Client, method: str, route: str, params: dict, content: bytes | None,
             headers: dict, timeout: float | None = None) -> httpx.Response:
        kw = {"timeout": timeout} if timeout else {}
        return http.request(method, route, params=params, content=content, headers=headers, **kw)

    def normalize(self, route: str, params: dict, data: Any, puppet: Puppet | None = None) -> Any:
        """Bring a response into the contract's shape (a no-op for a puppet that already meets it)."""
        return data

    def fallback(self, puppet: Puppet, method: str, route: str, params: dict, content: bytes | None,
                 client_id: str | None, user: str | None) -> Any:
        """A stand-in for a route the puppet does not have (yet); NOT_HANDLED = report the 404."""
        return NOT_HANDLED

    # ------------------------------------------------------------------ assistant
    def creatable(self, puppet: Puppet, parent: str) -> list[str]:
        """Type names the assistant may create under parent (exactly as create() accepts them)."""
        r = puppet("GET", "/creatable", id=parent)
        return [t if isinstance(t, str) else (t.get("label") or t.get("name") or t.get("id"))
                for t in (r.get("types") or [])]

    def create(self, puppet: Puppet, parent: str, type: str, name: str | None, client: str | None,
               user: str | None) -> tuple[str, bool]:
        """Create one element; returns (new id, whether the name is already set)."""
        params = {"parent": parent, "type": type, **({"name": name} if name else {})}
        r = puppet("POST", "/create", client_id=client, user=user, **params)
        return created_id(r), bool(name)

    def current_diagram(self, puppet: Puppet, uid: str) -> dict:
        m = puppet("GET", "/svgmap", uid=uid)
        seen, out = set(), []
        for e in m.get("elements", []):
            sid = e.get("semanticId") or e.get("targetId")
            if not sid or sid in seen or e.get("kind") == "note":
                continue
            if e.get("kind") == "edge" and len(out) > 60:
                continue
            seen.add(sid)
            out.append({"id": sid, "name": e.get("name"), "type": e.get("type"),
                        **({"stereotypes": e["stereotypes"]} if e.get("stereotypes") else {})})
        return {"diagram": uid, "elements": out[:120]}

    def search_result(self, x: dict) -> dict:
        return {k: x.get(k) for k in self.search_fields if k in x}

    # ------------------------------------------------------------------ ELK
    def elk_options(self) -> dict:
        """Keyword arguments for scripts/elk_layout.build."""
        edge = (self.caps.get("labelTypes") or {}).get("edgeName")
        return {"edge_label_suffix": f":{edge}" if edge else None}

    # ------------------------------------------------------------------ import (M5)
    semantic_ext = ".xmi"

    def semantic_file(self, model: str) -> str:
        """The model's semantic file next to the handle, relative to the model's git working tree."""
        return Path(model).stem + self.semantic_ext

    def import_names(self) -> tuple[str, str]:
        return f"incoming{self.semantic_ext}", f"ancestor{self.semantic_ext}"

    # ------------------------------------------------------------------ history (M4)
    def route_fact(self, route: str | None) -> str | None:
        return self.route_facts.get(route or "")

    def is_undo(self, route: str | None) -> bool:
        return (route or "").startswith(self.undo_prefixes)

    def is_import(self, route: str | None) -> bool:
        return (route or "").startswith(self.import_prefixes)

    def is_auxiliary(self, route: str | None) -> bool:
        return (route or "") in self.auxiliary_routes


def created_id(r: Any) -> str:
    """The new element's id from a create response: {created:[id]}, {id}, or {element:{id}}."""
    if isinstance(r, dict):
        if r.get("created"):
            c = r["created"][0]
            return c if isinstance(c, str) else c["id"]
        if r.get("id"):
            return r["id"]
        if isinstance(r.get("element"), dict) and r["element"].get("id"):
            return r["element"]["id"]
    raise RuntimeError(f"the puppet created nothing: {json.dumps(r)[:200]}")


def http_error(r: httpx.Response) -> HTTPException:
    try:
        detail = r.json().get("error", r.text)
    except ValueError:
        detail = r.text
    return HTTPException(r.status_code, detail)
