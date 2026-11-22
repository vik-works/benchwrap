#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
#
# SPDX-License-Identifier: Apache-2.0

"""The agentic showcase, done mechanically: no language model, every step an ordinary backend call.

  tools/capella/scripts/showcase_golden.py [http://localhost:8719] [--out DIR] [--no-save]

Runs against a backend on a fresh copy of the IFE sample (System Analysis), e.g. a puppet from
tools/capella/scripts/fresh.sh <name> <port> workbench and a backend on its own port. It changes the model: never
point it at a live stack.

Capability "Stream Video from a Cloud Provider" (Starlink retrofit: the aircraft streams video from a cloud streaming
provider over a satellite link), in the order an assistant would go, with the checkpoints where a person would look:
capability, actors (found or created) involved in it, actor and system functions, their allocation, functional
exchanges, a mode machine (Connected / Degraded / Offline) with the capability available in modes, a sunny-day and a
rainy-day exchange scenario (the rainy one with an ALT fragment: link lost -> onboard content), a capability SAB, ELK
layout, SVG export.

Each step prints what it did, how long it took and how many HTTP calls it needed, and is classified:
  ok          possible with the existing routes, as the agent would call them
  workaround  possible, but only through a detour (a diagram tool or matrix for what is a plain model relation)
  missing     not possible with the routes; what operation is missing is recorded
The report (step, status, mechanism, calls, ms, missing) goes to <out>/showcase_report.json; diagrams as SVG.

Needs the puppet's ordered scenario tools (SequenceOps: after=/cover= on /tool, and pick= answering Capella's
selection dialogs); with an older puppet the scenario steps are reported as missing.
"""

from __future__ import annotations

import json
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

BACKEND = next((a for a in sys.argv[1:] if a.startswith("http")), "http://localhost:8719").rstrip("/")
OUT = Path(sys.argv[sys.argv.index("--out") + 1]) if "--out" in sys.argv else Path("out/showcase")
SAVE = "--no-save" not in sys.argv
HEADERS = {"Content-Type": "application/json", "X-Client-Id": "showcase-golden", "X-User": "showcase%20(golden)"}

CAPABILITY = "Stream Video from a Cloud Provider"
ACTORS = {  # key: name (found by name among SA actors, else created)
    "passenger": "Passenger",
    "cloud": "Cloud Streaming Provider",
    "starlink": "Satellite Link Provider",
}
FUNCTIONS = {  # key: (name, allocated to: "system" or an actor key)
    "watch": ("Watch Streamed Video", "passenger"),
    "provide_stream": ("Provide Video Stream", "cloud"),
    "provide_link": ("Provide Satellite Link", "starlink"),
    "stream": ("Stream Video Content", "system"),
    "monitor": ("Monitor Satellite Link", "system"),
    "onboard": ("Play Onboard Content", "system"),
}
EXCHANGES = {  # key: (name, source function, target function)
    "select": ("Title Selection", "watch", "stream"),
    "request": ("Content Request", "stream", "provide_stream"),
    "video": ("Video Stream", "provide_stream", "stream"),
    "display": ("Video Display", "stream", "watch"),
    "link": ("Link Status", "provide_link", "monitor"),
    "onboard": ("Onboard Video Display", "onboard", "watch"),
}
MODES = ["Connected", "Degraded", "Offline"]
TRANSITIONS = [("initial", "Connected", None), ("Connected", "Degraded", "link degraded"),
               ("Degraded", "Connected", "link restored"), ("Degraded", "Offline", "link lost"),
               ("Offline", "Connected", "link restored"), ("Connected", "Offline", "link lost")]
AVAILABLE_IN = ["Connected", "Degraded"]  # streaming from the cloud needs the link


# ------------------------------------------------------------------------------------------------ HTTP + recording

