#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
#
# SPDX-License-Identifier: Apache-2.0

"""Test functional chains for chain_to_scenario (the assistant's chain -> exchange scenario) on the IFE sample, built
through BenchWrap like a user would: five Logical Architecture chains named "[FX] ...", each with its description
diagram -- linear, OR with guards, AND in parallel, ITERATE, and one broken on purpose (an OR without its join, a branch
without a guard, a gap, a function no component performs, a function connected to nothing). agent_eval.py's chain-*
tasks need them.

  FX_BACKEND=http://localhost:8711 FX_PUPPET=http://localhost:8643 tools/capella/scripts/chain_fixtures.py

TEST STACKS ONLY: it deletes every "[FX] " chain and function first (rebuilds are repeatable). Every change carries
X-User / X-Client-Id "chain-fixture" (per-user undo). Built with the chain diagram's palette (involve.function /
involve.exchange answer Capella's selection dialog with pick=), Add Capella Element (chains, constraints, the
unallocated function) and /api/set (names, SequenceLink.condition, the guard's OpaqueExpression bodies; a puppet
without list support in /set refuses bodies, and the guard text is then the constraint's name).
"""
import json
import os
import re
from pathlib import Path

import httpx

M = "/In-Flight Entertainment System/In-Flight Entertainment System.aird"
P = os.environ.get("FX_PUPPET", "http://localhost:8643"); B = os.environ.get("FX_BACKEND", "http://localhost:8711")
H = {"X-User": "chain-fixture", "X-Client-Id": "chain-fixture"}
pc = httpx.Client(base_url=P, timeout=120); bc = httpx.Client(base_url=B, timeout=180, headers=H)
def obj(i): return pc.get("/object", params={"model": M, "id": i}).json()
def refs(o): return {r["name"]: r["targets"] for r in o.get("references", [])}
def attrs(o): return {a["name"]: a["value"] for a in o.get("attributes", [])}
def search(t, q=None):
    p = {"model": M, "type": t}
    if q: p["q"] = q
    return pc.get("/search", params=p).json()["results"]
def tree(i): return pc.get("/tree", params={"model": M, "id": i, "filters": "", "limit": 300}).json()["items"]
def find(t, name):
    r = [x for x in search(t, name) if x["name"] == name]
    if not r: raise KeyError(f"{t} {name!r}")
    return r
def fid(name, layer="LogicalArchitecture"):
    return [x for x in find("LogicalFunction", name) if x.get("layer") == layer][0]["id"]
def tool(U, **b):
    r = bc.post(f"/api/diagram/{U}/tool", json=b)
    if r.status_code >= 400: raise RuntimeError(f"{b.get('tool')}: {r.status_code} {r.text[:300]}")
    return r.json()
def show(r, b=""):
    ints = [{k:(v if k!="available" else [(a["name"],a["id"][:8]) for a in v][:12]) for k,v in i.items()} for i in r.get("interactions",[])]
    print(b, r.get("executed"), r.get("semanticDelta"), [(a["kind"], a.get("name"), a.get("targetType"), a["uid"], a.get("targetId")) for a in r.get("added",[])], json.dumps(ints)[:700])
def nodes(U):
    return bc.get(f"/api/diagram/{U}/map").json()["elements"]
def picked(U, choice, **b):
    """Run a tool that asks a selection dialog: first unanswered (to read the choices), then with the one named."""
    r = tool(U, **b)
    dl = [i for i in r.get("interactions", []) if i.get("dialog") == "SelectElementsDialog"]
    if not dl: return r
    ids = [a["id"] for a in dl[0]["available"] if a["name"] == choice or a["id"] == choice]
    if not ids: raise KeyError(f"{b.get('tool')}: {choice!r} not offered: {[a['name'] for a in dl[0]['available']][:20]}")
    return tool(U, **b, pick=[ids[0]])



LAYER = "LogicalArchitecture"
CAP_NAME = "Provide Audio and Video Intercommunication Means"
ADD = "Add Capella Element"
OUT = Path(os.environ.get("FX_OUT", "chain-fixtures.json"))


def norm(s: str | None) -> str:
    return re.sub(r"\s+", " ", s or "").strip()


