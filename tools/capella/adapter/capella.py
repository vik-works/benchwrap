# SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
#
# SPDX-License-Identifier: Apache-2.0

"""Capella (Sirius) puppet: the original one, the contract is modelled on it."""

from __future__ import annotations

import json

import httpx

from benchwrap.adapters.base import Adapter, Puppet

#: what a Capella puppet without /capabilities (older images) offers: everything the contract describes
CAPABILITIES = {
    "tool": "capella", "toolName": "Capella", "toolVersion": "7.0.1", "modelHandle": "aird", "modelFiles": [".aird"],
    "features": ["tree", "object", "search", "diagrams", "svg", "set", "undo", "changes", "move", "delete", "palette",
                 "layout", "notes", "home", "scenario", "tables", "browse", "menus", "import", "treeFilters",
                 "filters", "createDiagram", "drop", "reconnect", "pin", "file", "directEdit"],
    "diagramKinds": {"sequence": ["scenario", "sequence"]},
    "labelTypes": {"edgeName": "6001"},
}

ADD_MENU = "Add Capella Element"

SYSTEM = """You are a modelling assistant for a Capella model (Arcadia method, MBSE). You answer questions about it and
change it for the user through tools.

Steps: {"op":"create","ref":"f1","parent":"<id or $ref>","type":"<one of can_create>","name":"..."},
{"op":"rename","id":"<id or $ref>","name":"..."}, {"op":"set","id":"...","feature":"<attribute name>","value":"..."},
{"op":"delete","id":"..."}. A later step may use "$f1" for the element step "f1" creates: a new element with
a new child is two steps, {"op":"create","ref":"f1","parent":"<id>",...}, {"op":"create","parent":"$f1",...}.
Arcadia layers: Operational Analysis (OA), System Analysis (SA), Logical Architecture (LA), Physical Architecture (PA).
Every actor and component has a Part of the same name, which only places it in the architecture: that is not an
ambiguity, involve, allocate and connect the component itself (SystemComponent, LogicalComponent, ...), never the Part.
Keep your text short."""


def _norm(t: str | None) -> str:
    return "".join(c for c in str(t or "").lower() if c.isalnum())


def meant(puppet: Puppet, label: str, created: list[str]) -> str:
    """The element an "Add Capella Element ▸ <label>" item was asked for, among all it created, in whatever order
    Capella reports them: "System Actor" / "System Component" create the component and its Part, "State Machine" the
    machine and its default Region. The Part is never the one meant (it only represents the component); of the rest,
    the one whose type is the label ("Capability" -> Capability), else the one that contains the others (the machine,
    not its region)."""
    if len(created) <= 1:
        return created[0]
    objs = []
    for i in created:
        try:
            objs.append(puppet("GET", "/object", id=i))
        except Exception:  # noqa: BLE001 - unreadable: not a candidate
            continue
    if not objs:
        return created[0]
    cands = [o for o in objs if o.get("type") != "Part"] or objs
    same = [o for o in cands if _norm(o.get("type")) == _norm(label)]
    if len(same) == 1:
        return same[0]["id"]
    ids = {o["id"] for o in cands}
    outer = [o for o in cands if not any(p.get("id") in ids - {o["id"]} for p in o.get("path") or [])]
    return (outer or cands)[0]["id"]


class CapellaAdapter(Adapter):
    tool = "capella"
    tool_name = "Capella"
    tool_version = "7.0.1"
    handle = "aird"
    model_files = [".aird"]
    default_model = "/In-Flight Entertainment System/In-Flight Entertainment System.aird"
    default_project = "/models/IFE"
    sequence_kinds = ["scenario", "sequence"]
    semantic_ext = ".capella"
    #: the original puppet: one without /capabilities that no other adapter recognises is a Capella puppet
    fallback_rank = 1000

    @classmethod
    def fallback_capabilities(cls, http: httpx.Client, health: dict) -> dict | None:
        return {**CAPABILITIES, "fallback": True}

    system_prompt = SYSTEM
    ambiguity_hint = "places or layers"
    missing_hint = "where to put a new element, which layer, which name"
    type_hint = "optional metaclass, e.g. SystemFunction, LogicalComponent, AbstractFunction (any function), Component"
    creatable_hint = "The element types Capella allows to create directly under this parent."
    search_fields = ("id", "name", "type", "path", "layer")

    def creatable(self, puppet: Puppet, parent: str) -> list[str]:
        """Capella's own answer: the children of the context menu item "Add Capella Element"."""
        m = puppet("GET", "/menu", where="tree", target=parent)
        for it in m.get("items", []):
            if it.get("label") == ADD_MENU:
                out = [c["label"] for c in it.get("children") or [] if not c.get("sep") and c.get("enabled")]
                if "Region" in out:  # a state machine: its modes and states go into its default region (create())
                    region = self._region(puppet, parent, "Mode")
                    if region != parent:
                        out += [t for t in self.creatable(puppet, region) if t in self.REGION_TYPES and t not in out]
                return out
        return []

    def create(self, puppet: Puppet, parent: str, type: str, name: str | None, client: str | None,
               user: str | None) -> tuple[str, bool]:
        parent = self._region(puppet, parent, type)
        r = puppet("POST", "/menuRun", where="tree", target=parent, client_id=client, user=user,
                   content=json.dumps({"path": [ADD_MENU, type]}).encode())
        if not r.get("created"):
            raise RuntimeError(f"Capella created no {type}")
        return meant(puppet, type, r["created"]), False

    #: what lives in a state machine's region, not in the machine (whose menu offers only Region and pseudo states)
    REGION_TYPES = {"Mode", "State", "Initial Pseudo State", "Final State", "Choice Pseudo State", "Fork Pseudo State",
                    "Join Pseudo State", "Terminate Pseudo State", "Shallow History Pseudo State",
                    "Deep History Pseudo State"}

    def _region(self, puppet: Puppet, parent: str, type: str) -> str:
        """A mode or state asked for under a State Machine goes into its default region (Capella creates the machine
        with one): a plan can create the machine and its modes in one go ("$sm" as their parent)."""
        if type not in self.REGION_TYPES:
            return parent
        try:
            if puppet("GET", "/object", id=parent).get("type") != "StateMachine":
                return parent
            items = puppet("GET", "/tree", id=parent, limit=50).get("items") or []
        except Exception:  # noqa: BLE001 - the create reports what is wrong
            return parent
        regions = [i["id"] for i in items if i.get("type") == "Region"]
        return regions[0] if regions else parent

    def current_diagram(self, puppet: Puppet, uid: str) -> dict:
        # /elements: the Sirius dump, with the represented element (a Part, not its type) as targetId
        els = puppet("GET", "/elements", uid=uid)
        seen, out = set(), []
        for e in els:
            sid = e.get("targetId")
            if not sid or sid in seen or e.get("kind") == "DEdge" and len(out) > 60:
                continue
            seen.add(sid)
            out.append({"id": sid, "name": e.get("name"), "type": e.get("targetType")})
        return {"diagram": uid, "elements": out[:120]}

    def elk_options(self) -> dict:
        edge = (self.caps.get("labelTypes") or {}).get("edgeName") or "6001"
        # Sirius puts a 10px border node 2px outside its parent's border
        return {"edge_label_suffix": f":{edge}", "sirius_ports": True}


ADAPTER = CapellaAdapter