class Step:
    """One step of the showcase: its calls, time, status, mechanism and (if any) the missing operation."""

    current: "Step | None" = None
    all: list["Step"] = []

    def __init__(self, n: str, title: str):
        self.n, self.title = n, title
        self.calls = 0
        self.status = "ok"
        self.mechanism: list[str] = []
        self.missing: str | None = None
        self.notes: list[str] = []
        self.ms = 0

    def __enter__(self):
        Step.current = self
        self.t0 = time.perf_counter()
        print(f"\n== {self.n} {self.title}")
        return self

    def __exit__(self, et, ev, tb):
        self.ms = round((time.perf_counter() - self.t0) * 1000)
        if et is not None:
            self.status = "failed"
            self.notes.append(f"{et.__name__}: {str(ev)[:300]}")
        print(f"   -> {self.status.upper()} · {self.calls} calls · {self.ms} ms"
              + (f" · missing: {self.missing}" if self.missing else ""))
        Step.all.append(self)
        Step.current = None
        return et is not None and et is not KeyboardInterrupt  # report and go on with the next step

    def via(self, mech: str):
        if mech not in self.mechanism:
            self.mechanism.append(mech)

    def note(self, text: str):
        self.notes.append(text)
        print("   " + text)


class HttpError(Exception):
    def __init__(self, status: int, body: str):
        super().__init__(f"HTTP {status}: {body[:400]}")
        self.status, self.body = status, body


def call(method: str, path: str, body: dict | None = None, raw: bool = False, **params):
    if Step.current:
        Step.current.calls += 1
    q = {k: v for k, v in params.items() if v is not None}
    url = BACKEND + path + ("?" + urllib.parse.urlencode(q) if q else "")
    data = json.dumps(body).encode() if body is not None else (b"" if method == "POST" else None)
    req = urllib.request.Request(url, data=data, method=method, headers=HEADERS)
    try:
        with urllib.request.urlopen(req, timeout=180) as r:
            b = r.read()
            return b if raw else json.loads(b or b"null")
    except urllib.error.HTTPError as e:
        raise HttpError(e.code, e.read().decode(errors="replace")) from None


def get(path, **p):
    return call("GET", path, **p)


def post(path, body=None, **p):
    return call("POST", path, body, **p)


# ------------------------------------------------------------------------------------------------ helpers (all routes)

def find(name: str, type: str, under: str | None = None) -> dict | None:
    """Exact-name element of a metaclass in System Analysis (optionally with a path fragment)."""
    r = get("/api/search", q=name, type=type, limit=50)
    for x in r["results"]:
        if x["name"] == name and x.get("layer") == "SystemAnalysis" and (under is None or under in (x.get("path") or "")):
            return x
    return None


def create(parent: str, label: str, name: str | None = None, prefer: str | None = None) -> str:
    """Capella's "Add Capella Element ▸ <label>" on a tree element (the assistant's create), then the name."""
    r = post("/api/menu/run", {"where": "tree", "target": parent, "path": ["Add Capella Element", label]})
    if not r.get("created"):
        raise RuntimeError(f"Capella created no {label} under {parent}")
    new = r["created"][0]
    if prefer:  # "System Actor" creates a Part and its SystemComponent, in no fixed order: take the one meant
        new = next((i for i in r["created"] if obj(i)["type"] == prefer), new)
    if name:
        rename(new, name)
    return new


def rename(id: str, name: str):
    post("/api/set", {"id": id, "feature": "name", "value": name, "force": True})


def obj(id: str) -> dict:
    return get(f"/api/object/{id}")


def refs(id: str, name: str) -> list[dict]:
    for r in obj(id)["references"]:
        if r["name"] == name:
            return r["targets"]
    return []


def views(uid: str) -> list[dict]:
    return get(f"/api/diagram/{uid}/map")["elements"]


def view_of(uid: str, semantic: str, kind: str | None = None) -> str | None:
    for e in views(uid):
        if (e.get("semanticId") == semantic or e.get("targetId") == semantic) and (kind is None or e["kind"] == kind):
            return e["uid"]
    return None


def tool(uid: str, name: str, **kw) -> dict:
    body = {"tool": name, **kw}
    r = post(f"/api/diagram/{uid}/tool", body)
    if not r.get("executed"):
        raise RuntimeError(f"tool {name} did not execute: {json.dumps(r.get('interactions'))[:300]}")
    return r


def new_diagram(target: str, kind: str, name: str) -> str:
    for d in get("/api/diagrams"):
        if d["name"] == name:
            return d["uid"]
    return post("/api/diagrams", {"id": target, "kind": kind, "name": name})["uid"]