def post(path: str, body: dict) -> dict:
    r = bc.post(path, json=body)
    if r.status_code >= 400:
        raise RuntimeError(f"{path}: {r.status_code} {r.text[:300]}")
    return r.json()


def add(target: str, kind: str) -> str:
    r = post("/api/menu/run", {"where": "tree", "target": target, "targetId": target, "path": [ADD, kind]})
    if not r.get("created"):
        raise RuntimeError(f"{ADD} > {kind} under {target}: created nothing {r}")
    c = r["created"][0]
    return c if isinstance(c, str) else c["id"]


def set_(id: str, feature: str, value) -> dict:
    return post("/api/set", {"id": id, "feature": feature, "value": value, "force": True})


def tool(uid: str, **b) -> dict:
    return post(f"/api/diagram/{uid}/tool", b)


def picked(uid: str, choice: str, **b) -> dict:
    """A tool that asks Capella's selection dialog: once unanswered (the choices), then with the one named."""
    r = tool(uid, **b)
    dl = [i for i in r.get("interactions", []) if i.get("dialog") == "SelectElementsDialog"]
    if not dl:
        return r
    ids = [a["id"] for a in dl[0]["available"] if norm(a["name"]) == norm(choice) or a["id"] == choice]
    if not ids:
        raise KeyError(f"{b.get('tool')}: {choice!r} not offered; offered: {[a['name'] for a in dl[0]['available']][:30]}")
    return tool(uid, **b, pick=[ids[0]])


def added(r: dict, ttype: str) -> dict:
    a = [x for x in r.get("added", []) if x.get("targetType") == ttype]
    if not a:
        raise RuntimeError(f"no {ttype} added: {json.dumps(r)[:400]}")
    return a[0]


# ------------------------------------------------------------------------------------------------ the chains
# nodes: key -> ("fn", function name) | ("and" | "or" | "it",), with a grid position (col, row)
# edges: ("ex", src, tgt, exchange name) | ("sl", src, tgt, guard text or None)
UNALLOCATED = "[FX] Log Broadcast"

