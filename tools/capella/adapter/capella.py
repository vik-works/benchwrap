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

    review_hint = ("Review one Arcadia layer (OA, SA, LA, PA) of the model, or only what is under or involved in one "
                   "element (a capability, a function, a component): functions not allocated or without exchanges, "
                   "traceability gaps to the layers above and below, capabilities without actors, functions or "
                   "scenarios, components without functions, exchanges not allocated, missing descriptions, functional "
                   "chains with errors. One call "
                   "answers \"review\", \"what is missing\", \"is it complete\" and every \"which ... have no / are "
                   "not ...\" question about these (e.g. capabilities without a scenario, functions not allocated, "
                   "which chains are broken): use "
                   "it instead of walking the tree.")

    def review(self, puppet: Puppet, layer: str | None, under: str | None) -> dict:
        return review(puppet, layer, under)


# ------------------------------------------------------------------------------------------------ model review
# Facts, not opinions: each check is an Arcadia rule that /object's (derived) references answer directly. /object leaves
# out references without targets, so a missing name means "none".

LAYERS = {"OA": "OperationalAnalysis", "SA": "SystemAnalysis", "LA": "LogicalArchitecture", "PA": "PhysicalArchitecture"}
LAYER_NAMES = {"OA": "Operational Analysis", "SA": "System Analysis", "LA": "Logical Architecture",
               "PA": "Physical Architecture"}
ORDER = ["OA", "SA", "LA", "PA"]
FUNCTION = {"OA": "OperationalActivity", "SA": "SystemFunction", "LA": "LogicalFunction", "PA": "PhysicalFunction"}
COMPONENT = {"OA": "Entity", "SA": "SystemComponent", "LA": "LogicalComponent", "PA": "PhysicalComponent"}
CAPABILITY = {"OA": "OperationalCapability", "SA": "Capability", "LA": "CapabilityRealization",
              "PA": "CapabilityRealization"}
ALLOCATING = ("allocationBlocks", "allocatorEntities", "allocatingSystemComponents", "allocatingLogicalComponents",
              "allocatingPhysicalComponents", "componentFunctionalAllocations")
INVOLVED_ACTORS = ("involvedEntities", "involvedSystemComponents", "involvedComponents")
INVOLVED_FUNCTIONS = ("involvedAbstractFunctions", "involvedActivities", "involvedFunctions")
EXAMPLES = 40


def _has(o: dict, *names: str) -> bool:
    return any(r.get("count") for r in o.get("references") or [] if r.get("name") in names)


def _refs(o: dict, *names: str) -> list[dict]:
    return [t for r in o.get("references") or [] if r.get("name") in names for t in r.get("targets") or []]


def _described(o: dict) -> bool:
    return any(a.get("name") == "description" and str(a.get("value") or "").strip() for a in o.get("attributes") or [])


def _layer_key(v: str | None) -> str | None:
    if not v:
        return None
    v = str(v).strip()
    for k, full in LAYERS.items():
        if v.upper() == k or v.replace(" ", "").lower() == full.lower():
            return k
    return None


