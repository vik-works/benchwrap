#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
#
# SPDX-License-Identifier: Apache-2.0

"""Contract smoke test for the Papyrus puppet (core/docs/puppet-api.md shapes).

usage: tools/papyrus/scripts/smoke_papyrus.py [base_url] [model] [project_dir_in_container]
  defaults: http://localhost:8650  /SysMLDemo/SysMLDemo.di  /models/SysMLDemo

Hits every route and checks the response shapes. With the feature "resources", also the model federation: /resources
(the generated sample has a controlled package, a second root model "Fleet" importing from the first, the SysML
profile and UML primitive types), the `resource` field of /tree and /object, external tree roots, and the 403 of
/set, /create and /deleteElement on elements of read-only files. Mutations are attributed to a throw-away user and taken back with
/undoMine, so the in-memory model ends where it started; nothing is saved. The round trip
set -> change-feed entry -> 409 for a stale version -> undoMine -> value restored is checked explicitly.
Stdlib only. Exit status 1 if any check fails.
"""
import json
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8650"
MODEL = sys.argv[2] if len(sys.argv) > 2 else "/SysMLDemo/SysMLDemo.di"
PROJECT = sys.argv[3] if len(sys.argv) > 3 else "/models/SysMLDemo"
USER = urllib.parse.quote("smoke tester " + str(int(time.time())))
CLIENT = "smoke-" + str(int(time.time()))

failures = []


def call(route, params=None, body=None, method=None, user=USER, raw=False, expect=200):
    q = dict(params or {})
    url = BASE + route + ("?" + urllib.parse.urlencode(q) if q else "")
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(url, data=data, method=method or ("POST" if body is not None else "GET"))
    if user:
        req.add_header("X-Puppet-User", user)
        req.add_header("X-Puppet-Client", CLIENT)
    t = time.time()
    try:
        with urllib.request.urlopen(req, timeout=90) as r:
            status, ctype, payload = r.status, r.headers.get("Content-Type", ""), r.read()
    except urllib.error.HTTPError as e:
        status, ctype, payload = e.code, e.headers.get("Content-Type", ""), e.read()
    ms = int((time.time() - t) * 1000)
    ok = status == expect
    print(f"{'ok ' if ok else 'BAD'} {status} {ms:5d}ms {route} {q if len(str(q)) < 110 else str(q)[:110] + '…'}")
    if not ok:
        failures.append(f"{route}: status {status}, expected {expect}: {payload[:300]!r}")
    if raw:
        return status, ctype, payload
    try:
        return json.loads(payload) if payload else None
    except ValueError:
        failures.append(f"{route}: not JSON: {payload[:200]!r}")
        return None


def check(cond, what):
    if not cond:
        failures.append(what)
        print("    FAIL", what)


def keys(obj, names, what):
    missing = [k for k in names if not isinstance(obj, dict) or k not in obj]
    check(not missing, f"{what}: missing {missing} in {str(obj)[:200]}")


M = {"model": MODEL}

# ---------------------------------------------------------------- lifecycle
h = call("/health")
keys(h, ["ok", "mode"], "/health")
cap = call("/capabilities")
keys(cap, ["tool", "toolName", "toolVersion", "modelHandle", "modelFiles", "features"], "/capabilities")
check(cap and cap["tool"] == "papyrus" and cap["modelHandle"] == "di", "/capabilities tool/modelHandle")
call("/import", {"path": PROJECT}, method="POST")
opened = call("/open", M, method="POST")
keys(opened, ["model", "openMs", "representations"], "/open")
models = call("/models")
check(isinstance(models, list) and any(m.get("model") == MODEL and m.get("open") for m in models), "/models lists the open model")
for m in models or []:
    keys(m, ["model", "aird", "open"], "/models item")
# aliases of the model handle
for alias in ("di", "aird"):
    d = call("/diagrams", {alias: MODEL})
    check(isinstance(d, list) and d, f"/diagrams with {alias}=")
call("/diagrams", {"aird": MODEL[:-3] + ".aird"})  # a sibling .aird maps to the .di
call("/nope", M, expect=404)
call("/object", {**M, "id": "no-such-id"}, expect=400)
call("/tree", {"model": "/No/Such.di"}, expect=400)