CHAINS = [
    {"name": "[FX] Linear", "nodes": {
        "cmd": ("fn", "Command Airline-Imposed Video Broadcast", 0, 0),
        "cap": ("fn", "Capture Imposed Video Selections", 1, 0),
        "proc": ("fn", "Process Imposed Video Controls", 2, 0),
        "prep": ("fn", "Prepare Broadcasts", 3, 0),
        "bcast": ("fn", "Broadcast Audio Video Stream", 4, 0)},
     "edges": [("ex", "cmd", "cap", "Imposed Video Play Selection"),
               ("ex", "cap", "proc", "Imposed Video Play Selection"),
               ("ex", "proc", "prep", "Imposed Video Control Command"),
               ("ex", "prep", "bcast", "Broadcast Data")]},
    {"name": "[FX] Or with guards", "nodes": {
        "prep": ("fn", "Prepare Broadcasts", 0, 1),
        "bcast": ("fn", "Broadcast Audio Video Stream", 1, 1),
        "or1": ("or", None, 2, 1),
        "video": ("fn", "Play Video Stream on Cabin Screen", 3, 0),
        "watch": ("fn", "Watch Imposed Movie on Cabin Screen", 4, 0),
        "fwd": ("fn", "Forward Audio Stream to Aircraft Cabin Speakers", 3, 2),
        "audio": ("fn", "Play Audio on Cabin Aircraft Speakers", 4, 2),
        "or2": ("or", None, 5, 1)},
     "edges": [("ex", "prep", "bcast", "Broadcast Data"),
               ("sl", "bcast", "or1", None),
               ("sl", "or1", "video", "video selected"),
               ("sl", "or1", "fwd", "audio only"),
               ("ex", "bcast", "video", "Video Stream"),
               ("ex", "bcast", "fwd", "Audio Stream"),
               ("ex", "video", "watch", "Played Video"),
               ("ex", "fwd", "audio", "Audio Stream"),
               ("sl", "watch", "or2", None),
               ("sl", "audio", "or2", None)]},
    {"name": "[FX] And parallel", "nodes": {
        "proc": ("fn", "Process Imposed Video Controls", 0, 1),
        "prep": ("fn", "Prepare Broadcasts", 1, 1),
        "and1": ("and", None, 2, 1),
        "store": ("fn", "Store Digital Media", 3, 0),
        "bcast": ("fn", "Broadcast Audio Video Stream", 3, 2),
        "video": ("fn", "Play Video Stream on Cabin Screen", 4, 2),
        "and2": ("and", None, 5, 1),
        "recv": ("fn", "Receive Imposed Video Playing Status", 6, 1)},
     "edges": [("ex", "proc", "prep", "Imposed Video Control Command"),
               ("sl", "prep", "and1", None),
               ("sl", "and1", "store", None),
               ("sl", "and1", "bcast", None),
               ("ex", "prep", "store", "Media IDs"),
               ("ex", "prep", "bcast", "Broadcast Data"),
               ("ex", "bcast", "video", "Video Stream"),
               ("sl", "store", "and2", None),
               ("sl", "video", "and2", None),
               ("sl", "and2", "recv", None),
               ("ex", "prep", "recv", "Imposed Video Playing Status")]},
    {"name": "[FX] Iterate", "nodes": {
        "proc": ("fn", "Process Imposed Video Controls", 0, 1),
        "it": ("it", None, 1, 1),
        "store": ("fn", "Store Digital Media", 2, 0),
        "prep": ("fn", "Prepare Broadcasts", 3, 0),
        "bcast": ("fn", "Broadcast Audio Video Stream", 3, 2)},
     "edges": [("sl", "proc", "it", None),
               ("sl", "it", "store", "more media files"),
               ("ex", "store", "prep", "Media Files"),
               ("sl", "prep", "it", None),
               ("sl", "it", "bcast", "all files prepared")]},
    {"name": "[FX] Broken", "nodes": {
        "cmd": ("fn", "Command Airline-Imposed Video Broadcast", 0, 0),
        "cap": ("fn", "Capture Imposed Video Selections", 1, 0),
        "proc": ("fn", "Process Imposed Video Controls", 2, 0),   # gap: nothing joins cap -> proc
        "prep": ("fn", "Prepare Broadcasts", 3, 0),
        "or1": ("or", None, 4, 0),                                  # OR split, never joined
        "video": ("fn", "Play Video Stream on Cabin Screen", 5, 0),
        "watch": ("fn", "Watch Imposed Movie on Cabin Screen", 6, 0),
        "log": ("fn", UNALLOCATED, 7, 0),                           # allocated to no component
        "fwd": ("fn", "Forward Audio Stream to Aircraft Cabin Speakers", 5, 1),
        "audio": ("fn", "Play Audio on Cabin Aircraft Speakers", 6, 1),
        "recv": ("fn", "Receive Imposed Video Playing Status", 2, 2)},  # connected to nothing
     "edges": [("ex", "cmd", "cap", "Imposed Video Play Selection"),
               ("ex", "proc", "prep", "Imposed Video Control Command"),
               ("sl", "prep", "or1", None),
               ("sl", "or1", "video", "video selected"),
               ("sl", "or1", "fwd", None),                            # an OR branch without a guard
               ("ex", "video", "watch", "Played Video"),
               ("ex", "fwd", "audio", "Audio Stream"),
               ("sl", "watch", "log", None)],
     "flaws": ["OR split or1 has no matching join",
               "the sequence link or1 -> fwd has no guard",
               "cap and proc are consecutive with neither exchange nor sequence link",
               f"'{UNALLOCATED}' is allocated to no component",
               "recv is connected to nothing"]},
]


def cleanup() -> None:
    for c in search("FunctionalChain", "[FX]"):
        if c["name"].startswith("[FX] "):
            post(f"/api/element/{c['id']}/delete", {})
            print("deleted chain", c["name"])
    for f in search("LogicalFunction", "[FX]"):
        if f["name"].startswith("[FX] "):
            post(f"/api/element/{f['id']}/delete", {})
            print("deleted function", f["name"])


def unallocated_function() -> str:
    root = [x for x in find("LogicalFunction", "Root Logical Function") if x.get("layer") == LAYER][0]["id"]
    fid = add(root, "Logical Function")
    set_(fid, "name", UNALLOCATED)
    return fid


