# SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
#
# SPDX-License-Identifier: Apache-2.0

"""Eclipse Papyrus + SysML 1.6 (GMF, no Sirius) puppet.

The Papyrus puppet is still growing into the contract (core/docs/puppet-api.md). Where its responses differ from the
contract's shapes, normalize() translates; where a core route is missing, fallback() stands in with what the routes
it has can give (an /object from the tree, /search as a tree walk, /undoMine as the stack undo, /creatable from a
static SysML table). Each translation is a known mismatch the puppet should fix; once it does, it is a no-op.
"""

from __future__ import annotations

import json
import threading
import time
from typing import Any

import httpx
from fastapi import HTTPException

from benchwrap.adapters.base import NOT_HANDLED, ROUTE_FACTS, Adapter, Puppet, created_id

#: what a Papyrus puppet without /capabilities offers for sure; probe() adds what answers
BASE_FEATURES = ["tree", "object", "search", "diagrams", "svg", "set", "undo", "creatable"]
#: optional contract routes, probed when the puppet does not list its features (a 404 "no route" = absent)
PROBES = {"move": "/move", "delete": "/delete", "changes": "/changes", "palette": "/palette",
          "createDiagram": "/createDiagram", "drop": "/dropTargets"}

SYSTEM = """You are a modelling assistant for a SysML 1.6 model in Eclipse Papyrus (UML with the SysML profile, MBSE).
You change it for the user through tools, in two phases. Never invent ids: use ids from tool results, or "$<ref>" for an
element an earlier step creates.

Phase "understand" (the user made a new request, or corrected your understanding):
- Look up everything the request refers to: find_elements, list_children, get_element, current_diagram.
- Then call confirm_needs and stop. Say what you understood in model terms (which elements, where), the assumptions
  you made, and questions you cannot decide yourself.
- A name found in several places or packages when the request does not say which one: that is a question.
- Something the request refers to does not exist: say so as a question. A request missing what you need (where to
  put a new element, which package or block, which name) is a question too. Do not fill gaps with guesses.

Phase "plan" (the user confirmed, or rejected a plan with a comment):
- For every parent you create under, call what_can_i_create(parent_id) and use one of its types, spelled exactly.
- Call propose_plan with all steps. Nothing changes until the user approves.
- A rejected plan comes with the user's comment: revise the plan accordingly.

Steps: {"op":"create","ref":"b1","parent":"<id or $ref>","type":"<from what_can_i_create>","name":"..."},
{"op":"rename","id":"<id or $ref>","name":"..."}, {"op":"set","id":"...","feature":"<attribute name>","value":"..."},
{"op":"delete","id":"..."}. A later step may use "$b1" for the element step "b1" creates.
SysML vocabulary: a Block is a UML Class with the «Block» stereotype; its structure is Part properties (owned
Properties typed by other Blocks, composite), Reference and Value properties, and Ports (Proxy or Full). Requirements
are Classes with «Requirement». Packages (and the Model) hold Blocks, Requirements and other Packages. Element types
show their stereotypes (e.g. SysML::Blocks::Block).
Keep your text short."""

# Papyrus element types by container: label (what the assistant sees) -> element type id (what /create takes)
_PKG = {
    "Block": "org.eclipse.papyrus.SysML16.Block",
    "Requirement": "org.eclipse.papyrus.SysML16.Requirement",
    "ConstraintBlock": "org.eclipse.papyrus.SysML16.ConstraintBlock",
    "InterfaceBlock": "org.eclipse.papyrus.SysML16.InterfaceBlock",
    "ValueType": "org.eclipse.papyrus.SysML16.ValueType",
    "Package": "org.eclipse.papyrus.uml.Package",
}
_BLOCK = {
    "Part": "org.eclipse.papyrus.SysML16.Part",
    "Reference": "org.eclipse.papyrus.SysML16.Reference",
    "Value": "org.eclipse.papyrus.SysML16.Value",
    "ProxyPort": "org.eclipse.papyrus.SysML16.ProxyPort",
    "FullPort": "org.eclipse.papyrus.SysML16.FullPort",
    "FlowProperty": "org.eclipse.papyrus.SysML16.FlowProperty",
}
STATIC_CREATABLE = {"Model": _PKG, "Package": _PKG, "Class": _BLOCK}


# UML metaclass -> supertypes, so the tree-walk search finds a Model when asked for a Package (as /search does)
SUPERTYPES = {
    "Model": {"Package", "Namespace", "PackageableElement", "Element"},
    "Package": {"Namespace", "PackageableElement", "Element"},
    "Class": {"Classifier", "StructuredClassifier", "EncapsulatedClassifier", "BehavioredClassifier", "Namespace",
              "Type", "Element"},
    "Property": {"StructuralFeature", "Feature", "TypedElement", "ConnectableElement", "Element"},
    "Port": {"Property", "StructuralFeature", "Feature", "TypedElement", "ConnectableElement", "Element"},
    "Association": {"Relationship", "Classifier", "Element"},
}