# ---------------------------------------------------------------- browse
root = call("/tree", M)
keys(root, ["parent", "offset", "total", "hidden", "items"], "/tree root")
rootItem = root["items"][0]
keys(rootItem, ["kind", "id", "name", "type", "childCount", "icon"], "/tree item")
kids = call("/tree", {**M, "id": rootItem["id"], "limit": 500})
check(kids["parent"] == rootItem["id"] and kids["total"] == len(kids["items"]), "/tree children paging")
paged = call("/tree", {**M, "id": rootItem["id"], "offset": 1, "limit": 2})
check(len(paged["items"]) <= 2 and paged["offset"] == 1, "/tree offset/limit")
blocks = [i for i in kids["items"] if i["type"] == "Block"]
check(len(blocks) >= 2, "/tree: blocks under the root")
reps = [i for i in kids["items"] if i["kind"] == "representation"]
check(reps, "/tree: a diagram under the root")
icons = {i["icon"] for i in kids["items"] if i.get("icon")}

obj = call("/object", {**M, "id": blocks[0]["id"]})
keys(obj, ["id", "version", "name", "type", "icon", "package", "containingFeature", "path", "attributes",
           "references", "representations", "links", "treePath", "childCount"], "/object")
for a in obj["attributes"]:
    keys(a, ["name", "value", "type", "kind", "editable"], "/object attribute")
for r in obj["references"]:
    keys(r, ["name", "derived", "many", "count", "targets"], "/object reference")
check(any(a["name"] == "name" and a["editable"] for a in obj["attributes"]), "/object: name is editable")
call("/object", {**M, "id": reps[0]["id"]})  # a diagram selected in the tree

s = call("/search", {**M, "q": blocks[0]["name"][:2], "type": "Block"})
keys(s, ["query", "type", "total", "scanned", "results"], "/search")
check(any(r["id"] == blocks[0]["id"] for r in s["results"]), "/search finds the block")
for r in s["results"]:
    keys(r, ["id", "name", "type", "path", "layer"], "/search result")
check(call("/search", {**M, "q": blocks[0]["name"], "type": "Classifier"})["total"] >= 1, "/search by UML supertype")

for k in list(icons)[:3]:
    st, ct, png = call("/icon", {"key": k}, raw=True)
    check(ct == "image/png" and png[:4] == b"\x89PNG", f"/icon {k} is a PNG")
call("/icon", {"key": "000000000000"}, expect=400)

diagrams = call("/diagrams", M)
for d in diagrams:
    keys(d, ["uid", "name", "kind", "diagram", "targetId", "icon"], "/diagrams item")
    st, ct, svg = call("/svg", {**M, "uid": d["uid"]}, raw=True)
    check(ct.startswith("image/svg+xml") and b"<svg" in svg[:400], f"/svg {d['name']}")
    mp = call("/svgmap", {**M, "uid": d["uid"]})
    keys(mp, ["width", "height", "origin", "elements"], "/svgmap")
    check(f'width="{mp["width"]}"'.encode() in svg[:600], f"/svgmap width equals the SVG's ({d['name']})")
    for e in mp["elements"]:
        keys(e, ["uid", "name", "targetId", "semanticId", "type", "icon", "depth", "parent", "kind"], "MapElement")
        check(e["kind"] in ("node", "port", "edge", "note"), f"MapElement kind {e['kind']}")
        check(("box" in e) != ("points" in e), "MapElement has box xor points")
bdd = next(d for d in diagrams if "Block Definition" in d["kind"])
ibd = next((d for d in diagrams if "Internal Block" in d["kind"]), None)

# ---------------------------------------------------------------- change feed baseline
feed = call("/changes", {"since": -1})
keys(feed, ["seq", "reset", "entries"], "/changes")
seq0 = feed["seq"]
quick = call("/changes", {"since": seq0, "timeoutMs": 200})
check(quick["seq"] == seq0 and quick["entries"] == [], "/changes long poll times out empty")
check(call("/changes", {"since": seq0 + 1000, "timeoutMs": 0})["reset"] is True, "/changes reset when ahead")


def entries_after(seq):
    return call("/changes", {"since": seq, "timeoutMs": 3000})["entries"]


