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

SYSTEM = """You are a modelling assistant for a Capella model (Arcadia method, MBSE). You change it for the user through
tools, in two phases. Never invent ids: use ids from tool results, or "$<ref>" for an element an earlier step creates.

Phase "understand" (the user made a new request, or corrected your understanding):
- Look up everything the request refers to: find_elements, list_children, get_element, current_diagram.
- Then call confirm_needs and stop. Say what you understood in model terms (which elements, where), the assumptions
  you made, and questions you cannot decide yourself.
- A name found in several places or layers when the request does not say which one: that is a question.
- Something the request refers to does not exist: say so as a question. A request missing what you need (where to
  put a new element, which layer, which name) is a question too. Do not fill gaps with guesses.

Phase "plan" (the user confirmed, or rejected a plan with a comment):
- For every parent you create under, call what_can_i_create(parent_id) and use one of its types, spelled exactly.
- Call propose_plan with all steps. Nothing changes until the user approves.
- A rejected plan comes with the user's comment: revise the plan accordingly.

Steps: {"op":"create","ref":"f1","parent":"<id or $ref>","type":"<from what_can_i_create>","name":"..."},
{"op":"rename","id":"<id or $ref>","name":"..."}, {"op":"set","id":"...","feature":"<attribute name>","value":"..."},
{"op":"delete","id":"..."}. A later step may use "$f1" for the element step "f1" creates.
Arcadia layers: Operational Analysis (OA), System Analysis (SA), Logical Architecture (LA), Physical Architecture (PA).
Keep your text short."""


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
    type_hint = "optional metaclass, e.g. SystemFunction, LogicalComponent, AbstractFunction (any function), Component"
    creatable_hint = "The element types Capella allows to create directly under this parent."
    search_fields = ("id", "name", "type", "path", "layer")

    def creatable(self, puppet: Puppet, parent: str) -> list[str]:
        """Capella's own answer: the children of the context menu item "Add Capella Element"."""
        m = puppet("GET", "/menu", where="tree", target=parent)
        for it in m.get("items", []):
            if it.get("label") == ADD_MENU:
                return [c["label"] for c in it.get("children") or [] if not c.get("sep") and c.get("enabled")]
        return []

    def create(self, puppet: Puppet, parent: str, type: str, name: str | None, client: str | None,
               user: str | None) -> tuple[str, bool]:
        r = puppet("POST", "/menuRun", where="tree", target=parent, client_id=client, user=user,
                   content=json.dumps({"path": [ADD_MENU, type]}).encode())
        if not r.get("created"):
            raise RuntimeError(f"Capella created no {type}")
        return r["created"][0], False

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