def _label(t: str) -> str:
    return t.rsplit(".", 1)[-1] if "." in t else t


class PapyrusAdapter(Adapter):
    tool = "papyrus"
    tool_name = "Papyrus SysML"
    tool_version = "7.1.0"
    handle = "di"
    model_files = [".di"]
    default_model = "/SysMLDemo/SysMLDemo.di"
    default_project = "/models/SysMLDemo"
    diagram_list_routes = ("/createDiagram", "/diagram", "/delete")
    route_facts = {**ROUTE_FACTS, "/diagram": "Create diagram", "/drop": "Show elements in diagram"}
    sequence_kinds = ["sequence"]
    semantic_ext = ".uml"

    system_prompt = SYSTEM
    type_hint = ("optional metaclass, e.g. Class (Blocks and Requirements are Classes), Property (parts, values), Port, "
                 "Package")
    creatable_hint = "The element types Papyrus allows to create directly under this parent (SysML element types)."
    search_fields = ("id", "name", "type", "path", "stereotypes")

    def __init__(self, caps: dict) -> None:
        super().__init__(caps)
        self._lock = threading.Lock()
        self._items: dict[str, dict] = {}  # id -> tree item seen so far (with "parent")
        self._diagrams: tuple[float, list] = (0.0, [])
        self._types: dict[str, str] = {}  # assistant label -> element type id

    def model_switched(self, model: str) -> None:
        with self._lock:
            self._items.clear()
            self._diagrams = (0.0, [])
            self._types.clear()

    # ------------------------------------------------------------------ transport
    def send(self, http: httpx.Client, method: str, route: str, params: dict, content: bytes | None,
             headers: dict, timeout: float | None = None) -> httpx.Response:
        if route == "/set" and content:
            # contract: JSON body {id, feature, value}; the puppet reads query parameters (MISMATCH: /set)
            b = json.loads(content)
            v = b.get("value")
            params = {**params, "id": b["id"], "feature": b.get("feature") or "name",
                      "value": "" if v is None else (json.dumps(v) if isinstance(v, bool) else str(v))}
        return super().send(http, method, route, params, content, headers, timeout)

    def normalize(self, route: str, params: dict, data: Any, puppet: Puppet | None = None) -> Any:
        if route == "/tree":
            if puppet and params.get("id"):
                self.refresh_diagrams(puppet)
            return self._tree(params, data)
        if route == "/diagrams" and isinstance(data, list):
            out = [self._diagram(d) for d in data]
            self._diagrams = (time.time(), out)
            return out
        if route == "/svgmap" and isinstance(data, dict):
            return self._svgmap(data)
        if route == "/set" and isinstance(data, dict) and "version" not in data:
            el = data.get("element") or {}
            if el.get("id"):
                self._remember(el, self._items.get(el["id"], {}).get("parent"))
            return {**data, "id": el.get("id") or params.get("id"), "feature": params.get("feature"),
                    "value": params.get("value"), "version": 0}
        if route == "/object" and isinstance(data, dict):
            data.setdefault("stereotypes", self._items.get(data.get("id"), {}).get("stereotypes", []))
        return data

    def fallback(self, puppet: Puppet, method: str, route: str, params: dict, content: bytes | None,
                 client_id: str | None, user: str | None) -> Any:
        if route == "/object":
            return self._object(puppet, params["id"])
        if route == "/search":
            return self._search(puppet, params.get("q", ""), params.get("type"), int(params.get("limit", 25)))
        if route == "/undoMine":
            r = puppet("POST", "/undo", client_id=client_id, user=user)
            return {"undone": bool(r.get("undone")), "how": "stack", "seq": r.get("seq"),
                    **({} if r.get("undone") else {"reason": "nothing to undo"})}
        if route == "/creatable":
            return {"id": params["id"], "types": [{"id": v, "label": k} for k, v in self._static_types(puppet, params["id"]).items()]}
        if route == "/treeFilters":
            return []
        return NOT_HANDLED

    # ------------------------------------------------------------------ assistant
    def creatable(self, puppet: Puppet, parent: str) -> list[str]:
        r = puppet("GET", "/creatable", id=parent)
        labels = []
        for t in r.get("types") or []:
            if isinstance(t, str):
                tid, label = t, _label(t)
            else:
                tid = t.get("id") or t.get("type") or t.get("name")
                label = t.get("label") or t.get("name") or _label(tid)
            self._types[label] = tid
            labels.append(label)
        return labels

    def create(self, puppet: Puppet, parent: str, type: str, name: str | None, client: str | None,
               user: str | None) -> tuple[str, bool]:
        if type not in self._types:
            self.creatable(puppet, parent)
        tid = self._types.get(type, type)
        r = puppet("POST", "/create", parent=parent, type=tid, client_id=client, user=user,
                   **({"name": name} if name else {}))
        new = created_id(r)
        item = r if isinstance(r, dict) and r.get("id") else (r.get("element") if isinstance(r, dict) else None)
        if isinstance(item, dict):
            self._remember(item, parent)
        return new, bool(name)

    def elk_options(self) -> dict:
        edge = (self.caps.get("labelTypes") or {}).get("edgeName")
        return {"edge_label_suffix": f":{edge}" if edge else None, "sirius_ports": False}

    # ------------------------------------------------------------------ probing (no /capabilities yet)
    fallback_rank = 10

    @classmethod
    def fallback_capabilities(cls, http: httpx.Client, health: dict) -> dict | None:
        if health.get("product") != "papyrus":
            return None
        return {"tool": "papyrus", "toolName": "Papyrus SysML", "modelHandle": "di", "modelFiles": [".di"],
                "features": cls.probe(http), "probed": True}

    @staticmethod
    def probe(http: httpx.Client) -> list[str]:
        feats = list(BASE_FEATURES)
        for f, route in PROBES.items():
            try:
                # no parameters: a route that exists refuses with 400 before doing anything; a missing one is 404
                r = http.get(route, params={"since": -1, "timeoutMs": 0} if route == "/changes" else {}, timeout=10)
                if r.status_code != 404:
                    feats.append(f)
            except httpx.HTTPError:
                pass
        return feats

    # ------------------------------------------------------------------ response shapes
    def _remember(self, item: dict, parent: str | None) -> None:
        if not item.get("id"):
            return
        with self._lock:
            old = self._items.get(item["id"], {})
            self._items[item["id"]] = {**old, **item, "parent": parent if parent is not None else old.get("parent")}

    def _tree_item(self, it: dict) -> dict:
        if "kind" in it and "childCount" in it:
            return it
        return {"kind": it.get("kind") or "object", "id": it["id"], "name": it.get("name"), "type": it.get("type"),
                "childCount": it.get("childCount", 1 if it.get("hasChildren") else 0), "countKnown": "childCount" in it,
                "icon": it.get("icon"),
                "stereotypes": it.get("stereotypes") or []}

    def _tree(self, params: dict, data: Any) -> dict:
        parent = params.get("id")
        if isinstance(data, dict) and "items" in data:  # the contract's TreePage already
            items = data["items"]
            for it in items:
                if it.get("kind", "object") == "object":
                    self._remember(it, parent or "")
            return data
        items = [self._tree_item(it) for it in (data or [])]
        for it in items:
            self._remember(it, parent or "")
        # representations under their context element, as Capella's tree shows them (MISMATCH: /tree)
        if parent and not any(it["kind"] == "representation" for it in items):
            reps = [{"kind": "representation", "id": d["uid"], "name": d["name"], "type": d.get("kind"),
                     "childCount": 0, "icon": d.get("icon")} for d in self._cached_diagrams() if d.get("targetId") == parent]
            items = reps + items
        off, lim = int(params.get("offset", 0)), int(params.get("limit", 200))
        return {"parent": parent, "offset": off, "total": len(items), "hidden": 0, "items": items[off:off + lim]}

    def _cached_diagrams(self) -> list:
        return self._diagrams[1]

    def refresh_diagrams(self, puppet: Puppet) -> None:
        if time.time() - self._diagrams[0] > 5:
            try:
                puppet("GET", "/diagrams")
            except Exception:  # noqa: BLE001 - representations in the tree are a nicety
                pass

    @staticmethod
    def _diagram(d: dict) -> dict:
        if "targetId" in d and "diagram" in d:
            return d
        ctx = d.get("context") or {}
        return {**d, "uid": d["uid"], "name": d.get("name"), "kind": d.get("kindName") or d.get("kind"),
                "kindId": d.get("kind"), "diagram": d.get("diagram", True), "loaded": d.get("loaded", True),
                "targetId": d.get("targetId") or ctx.get("id"), "icon": d.get("icon")}

    def _svgmap(self, m: dict) -> dict:
        els = m.get("elements") or []
        by = {e["uid"]: e for e in els}

        def depth(e: dict) -> int:
            n, p = 0, e.get("parent")
            while p and p in by and n < 50:
                n, p = n + 1, by[p].get("parent")
            return n

        for e in els:
            e.setdefault("targetId", e.get("semanticId"))  # MISMATCH: /svgmap has no targetId
            if "depth" not in e:
                e["depth"] = depth(e)  # MISMATCH: /svgmap has no depth
            e.setdefault("icon", None)
            if e.get("semanticId") and e["semanticId"] not in self._items:
                self._remember({"id": e["semanticId"], "name": e.get("name"), "type": e.get("type"),
                                "stereotypes": e.get("stereotypes") or [], "kind": "object", "childCount": 0}, None)
        return m

    # ------------------------------------------------------------------ stand-ins
    def _walk(self, puppet: Puppet, limit: int = 4000):
        """Breadth-first over the containment tree (fills the item cache). Yields (item, path of items)."""
        queue: list[tuple[str | None, list[dict]]] = [(None, [])]
        n = 0
        while queue and n < limit:
            pid, path = queue.pop(0)
            page = puppet("GET", "/tree", **({"id": pid} if pid else {}), limit=1000)
            for it in page["items"]:
                if it["kind"] != "object":
                    continue
                n += 1
                yield it, path
                if it.get("childCount"):
                    queue.append((it["id"], path + [it]))

    def _find_item(self, puppet: Puppet, id: str) -> dict | None:
        """The element's tree item, fresh: re-read its tree level (or walk the tree for one not seen yet)."""
        parent = self._items.get(id, {}).get("parent")
        if parent is not None:
            page = puppet("GET", "/tree", **({"id": parent} if parent else {}), limit=1000)
            if any(it["id"] == id for it in page["items"]):
                return self._items[id]
        for it, _ in self._walk(puppet):
            if it["id"] == id:
                return self._items.get(id, it)
        return self._items.get(id)

    def _path(self, id: str) -> list[dict]:
        out, cur, seen = [], id, set()
        while cur and cur in self._items and cur not in seen:
            seen.add(cur)
            it = self._items[cur]
            out.append({"id": it["id"], "name": it.get("name"), "type": it.get("type") or "", "icon": it.get("icon")})
            cur = it.get("parent") or None
        return list(reversed(out))

    def _object(self, puppet: Puppet, id: str) -> dict:
        """MISMATCH: no /object route; what the tree knows about the element (name editable)."""
        it = self._find_item(puppet, id)
        if it is None:
            raise HTTPException(400, f"no object {id}")
        self.refresh_diagrams(puppet)
        path = self._path(id)
        reps = [{"id": d["uid"], "name": d["name"], "type": d.get("kind"), "icon": d.get("icon")}
                for d in self._cached_diagrams() if d.get("targetId") == id]
        attrs = [{"name": "name", "value": it.get("name"), "type": "EString", "kind": "string", "editable": True}]
        return {"id": id, "version": 0, "name": it.get("name"), "type": it.get("type") or "", "icon": it.get("icon"),
                "stereotypes": it.get("stereotypes") or [], "package": "uml", "containingFeature": None,
                "path": path, "attributes": attrs, "references": [], "representations": reps, "links": {},
                "treePath": {"steps": path, "complete": True}, "childCount": it.get("childCount", 0),
                "partial": True}

    def _search(self, puppet: Puppet, q: str, type: str | None, limit: int) -> dict:
        """MISMATCH: no /search route; a walk over the tree, matching name and (optionally) type or stereotype."""
        ql, hits, scanned = q.lower(), [], 0
        for it, path in self._walk(puppet):
            scanned += 1
            if ql and ql not in (it.get("name") or "").lower():
                continue
            if type and type != it.get("type") and type not in SUPERTYPES.get(it.get("type") or "", ()) and not any(s.rsplit("::", 1)[-1] == type for s in it.get("stereotypes") or []):
                continue
            hits.append({"id": it["id"], "name": it.get("name"), "type": it.get("type"),
                         "path": " › ".join(p.get("name") or p.get("type") or "?" for p in path),
                         "stereotypes": it.get("stereotypes") or []})
        exact = sorted(hits, key=lambda h: ((h["name"] or "").lower() != ql, not (h["name"] or "").lower().startswith(ql)))
        return {"query": q, "type": type, "total": len(hits), "scanned": scanned, "results": exact[:limit]}

    def _static_types(self, puppet: Puppet, parent: str) -> dict[str, str]:
        """MISMATCH: no /creatable route; the usual SysML element types for the parent's metaclass."""
        it = self._find_item(puppet, parent) or {}
        table = STATIC_CREATABLE.get(it.get("type") or "", {})
        if it.get("type") == "Class" and not any(s.endswith("Block") for s in it.get("stereotypes") or []):
            table = {}
        return table


ADAPTER = PapyrusAdapter