# ---------------------------------------------------------------- set -> feed -> 409 -> undoMine -> restored
target = blocks[0]
before = call("/object", {**M, "id": target["id"]})
newName = target["name"] + "_smoke"
r = call("/set", M, body={"id": target["id"], "feature": "name", "value": newName, "baseVersion": before["version"]})
keys(r, ["id", "feature", "value", "version", "ms", "interactions"], "/set")
check(r["value"] == newName and r["version"] > before["version"], "/set new value and version")
es = entries_after(seq0)
check(len(es) == 1, f"one feed entry per request (got {len(es)})")
e = es[-1] if es else {}
keys(e, ["seq", "time", "aird", "model", "route", "op", "user", "client", "objects", "treeParents", "diagrams",
         "details", "target", "undoes", "branch", "summary"], "feed entry")
check(e.get("route") == "/set" and e.get("op") == "set", "feed entry route/op")
check(e.get("user") == USER and e.get("client") == CLIENT, "feed entry carries the attribution headers verbatim")
check("name" in e.get("objects", {}).get(target["id"], []), "feed entry objects")
check(e.get("seq") == r["version"], "version = the edit's own seq")
check(any(d.get("op") == "set" and d.get("old") == target["name"] and d.get("new") == newName
          for d in e.get("details", [])), "feed entry details old -> new")
c = call("/set", M, body={"id": target["id"], "feature": "name", "value": "stale", "baseVersion": before["version"]},
         user=urllib.parse.quote("someone else"), expect=409)
check(c and c.get("error") == "conflict" and c["conflict"]["by"] == USER and c["conflict"]["value"] == newName,
      "409 names the last writer and the current value")
seq1 = r["version"]
u = call("/undoMine", M, method="POST")
check(u and u.get("undone") is True and u.get("seq") == seq1, f"/undoMine undid the set: {u}")
es = entries_after(seq1)
check(es and es[-1]["op"] == "undo" and es[-1]["undoes"] == seq1, "undo published with undoes")
after = call("/object", {**M, "id": target["id"]})
check(after["name"] == target["name"], "name restored after undoMine")
nothing = call("/undoMine", M, method="POST", user=urllib.parse.quote("nobody " + CLIENT))
check(nothing.get("undone") is False, "/undoMine with nothing of mine")

# ---------------------------------------------------------------- creatable / create / stereotype attribute / delete
cr = call("/creatable", {**M, "id": rootItem["id"]})
keys(cr, ["id", "types"], "/creatable")
labels = {t["label"]: t for t in cr["types"]}
for want in ("Block", "Requirement", "ConstraintBlock", "Package"):
    check(want in labels, f"/creatable offers {want}")
for t in cr["types"][:5]:
    keys(t, ["type", "label", "group", "icon"], "/creatable item")
inBlock = {t["label"] for t in call("/creatable", {**M, "id": target["id"]})["types"]}
for want in ("Property", "Port", "FullPort", "ProxyPort", "Operation"):
    check(want in inBlock, f"/creatable under a Block offers {want}")

seq = call("/changes", {"since": -1})["seq"]
made = call("/create", {**M, "parent": rootItem["id"], "type": labels["Requirement"]["type"], "name": "Smoke req"},
            method="POST")
keys(made, ["created"], "/create")
rid = made["created"][0]
ro = call("/object", {**M, "id": rid})
check(ro["type"] == "Requirement" and ro["name"] == "Smoke req", "/create made a named Requirement")
check(any(a["name"] == "Requirement::text" for a in ro["attributes"]), "stereotype attributes listed")
st = call("/set", M, body={"id": rid, "feature": "Requirement::text", "value": "shall pass", "baseVersion": ro["version"]})
check(st["value"] == "shall pass", "/set a stereotype attribute")
es = entries_after(seq)
check([x["op"] for x in es] == ["create", "set"], f"feed ops create, set: {[x['op'] for x in es]}")
check(es and rootItem["id"] in es[0]["treeParents"], "create: parent's tree level reloads")
check(len(es) > 1 and "Requirement::text" in es[1]["objects"].get(rid, []), "stereotype attribute in feed objects")
de = call("/deleteElement", {**M, "id": rid}, method="POST")
check(de.get("executed") is True, "/deleteElement")
call("/object", {**M, "id": rid}, expect=400)
for _ in range(3):  # delete, set, create
    check(call("/undoMine", M, method="POST").get("undone") is True, "/undoMine (delete, set, create)")