def review(puppet: Puppet, layer: str | None, under: str | None) -> dict:
    """The checks of one layer, or of what is under one element (its path) or involved in it (a capability)."""
    from concurrent.futures import ThreadPoolExecutor

    scope = puppet("GET", "/object", id=under) if under else None
    key = _layer_key(layer)
    if scope and not key:
        key = next((k for k, full in LAYERS.items() if any(p.get("type") == full for p in scope.get("path") or [])),
                   None)
    if not key:
        raise ValueError("give layer: OA, SA, LA or PA (or under: an element's id)")
    pool = ThreadPoolExecutor(6)

    def objects(type: str) -> list[dict]:
        hits = puppet("GET", "/search", q="", type=type, limit=1000).get("results") or []
        hits = [h for h in hits if h.get("layer") == LAYERS[key] and h.get("type") == type]
        return [o for o in pool.map(lambda h: puppet("GET", "/object", id=h["id"]), hits) if o.get("id")]

    involved: set[str] | None = None
    if scope and scope.get("type") in CAPABILITY.values():  # a capability: what it involves, and itself
        involved = {scope["id"]} | {t["id"] for t in _refs(scope, *INVOLVED_ACTORS, *INVOLVED_FUNCTIONS)}

    def in_scope(o: dict) -> bool:
        if not scope:
            return True
        if involved is not None:
            return o["id"] in involved
        return o["id"] == scope["id"] or any(p.get("id") == scope["id"] for p in o.get("path") or [])

    i = ORDER.index(key)
    above, below = (ORDER[i - 1] if i else None), (ORDER[i + 1] if i < 3 else None)
    findings: list[dict] = []
    passed: list[str] = []
    ids: dict[str, str] = {}

    def finding(check: str, items: list[dict], hint: str = "") -> None:
        if not items:
            passed.append(check)
            return
        for o in items[:EXAMPLES]:
            ids.setdefault(str(o.get("name")), o["id"])
        findings.append({"check": check, "count": len(items), "elements": [o.get("name") for o in items[:EXAMPLES]],
                         **({"not_listed": len(items) - EXAMPLES} if len(items) > EXAMPLES else {}),
                         **({"note": hint} if hint else {})})

    fns = [o for o in objects(FUNCTION[key]) if in_scope(o)]
    roots = [o for o in fns if not any(p.get("type") == FUNCTION[key] for p in o.get("path") or [])]
    leaves = [o for o in fns if o not in roots and not _has(o, "subFunctions", "ownedFunctions", "containedSystemFunctions",
                                                                "containedLogicalFunctions", "containedPhysicalFunctions",
                                                                "childrenSystemFunctions", "childrenLogicalFunctions",
                                                                "childrenPhysicalFunctions")]
    word = "activities" if key == "OA" else "functions"
    finding(f"leaf {word} not allocated to any {'entity' if key == 'OA' else 'component or actor'}",
            [o for o in leaves if not _has(o, *ALLOCATING)])
    finding(f"leaf {word} without any exchange (no incoming, no outgoing)",
            [o for o in leaves if not _has(o, "incoming", "outgoing")])
    if below:
        finding(f"leaf {word} not realized by any function of {LAYER_NAMES[below]}",
                [o for o in leaves if not _has(o, "inFunctionRealizations", "realizingSystemFunctions",
                                               "realizingLogicalFunctions", "realizingPhysicalFunctions")],
                "fine where the lower layer is not modelled yet")
    if above:
        finding(f"leaf functions realizing nothing in {LAYER_NAMES[above]}",
                [o for o in leaves if not _has(o, "outFunctionRealizations", "realizedOperationalActivities",
                                               "realizedSystemFunctions", "realizedLogicalFunctions")],
                "fine for functions this layer adds")

    caps = [o for o in objects(CAPABILITY[key]) if in_scope(o)]
    finding("capabilities involving no actor, entity or component", [o for o in caps if not _has(o, *INVOLVED_ACTORS)])
    finding(f"capabilities involving no {word[:-1] if key != 'OA' else 'activity'}",
            [o for o in caps if not _has(o, *INVOLVED_FUNCTIONS)])
    if key == "SA":
        finding("capabilities not realized by a capability realization of Logical Architecture",
                [o for o in caps if not _has(o, "realizingCapabilityRealizations")])
    if caps:
        def scenarios(o: dict) -> int:
            items = puppet("GET", "/tree", id=o["id"], limit=200).get("items") or []
            return sum(1 for c in items if c.get("type") == "Scenario")
        counts = list(pool.map(scenarios, caps))
        finding("capabilities without any scenario", [o for o, n in zip(caps, counts) if not n])

    comps = [o for o in objects(COMPONENT[key]) if in_scope(o)] if key != "OA" else []
    idle = [o for o in comps if not _has(o, "allocatedFunctions")
            and not any(a.get("name") == "nature" and a.get("value") == "NODE" for a in o.get("attributes") or [])]

    def parent_of_components(o: dict) -> bool:  # a container: its parts do the work
        items = puppet("GET", "/tree", id=o["id"], limit=200).get("items") or []
        return any(str(c.get("type", "")).endswith("Component") for c in items)
    finding("components and actors with no function allocated",
            [o for o, p in zip(idle, pool.map(parent_of_components, idle)) if not p],
            "node components (hardware) host behaviour components instead")
    if key == "SA":
        finding("actors not involved in any capability",
                [o for o in comps if not _has(o, "involvingCapabilities")
                 and any(a.get("name") == "actor" and str(a.get("value")) == "true" for a in o.get("attributes") or [])])

    if key != "OA" and (not scope or involved is None):
        exs = [o for o in objects("FunctionalExchange") if in_scope(o)]
        finding("functional exchanges not allocated to a component exchange",
                [o for o in exs if not _has(o, "allocatingComponentExchanges")])
    else:
        exs = []

    finding("elements without a description", [o for o in caps + leaves + comps if not _described(o)])

    # functional chains (and OA processes) a scenario could not be made of faithfully: the converter's findings
    from benchwrap import chain_scenario

    chains = [h for h in puppet("GET", "/search", q="", type="FunctionalChain", limit=500).get("results") or []
              if h.get("layer") == LAYERS[key]]
    chains = [o for o in pool.map(lambda h: puppet("GET", "/object", id=h["id"]), chains) if o.get("id") and in_scope(o)]

    def chain_errors(o: dict) -> list[str]:
        try:
            r = chain_scenario.convert(puppet, o["id"], check=False)
        except Exception:  # noqa: BLE001 - a chain that cannot be read is not this check's finding
            return []
        return [f["check"] for f in r["findings"] if f["severity"] == "error"]

    broken = [(o, e) for o, e in zip(chains, pool.map(chain_errors, chains)) if e]
    finding("functional chains with errors (empty, broken up, a function no component performs, a split without "
            "its join)", [o for o, _ in broken],
            "chain_to_scenario on one of them lists what is wrong and how to fix it" if broken else "")
    pool.shutdown(wait=False)
    return {"layer": LAYER_NAMES[key], **({"scope": scope.get("name")} if scope else {}),
            "checked": {word: len(fns), "capabilities": len(caps), "components": len(comps), "exchanges": len(exs),
                        "functional chains": len(chains)},
            "findings": findings or "no findings",
            "passed": passed,
            "how": "findings list the elements by name (up to 40 each; find_elements gives an id for a plan); "
                   "'passed': checks with no finding, i.e. none of those in this scope",
            "_ids": ids}


ADAPTER = CapellaAdapter