def guard(chain: str, link: str, text: str) -> dict:
    """A Constraint owned by the chain, its OpaqueExpression's bodies = [text] (Capella creates the expression with
    the constraint), referenced as the sequence link's condition. The constraint's name carries the text as well."""
    k = add(chain, "Constraint")
    set_(k, "name", text)
    oe = [i["id"] for i in tree(k) if i["type"] == "OpaqueExpression"]
    body_ok, err = False, None
    if oe:
        try:
            set_(oe[0], "bodies", [text])
            body_ok = True
        except RuntimeError as e:
            err = str(e)[:200]
    set_(link, "condition", k)
    return {"constraint": k, "expression": oe[0] if oe else None, "text": text, "bodies_set": body_ok,
            **({"bodies_error": err} if err else {})}


def build(spec: dict, cap: str) -> dict:
    cid = add(cap, "Functional Chain")
    set_(cid, "name", spec["name"])
    d = post("/api/diagrams", {"id": cid, "kind": "Functional Chain Description"})
    uid = d["uid"]
    views, out_nodes = {}, {}
    for key, (kind, ref, col, row) in spec["nodes"].items():
        x, y = 30 + col * 230, 40 + row * 150
        if kind == "fn":
            r = picked(uid, ref, tool="involve.function", target=uid, x=x, y=y)
            a = added(r, "FunctionalChainInvolvementFunction")
            fn = refs(obj(a["targetId"]))["involved"][0]
            out_nodes[key] = {"kind": "function", "involvement": a["targetId"], "function": fn["id"],
                              "name": fn.get("name")}
        else:
            r = tool(uid, tool=kind, target=uid, x=x, y=y)
            a = added(r, "ControlNode")
            out_nodes[key] = {"kind": attrs(obj(a["targetId"])).get("kind"), "control_node": a["targetId"]}
        views[key] = a["uid"]
    out_edges = []
    for e in spec["edges"]:
        typ, s, t, extra = e
        if typ == "ex":
            r = picked(uid, extra, tool="involve.exchange", source=views[s], target=views[t])
            a = added(r, "FunctionalChainInvolvementLink")
            ex = refs(obj(a["targetId"]))["involved"][0]
            out_edges.append({"kind": "exchange", "from": s, "to": t, "involvement_link": a["targetId"],
                              "exchange": ex["id"], "name": ex.get("name")})
        else:
            r = tool(uid, tool="sequence.link", source=views[s], target=views[t])
            a = added(r, "SequenceLink")
            item = {"kind": "sequence_link", "from": s, "to": t, "sequence_link": a["targetId"]}
            if extra:
                item["guard"] = guard(cid, a["targetId"], extra)
            out_edges.append(item)
    try:
        bc.post(f"/api/diagram/{uid}/elk")  # readable for people; the positions above are only a start
    except Exception:  # noqa: BLE001
        pass
    return {"name": spec["name"], "id": cid, "diagram": uid, "nodes": out_nodes, "edges": out_edges,
            **({"flaws": spec["flaws"]} if spec.get("flaws") else {})}


def verify(c: dict) -> dict:
    """Read the chain back: what its tree holds, and each sequence link's source / target / condition."""
    items = tree(c["id"])
    count: dict[str, int] = {}
    for i in items:
        count[i["type"]] = count.get(i["type"], 0) + 1
    links = []
    for e in c["edges"]:
        if e["kind"] == "sequence_link":
            r = refs(obj(e["sequence_link"]))
            cond = r.get("condition", [])
            links.append((e["from"], e["to"], [t.get("type") for t in r.get("source", [])],
                          [t.get("type") for t in r.get("target", [])], cond[0]["id"][:8] if cond else None))
    return {"tree": count, "sequence_links": links}


def main() -> None:
    cleanup()
    cap = [c for c in find("CapabilityRealization", CAP_NAME) if c.get("layer") == LAYER][0]["id"]
    unallocated_function()
    out = {"model": M, "capability_realization": cap, "chains": []}
    for spec in CHAINS:
        c = build(spec, cap)
        c["check"] = verify(c)
        out["chains"].append(c)
        print(spec["name"], c["diagram"], c["check"]["tree"])
    OUT.write_text(json.dumps(out, indent=1, ensure_ascii=False))
    print("wrote", OUT)


if __name__ == "__main__":
    main()