call("/object", {**M, "id": rid}, expect=400)  # the create is undone too

# ---------------------------------------------------------------- move (absolute) + delete view
mp = call("/svgmap", {**M, "uid": bdd["uid"]})
node = next(e for e in mp["elements"] if e["kind"] == "node")
ox, oy = mp["origin"]
ax, ay = node["box"][0] + ox, node["box"][1] + oy
seq = call("/changes", {"since": -1})["seq"]
mv = call("/move", {**M, "uid": bdd["uid"]}, body={"nodes": {node["uid"]: {"x": ax + 40, "y": ay + 25}}})
keys(mv, ["nodes", "unknown", "ms", "dirty", "pinned", "interactions"], "/move")
mp2 = call("/svgmap", {**M, "uid": bdd["uid"]})
n2 = next(e for e in mp2["elements"] if e["uid"] == node["uid"])
check((n2["box"][0] + mp2["origin"][0], n2["box"][1] + mp2["origin"][1]) == (ax + 40, ay + 25),
      f"/move lands at the absolute coordinate ({n2['box']} + {mp2['origin']})")
es = entries_after(seq)
check(es and es[-1]["op"] == "move" and bdd["uid"] in es[-1]["diagrams"], "move published with its diagram")
check(call("/undoMine", M, method="POST").get("undone") is True, "/undoMine move")
mp3 = call("/svgmap", {**M, "uid": bdd["uid"]})
n3 = next(e for e in mp3["elements"] if e["uid"] == node["uid"])
check((n3["box"][0] + mp3["origin"][0], n3["box"][1] + mp3["origin"][1]) == (ax, ay), "move undone")

dv = call("/delete", {**M, "uid": bdd["uid"], "element": node["uid"], "fromModel": "false"}, method="POST")
keys(dv, ["op", "executed", "added", "removed", "semanticDelta", "interactions"], "/delete (view)")
check(node["uid"] in dv["removed"] and dv["semanticDelta"] == 0, "/delete fromModel=false removes only the view")
check(call("/undoMine", M, method="POST").get("undone") is True, "/undoMine delete view")
dm = call("/delete", {**M, "uid": bdd["uid"], "element": node["uid"]}, method="POST")
check(dm["semanticDelta"] < 0 and node["uid"] in dm["removed"], "/delete fromModel=true removes element and view")
check(call("/undoMine", M, method="POST").get("undone") is True, "/undoMine delete from model")
call("/object", {**M, "id": node["targetId"]})

# ---------------------------------------------------------------- diagram kinds, create diagram, drop
k = call("/diagramKinds", {**M, "id": rootItem["id"]})
keys(k, ["id", "kinds"], "/diagramKinds")
names = [x["name"] for x in k["kinds"]]
check(any("Requirement" in n for n in names), "/diagramKinds offers a requirement diagram")
seq = call("/changes", {"since": -1})["seq"]
nd = call("/createDiagram", {**M, "id": rootItem["id"], "kind": next(n for n in names if "Block Definition" in n),
                             "name": "Smoke BDD"}, method="POST")
keys(nd, ["uid", "name", "kind", "ms", "elements"], "/createDiagram")
dt = call("/dropTargets", {**M, "uid": nd["uid"], "id": target["id"]})
check(dt["targets"] == [""], f"/dropTargets: a block onto an empty BDD's background only: {dt['targets']}")
check(call("/dropTargets", {**M, "uid": nd["uid"], "element": "x"})["targets"] == [],
      "/dropTargets element= (moving a view into a container): none")
check(call("/changes", {"since": -1})["seq"] == seq + 1, "/dropTargets changes nothing (only createDiagram's entry)")
dr = call("/drop", {**M, "uid": nd["uid"], "id": target["id"], "target": "", "x": 120, "y": 90}, method="POST")
keys(dr, ["op", "executed", "added", "removed"], "/drop")
mpd = call("/svgmap", {**M, "uid": nd["uid"]})
dn = next((e for e in mpd["elements"] if e["targetId"] == target["id"]), None)
check(dn and (dn["box"][0] + mpd["origin"][0], dn["box"][1] + mpd["origin"][1]) == (120, 90),
      "/drop places at the absolute coordinate")