def save_svg(uid: str, name: str) -> Path:
    OUT.mkdir(parents=True, exist_ok=True)
    p = OUT / f"{name}.svg"
    p.write_bytes(call("GET", f"/api/diagram/{uid}/svg", raw=True))
    return p


# ------------------------------------------------------------------------------------------------ the showcase

ids: dict[str, str] = {}
diagrams: dict[str, str] = {}
exports: list[Path] = []


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    st = get("/api/status")
    print(f"backend {BACKEND} · puppet {st.get('puppet')} · {st.get('tool')} · model {st.get('model')}")
    t_all = time.perf_counter()

    with Step("0", "Analyse: where things go in System Analysis") as s:
        s.via("GET /api/search (exact name + metaclass)")
        ids["cap_pkg"] = find("Capabilities", "CapabilityPkg")["id"]
        ids["structure"] = find("Structure", "SystemComponentPkg")["id"]
        ids["root_fn"] = find("Root System Function", "SystemFunction")["id"]
        sysc = [x for x in get("/api/search", q="", type="SystemComponent", limit=50)["results"]
                if x.get("layer") == "SystemAnalysis"]
        actors = {}
        for x in sysc:
            a = {v["name"]: v["value"] for v in obj(x["id"])["attributes"]}
            if a.get("actor") == "true":
                actors[x["name"]] = x["id"]
            elif "system" not in ids:  # the one non-actor component of System Analysis
                ids["system"] = x["id"]
        s.note(f"system {ids['system']}; actors in SA: {', '.join(sorted(actors))}")
        similar = [x["name"] for x in get("/api/search", q="Video", type="Capability")["results"]]
        s.note(f"capabilities about video (reuse candidates): {similar}")
        ids["_actors"] = json.dumps(actors)

    with Step("1", f"Capability “{CAPABILITY}” under SA Capabilities") as s:
        found = find(CAPABILITY, "Capability")
        if found:
            ids["cap"] = found["id"]
            s.note("exists already: reused")
        else:
            s.via("POST /api/menu/run Add Capella Element ▸ Capability + POST /api/set name")
            ids["cap"] = create(ids["cap_pkg"], "Capability", CAPABILITY)
        post("/api/set", {"id": ids["cap"], "feature": "description", "force": True,
                          "value": "<p>Starlink retrofit: the aircraft streams video from a cloud streaming provider "
                                   "over a satellite link; when the link is lost or degraded the IFE falls back to "
                                   "onboard content.</p>"})
        s.via("POST /api/set description")
        inv = [t["name"] for t in refs(ids["cap"], "involvedSystemComponents")]
        s.note(f"{ids['cap']}; involved on creation (Capella does it): {inv}")

    with Step("2", "Actors: find or create (Passenger, Cloud Streaming Provider, Satellite Link Provider)") as s:
        actors = json.loads(ids.pop("_actors"))
        for key, name in ACTORS.items():
            if name in actors:
                ids[key] = actors[name]
                s.note(f"{name}: found {ids[key]}")
            else:
                s.via("POST /api/menu/run Add Capella Element ▸ System Actor (on Structure) + /api/set name")
                ids[key] = create(ids["structure"], "System Actor", name, prefer="SystemComponent")
                s.note(f"{name}: created {ids[key]} (and its Part)")
        s.note("the menu creates Part + SystemComponent and reports both in 'created' (order not fixed): the "
               "assistant's create takes created[0], so it may hand the Part on as 'the actor' (names stay in sync, "
               "so it looks right, but involving or allocating the Part fails)")

    with Step("3", "Involve the actors in the capability (CapabilityInvolvement)") as s:
        s.status = "workaround"
        s.missing = ("link(relation=involves, source=capability, target=actor): creates a CapabilityInvolvement "
                     "(CtxFactory.createCapabilityInvolvement, capability.ownedCapabilityInvolvements += it, "
                     "involved = actor); /set refuses: involvedSystemComponents is derived, the involvement a "
                     "containment")
        cc = diagrams["cc"] = new_diagram(ids["cap"], "Contextual Capability", f"[CC] {CAPABILITY}")
        s.via("POST /api/diagrams kind=Contextual Capability")
        tool(cc, "actors", show=[ids[k] for k in ACTORS])
        s.via("POST /api/diagram/{cc}/tool actors (Insert/Remove Actors, show=ids)")
        cap_view = view_of(cc, ids["cap"])
        already = {t["id"] for t in refs(ids["cap"], "involvedSystemComponents")}
        for k in ACTORS:
            if ids[k] in already:
                continue
            tool(cc, "involved.actor", source=cap_view, target=view_of(cc, ids[k]))
        s.via("POST /api/diagram/{cc}/tool involved.actor (capability -> actor edge), per actor")
        inv = sorted(t["name"] for t in refs(ids["cap"], "involvedSystemComponents"))
        s.note(f"involved now: {inv}")

    with Step("4", "Actor and system functions under Root System Function") as s:
        s.via("POST /api/menu/run Add Capella Element ▸ System Function + /api/set name")
        for key, (name, _) in FUNCTIONS.items():
            f = find(name, "SystemFunction")
            ids["fn_" + key] = f["id"] if f else create(ids["root_fn"], "System Function", name)
        s.note("SA keeps actor functions with the system's, under Root System Function; 'actor function' is only "
               "their allocation")

    with Step("5", "Capability SAB with system and actors") as s:
        sab = diagrams["sab"] = new_diagram(ids["system"], "System Architecture Blank", f"[SAB] {CAPABILITY}")
        s.via("POST /api/diagrams kind=System Architecture Blank on the system")
        tool(sab, "actors.monopart", show=[ids[k] for k in ACTORS])
        s.via("POST /api/diagram/{sab}/tool actors.monopart (Insert/Remove Actors, show=ids)")
        shown = [e["name"] for e in views(sab) if e.get("semanticId") in {ids["system"], *(ids[k] for k in ACTORS)}]
        s.note(f"{sab}: boxes {shown}")

    with Step("6", "Allocate functions to actors and the system") as s:
        s.status = "workaround"
        s.missing = ("allocate(function, component): ComponentFunctionalAllocation (owned by the component, "
                     "sourceElement=component, targetElement=function); no tree menu offers it, so only a drop on "
                     "a diagram box does it")
        for key, (name, owner) in FUNCTIONS.items():
            comp = ids["system"] if owner == "system" else ids[owner]
            if any(t["id"] == comp for t in refs(ids["fn_" + key], "allocatingSystemComponents")):
                continue
            box = view_of(diagrams["sab"], comp)
            post(f"/api/diagram/{diagrams['sab']}/drop", {"id": ids["fn_" + key], "target": box, "x": 0, "y": 0})
        s.via("POST /api/diagram/{sab}/drop id=function target=part box (Capella's D&D allocation)")
        for key, (name, owner) in FUNCTIONS.items():
            al = [t["name"] for t in refs(ids["fn_" + key], "allocatingSystemComponents")]
            s.note(f"{name} -> {al}")

    with Step("7", "Functional exchanges between the functions") as s:
        s.status = "workaround"
        s.missing = ("create exchange(source function, target function, name): FunctionalExchange in the common "
                     "ancestor function + output/input FunctionPorts (FunctionalExchangeExt.createFunctionalExchange); "
                     "the tree offers ports but no exchange, so only the SAB/SDFB edge tool does it")
        sab = diagrams["sab"]
        for key, (name, src, tgt) in EXCHANGES.items():
            f = find(name, "FunctionalExchange")
            if f:
                ids["fe_" + key] = f["id"]
                continue
            r = tool(sab, "functional.exchange", source=view_of(sab, ids["fn_" + src], "node"),
                     target=view_of(sab, ids["fn_" + tgt], "node"))
            fe = [a["targetId"] for a in r["added"] if a.get("kind") == "DEdge" or a.get("targetType") == "FunctionalExchange"]
            ids["fe_" + key] = fe[-1]
            rename(fe[-1], name)
        s.via("POST /api/diagram/{sab}/tool functional.exchange (function view -> function view) + /api/set name")
        s.note(f"{len(EXCHANGES)} exchanges, ports created by Capella")

    with Step("8", "Modes: a mode machine on the system (Connected / Degraded / Offline) with transitions") as s:
        s.status = "workaround"
        s.missing = ("create transition(source state, target state, trigger?): StateTransition in the region "
                     "(CapellacommonFactory.createStateTransition, source/target set); the tree offers no "
                     "transition, so only the MSM edge tool does it")
        old = [x["name"] for x in get("/api/search", q="Degraded", type="Mode")["results"]]
        s.note(f"existing modes named like ours (reuse candidates, other machine): {old}")
        sm = find("Connectivity Modes", "StateMachine")
        if sm:
            ids["sm"] = sm["id"]
        else:
            ids["sm"] = create(ids["system"], "State Machine", "Connectivity Modes")
        s.via("POST /api/menu/run Add Capella Element ▸ State Machine (on the system) + /api/set name")
        region = get("/api/tree", id=ids["sm"])["items"][0]["id"]
        s.via("GET /api/tree (the default region Capella creates)")
        ids["initial"] = create(region, "Initial Pseudo State")
        for m in MODES:
            ids["mode_" + m] = create(region, "Mode", m)
        s.via("POST /api/menu/run Add Capella Element ▸ Mode / Initial Pseudo State (on the region)")
        msm = diagrams["msm"] = new_diagram(region, "Mode State Machine", "[MSM] Connectivity Modes")
        s.via("POST /api/diagrams kind=Mode State Machine on the region")
        vv = {m: view_of(msm, ids["mode_" + m]) for m in MODES}
        vv["initial"] = view_of(msm, ids["initial"])
        for a, b, trig in TRANSITIONS:
            r = tool(msm, "transition", source=vv[a], target=vv[b])
            t = [x["targetId"] for x in r["added"] if x.get("targetType") == "StateTransition"]
            if trig and t:
                rename(t[0], trig)
        s.via("POST /api/diagram/{msm}/tool transition (state view -> state view) + /api/set name")
        s.note(f"{len(MODES)} modes, {len(TRANSITIONS)} transitions; guards/triggers as names only (a trigger is an "
               "event reference: /set would take one, but the IFE has no fitting events)")

    with Step("9", "Capability available in modes Connected, Degraded") as s:
        s.status = "workaround"
        s.missing = ("add to a many-valued reference: link(capability, availableInStates, mode) / "
                     "{op:'add', id, feature, value} (AddCommand on AbstractCapability.availableInStates); /set "
                     "refuses many-valued features")
        try:
            post("/api/set", {"id": ids["cap"], "feature": "availableInStates", "value": ids["mode_Connected"],
                              "force": True})
        except HttpError as e:
            s.note(f"/api/set availableInStates -> {e.status} (expected: many-valued)")
        mx = diagrams["matrix"] = new_diagram(ids["sm"], "Contextual State And Mode - Matrix",
                                              "[CFSMM] Connectivity Modes")
        s.via("POST /api/diagrams kind=Contextual State And Mode - Matrix on the machine")
        t = get(f"/api/table/{mx}")
        col = {c["label"]: c["uid"] for c in t["columns"]}
        line = next(l["uid"] for l in t["lines"] if l.get("targetId") == ids["cap"])
        for m in AVAILABLE_IN:
            post(f"/api/table/{mx}/cell", {"line": line, "column": col[m], "value": "X"})
        s.via("POST /api/table/{matrix}/cell value=X (capability line × mode column)")
        s.note(f"availableInStates: {[x['name'] for x in refs(ids['cap'], 'availableInStates')]}")

    with Step("10", "Involve the functions in the capability") as s:
        s.status = "missing"
        s.missing = ("link(relation=involves, source=capability, target=function): "
                     "AbstractFunctionAbstractCapabilityInvolvement (InteractionFactory."
                     "createAbstractFunctionAbstractCapabilityInvolvement, capability."
                     "ownedAbstractFunctionAbstractCapabilityInvolvements += it, involved = function); no menu, no "
                     "diagram tool (the capability SDFB only shows functions), no matrix")
        s.note("skipped: no route; the scenarios below carry the functions through their exchanges")

    def scenario(key: str, name: str) -> tuple[str, str]:
        found = find(name, "Scenario")
        sc = found["id"] if found else create(ids["cap"], "Scenario", name)
        post("/api/set", {"id": sc, "feature": "kind", "value": "DATA_FLOW", "force": True})
        uid = diagrams[key] = new_diagram(sc, "Component Exchanges Scenario", name)
        return sc, uid

    def lifelines(uid: str, parts: list[str]) -> dict[str, str]:
        """Instance roles for the actors' parts (the system's comes with the diagram); the default-execution view
        of each lifeline by component id (what a message starts and ends on)."""
        tool(uid, "actors", show=parts)
        out = {}
        for ll in get(f"/api/diagram/{uid}/scenario")["lifelines"]:
            out[ll["type"]["id"]] = ll["views"][1]
            out["ir_" + ll["type"]["id"]] = ll["id"]
        return out

    def message(uid: str, ll: dict, fe: str, after: str | None = None) -> str:
        """A message carrying exchange fe, after event `after` (default: at the end). Returns the id to put the
        next message after: the execution the message opens (Capella: an asynchronous call starts one on the
        receiver), else the message."""
        src_fn, tgt_fn = EXCHANGES[fe][1], EXCHANGES[fe][2]
        own = lambda f: ids["system"] if FUNCTIONS[f][1] == "system" else ids[FUNCTIONS[f][1]]  # noqa: E731
        before = {x["id"] for x in get(f"/api/diagram/{uid}/scenario")["rows"] if x["k"] == "message"}
        tool(uid, "functional.exchange", source=ll[own(src_fn)], target=ll[own(tgt_fn)],
             pick=[ids["fe_" + fe]], after=after)
        rows = get(f"/api/diagram/{uid}/scenario")["rows"]
        new = [x for x in rows if x["k"] == "message" and x["id"] not in before]
        if not new:
            raise RuntimeError(f"no message for {fe}")
        opens = new[0].get("opens") or []
        return opens[0]["execution"] if opens else new[0]["id"]

    def parts_of(keys):
        out = []
        for k in keys:
            p = [t for t in refs(ids[k], "representingParts")]
            out.append(p[0]["id"])
        return out

    with Step("11", "Sunny-day exchange scenario (ES) under the capability") as s:
        s.status = "workaround"
        s.missing = ("new diagram from a menu that creates its target: “New Diagram / Table… ▸ Exchange Scenario” "
                     "on the capability creates Scenario + ES in one go; /menuRun refuses newDiagram items, "
                     "/createDiagram needs the Scenario first")
        sc, uid = scenario("es_sunny", "[ES] Stream Video (sunny day)")
        ids["sc_sunny"] = sc
        s.via("POST /api/menu/run Add Capella Element ▸ Scenario + /api/set kind=DATA_FLOW + POST /api/diagrams "
              "kind=Component Exchanges Scenario")
        ll = lifelines(uid, parts_of(["passenger", "cloud"]))
        s.via("POST /api/diagram/{es}/tool actors (Insert/Remove lifelines, show=part ids)")
        for fe in ["select", "request", "video", "display"]:
            message(uid, ll, fe)
        s.via("POST /api/diagram/{es}/tool functional.exchange source/target=lifeline executions pick=exchange "
              "(appended; NEW: ordered tools + selection-dialog answer)")
        rows = get(f"/api/diagram/{uid}/scenario")["rows"]
        s.note("messages: " + " -> ".join(x["name"] for x in rows if x["k"] == "message"))

    with Step("12", "Rainy-day exchange scenario with ALT (link available / link lost -> onboard content)") as s:
        s.status = "workaround"
        s.missing = "as 11 (Scenario first, then the diagram)"
        sc, uid = scenario("es_rainy", "[ES] Stream Video (rainy day: link lost)")
        ids["sc_rainy"] = sc
        ll = lifelines(uid, parts_of(["passenger", "cloud", "starlink"]))
        message(uid, ll, "select")
        message(uid, ll, "link")
        cover = [ll["ir_" + ids["system"]], ll["ir_" + ids["passenger"]], ll["ir_" + ids["cloud"]]]
        r = tool(uid, "alt", cover=cover)
        cf = next(a["targetId"] for a in r["added"] if a.get("targetType") == "CombinedFragment")
        op1 = next(a["targetId"] for a in r["added"] if a.get("targetType") == "InteractionOperand")
        s.via("POST /api/diagram/{es}/tool alt cover=instance roles (NEW)")
        rename(op1, "link available")
        m = message(uid, ll, "request", after=op1)
        m = message(uid, ll, "video", after=m)
        message(uid, ll, "display", after=m)
        cf_view = view_of(uid, cf)
        r = tool(uid, "operand", container=cf_view)
        op2 = next(a["targetId"] for a in r["added"] if a.get("targetType") == "InteractionOperand")
        rename(op2, "link lost: onboard content")
        s.via("POST /api/diagram/{es}/tool operand container=fragment view (NEW)")
        after = op2
        try:
            had = {x["id"] for x in get(f"/api/diagram/{uid}/scenario")["rows"]}
            tool(uid, "state.mode", container=ll[ids["system"]], pick=[ids["mode_Offline"]], after=op2)
            after = next((x["id"] for x in get(f"/api/diagram/{uid}/scenario")["rows"]
                          if x["id"] not in had and x["k"] not in ("end", "close")), op2)
            s.via("POST /api/diagram/{es}/tool state.mode container=system execution pick=mode after=operand (NEW)")
        except (HttpError, RuntimeError) as e:
            s.note(f"state fragment Offline not created: {str(e)[:200]}")
        message(uid, ll, "onboard", after=after)
        s.via("messages inside operands: after=<operand id> / after=<previous message id> (NEW)")
        rows = get(f"/api/diagram/{uid}/scenario")["rows"]
        s.note("outline: " + " | ".join(("  " * x.get("depth", 0)) + (x.get("name") or x.get("op") or x["k"])
                                       for x in rows if x["k"] in ("message", "open", "operand", "state", "close")))
        s.note("operand guards as operand names: a guard is a Constraint with an OpaqueExpression (containment), "
               "out of /set's reach")

    with Step("13", "Capability SAB: insert what the scenarios use (accelerator), ELK layout, SVG") as s:
        sab2 = diagrams["sab_ctx"] = new_diagram(ids["system"], "System Architecture Blank",
                                                 f"[SAB] {CAPABILITY} (from scenarios)")
        tool(sab2, "elements.from.scenario", pick=[ids["sc_sunny"], ids["sc_rainy"]])
        s.via("POST /api/diagrams + /tool elements.from.scenario pick=scenarios (Capella accelerator)")
        # the CC and the MSM too: what tools create lands at (0, 0) when no position is given
        for uid in (diagrams["sab"], sab2, diagrams["cc"], diagrams["msm"]):
            pinned = [e["uid"] for e in views(uid) if e.get("pinned")]
            if pinned:
                post(f"/api/diagram/{uid}/pin", {"elements": pinned, "pinned": False})
            r = post(f"/api/diagram/{uid}/elk")
            s.note(f"ELK {uid}: {r.get('nodes')} boxes, {r.get('edges')} edges, timings {r.get('timings')}")
        s.via("POST /api/diagram/{sab}/pin pinned=false (dropped boxes are pinned) + POST /api/diagram/{sab}/elk")
        for key, uid in diagrams.items():
            if key == "matrix":
                continue
            exports.append(save_svg(uid, key))
        s.via("GET /api/diagram/{uid}/svg")
        s.note("exported: " + ", ".join(str(p) for p in exports))

    if SAVE:
        with Step("14", "Save (the historian commits it)") as s:
            post("/api/save")
            s.via("POST /api/save")

    total = round(time.perf_counter() - t_all, 1)
    report = {"backend": BACKEND, "seconds": total, "ids": ids, "diagrams": diagrams,
              "exports": [str(p) for p in exports],
              "steps": [{"step": x.n, "title": x.title, "status": x.status, "mechanism": x.mechanism,
                         "calls": x.calls, "ms": x.ms, "missing": x.missing, "notes": x.notes} for x in Step.all]}
    (OUT / "showcase_report.json").write_text(json.dumps(report, indent=1, ensure_ascii=False))
    print(f"\n{'step':<5}{'status':<12}{'calls':>6}{'ms':>8}  title")
    for x in Step.all:
        print(f"{x.n:<5}{x.status:<12}{x.calls:>6}{x.ms:>8}  {x.title}")
    print(f"total {total} s, {sum(x.calls for x in Step.all)} calls · report {OUT / 'showcase_report.json'}")
    return 1 if any(x.status == "failed" for x in Step.all) else 0


if __name__ == "__main__":
    sys.exit(main())