es = entries_after(seq)
check([x["op"] for x in es] == ["createDiagram", "drop"], f"feed ops createDiagram, drop: {[x['op'] for x in es]}")
check(es and nd["uid"] in es[0]["diagrams"], "createDiagram entry names the new diagram")
for _ in range(2):
    check(call("/undoMine", M, method="POST").get("undone") is True, "/undoMine drop, createDiagram")
check(all(d["uid"] != nd["uid"] for d in call("/diagrams", M)), "diagram creation undone")
# without a name (what the app sends): Papyrus would ask in a dialog, which the guard cancels; the puppet names it
un = call("/createDiagram", {**M, "id": rootItem["id"], "kind": next(n for n in names if "Block Definition" in n)},
          method="POST")
check(un.get("uid") and "Block Definition Diagram" in un.get("name", ""), f"/createDiagram without a name: {un.get('name')}")
check(call("/undoMine", M, method="POST").get("undone") is True, "/undoMine the unnamed diagram")

# ---------------------------------------------------------------- palette + tool (node, edge), then undo
pal = call("/palette", {**M, "uid": bdd["uid"]})
keys(pal, ["diagram", "sections"], "/palette")
tools = {t["label"]: t for sec in pal["sections"] for t in sec["tools"]}
for sec in pal["sections"]:
    keys(sec, ["id", "label", "icon", "tools"], "/palette section")
    for t in sec["tools"]:
        keys(t, ["name", "label", "kind", "group", "enabled", "icon", "doc"], "/palette tool")
check("Block" in tools and tools["Block"]["kind"] == "node", "/palette has the Block tool")
comp = next((t for t in tools.values() if t["kind"] == "edge" and "Composite" in t["label"]), None)
check(comp is not None, "/palette has a composite association tool")
seq = call("/changes", {"since": -1})["seq"]
tb = call("/tool", {**M, "uid": bdd["uid"], "tool": tools["Block"]["name"], "x": 600, "y": 60, "name": "Smoke block"},
          method="POST")
keys(tb, ["op", "executed", "added", "removed", "semanticDelta"], "/tool (node)")
newView = next((a for a in tb["added"] if a["kind"] == "node"), None)
check(newView and newView["name"] == "Smoke block" and tb["semanticDelta"] > 0, "/tool created a named Block")
if newView and comp:
    te = call("/tool", {**M, "uid": bdd["uid"], "tool": comp["name"], "source": node["uid"], "target": newView["uid"]},
              method="POST")
    check(any(a["kind"] == "edge" for a in te["added"]), "/tool created an edge")
es = entries_after(seq)
check([x["op"] for x in es] == ["tool", "tool"], f"feed ops tool, tool: {[x['op'] for x in es]}")
for _ in range(2):
    check(call("/undoMine", M, method="POST").get("undone") is True, "/undoMine tool")
check(all(e["uid"] != (newView or {}).get("uid") for e in call("/svgmap", {**M, "uid": bdd["uid"]})["elements"]),
      "tool undone")

# ---------------------------------------------------------------- anonymous undo (pops our own set: it is on top)
r = call("/set", M, body={"id": target["id"], "feature": "name", "value": newName, "force": True})
un = call("/undo", M, method="POST")
keys(un, ["undone", "label", "housekeeping", "interactions"], "/undo")
check(call("/object", {**M, "id": target["id"]})["name"] == target["name"], "/undo restored the name")
call("/stats")

# ---------------------------------------------------------------- model federation (feature "resources")
if "resources" in (cap or {}).get("features", []):
    res = call("/resources", M)
    keys(res, ["model", "resources"], "/resources")
    for r in res["resources"]:
        keys(r, ["uri", "path", "kind", "readOnly", "dirty", "roots"], "/resources item")
        check(r["kind"] in ("model", "fragment", "import", "profile", "library", "diagrams"), f"/resources kind {r['kind']}")
    by_kind = {}
    for r in res["resources"]:
        by_kind.setdefault(r["kind"], []).append(r)
    main = (by_kind.get("model") or [None])[0]
    check(main and main["path"] == MODEL[:-3] + ".uml" and not main["readOnly"], "/resources: the model's .uml, writable")
    check(rootItem.get("resource") == (main or {}).get("uri"), "/tree item carries its resource")
    sysml = next((r for r in by_kind.get("profile", []) if "SysML" in r["uri"]), None)
    check(sysml and sysml["readOnly"] and sysml["path"] is None, "/resources: the SysML profile, read-only")
    prims = next((r for r in by_kind.get("library", []) if "PrimitiveTypes" in r["uri"]), None)
    check(prims and prims["readOnly"], "/resources: UML primitive types library, read-only")
    check(any(r.get("parent") == main["uri"] for r in by_kind.get("diagrams", [])), "/resources: the model's .notation")
    frags = by_kind.get("fragment", [])
    if not frags:
        print("    note: no controlled package in this model (POST /sample builds one)")
    for f in frags:
        check(f.get("parent") and not f["readOnly"] and f["roots"], f"/resources fragment {f['path']}: parent, roots")
        fr = f["roots"][0]
        fo = call("/object", {**M, "id": fr["id"]})
        check(fo["resource"] == f["uri"] and fo["readOnly"] is False, "fragment root: /object resource, writable")
        up = fo["path"][-2]["id"] if len(fo["path"]) > 1 else None
        lvl = call("/tree", {**M, "id": up}) if up else {"items": []}
        check(any(i["id"] == fr["id"] and i["resource"] == f["uri"] for i in lvl["items"]),
              "fragment root in the tree, with its own resource")
    # a profile's root as an extra tree root; its elements are read-only (403, nothing executed)
    ext = call("/tree", {**M, "external": sysml["uri"]}) if sysml else {"items": []}
    proot = next((i for i in ext["items"] if i.get("resource") == (sysml or {}).get("uri")), None)
    check(proot is not None and ext["items"][0]["id"] == rootItem["id"], "/tree external=: the profile root after the model root")
    if proot:
        po = call("/object", {**M, "id": proot["id"]})
        check(po["readOnly"] is True and not any(a["editable"] for a in po["attributes"]), "/object: profile read-only")
        e = call("/set", M, body={"id": proot["id"], "feature": "name", "value": "Hacked"}, expect=403)
        check(e and str(e.get("error", "")).startswith("read-only") and e["readOnly"]["resource"] == sysml["uri"],
              f"/set in a profile: 403 read-only: {str(e)[:160]}")
        call("/deleteElement", {**M, "id": proot["id"]}, method="POST", expect=403)
        call("/create", {**M, "parent": proot["id"], "type": "org.eclipse.papyrus.uml.Package", "name": "x"},
             method="POST", expect=403)
        check(call("/object", {**M, "id": proot["id"]})["name"] == proot["name"], "profile unchanged")
    # root models: fragments' .di files are marked; a second root model imports from this one
    ms = call("/models")
    for f in frags:
        di = f["path"][:-4] + ".di"
        check(any(m["model"] == di and m.get("fragment") for m in ms if m["model"] == di) or all(m["model"] != di for m in ms),
              f"/models marks {di} as a fragment")
    others = [m for m in ms if m["model"] != MODEL and not m.get("fragment")
              and m["model"].split("/")[1] == MODEL.split("/")[1]]
    if not others:
        print("    note: no second root model in this project (POST /sample builds Fleet)")
    for o in others[:1]:
        OM = {"model": o["model"]}
        call("/open", OM, method="POST")
        ores = call("/resources", OM)
        imp = next((r for r in ores["resources"] if r["kind"] == "import" and r["path"] == MODEL[:-3] + ".uml"), None)
        check(imp and imp["readOnly"], f"{o['model']}: imports {MODEL[:-3]}.uml, read-only")
        if imp:
            ir = imp["roots"][0]
            call("/set", OM, body={"id": ir["id"], "feature": "name", "value": "Hacked"}, expect=403)
            # the same element is writable in its own model
            check(call("/object", {**M, "id": ir["id"]})["readOnly"] is False, "imported element writable in its own model")

print()
if failures:
    print(f"{len(failures)} FAILED:")
    for f in failures:
        print(" -", f)
    sys.exit(1)
print("all checks passed")
