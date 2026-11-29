#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
#
# SPDX-License-Identifier: Apache-2.0

"""Spike 2b: drive real Capella palette tools headlessly on the IFE PAB and report what happened at each step.

usage: tools/capella/scripts/mutate.py <base_url> <aird_workspace_path> <out_dir>
Expects the IFE model (a scratch copy!) imported and opened.
"""
import json
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

base, aird, out = sys.argv[1], sys.argv[2], Path(sys.argv[3])
out.mkdir(parents=True, exist_ok=True)
q = urllib.parse.quote
A = q(aird)


def call(method, path, **params):
    url = base + path + "?" + urllib.parse.urlencode({"aird": aird, **params})
    t = time.time()
    try:
        with urllib.request.urlopen(urllib.request.Request(url, method=method), timeout=300) as r:
            body = r.read()
            code = r.status
    except urllib.error.HTTPError as e:
        body, code = e.read(), e.code
    ms = int((time.time() - t) * 1000)
    return code, body, ms


def j(method, path, **params):
    code, body, ms = call(method, path, **params)
    return code, json.loads(body), ms


diagrams = j("GET", "/diagrams")[1]
PAB = next(d["uid"] for d in diagrams if d["name"].startswith("[PAB] Implementation"))


def elements():
    return j("GET", "/elements", uid=PAB)[1]


def find(name, mapping=None):
    for e in elements():
        if e["name"] == name and (mapping is None or e["mapping"] == mapping):
            return e
    raise SystemExit(f"element not found: {name}")


step_no = [0]
ops = []  # undo labels of executed steps, in order


def render(tag):
    code, body, ms = call("GET", "/svg", uid=PAB)
    f = out / (f"{step_no[0]:02d}_" + "".join(c if c.isalnum() else "_" for c in tag)[:60] + ".svg")
    f.write_bytes(body if code == 200 else b"")
    return f"svg {code} {ms}ms {len(body) // 1024}KB"


def step(tag, method, path, **params):
    step_no[0] += 1
    code, res, ms = j(method, path, uid=PAB, **params)
    print(f"\n=== {step_no[0]:02d} {tag}  [{path} {params.get('tool', '')}]  http={code} {ms}ms")
    if code != 200:
        print("   ERROR:", res.get("error", "")[:1500])
        for i in res.get("interactions", []):
            print("   interaction:", json.dumps(i)[:400])
        return res
    if res.get("executed") and not ops:
        ops.append(res.get("commandLabel"))
    print(f"   executed={res.get('executed')} undoLabel={res.get('undoLabel')} toolMs={res.get('ms')} semanticDelta={res.get('semanticDelta')} "
          f"dirty={res.get('dirty')}")
    for a in res.get("added", []):
        print(f"   + {a['kind']:<15} {str(a['mapping']):<22} {str(a['name'])[:40]:<40} gmf={a['gmf']}")
    for r in res.get("removed", []):
        print(f"   - {r}")
    for i in res.get("interactions", []):
        print("   interaction:", json.dumps(i)[:400])
    print("  ", render(tag))
    return res


print("PAB", PAB, "elements:", len(elements()))
print("  ", render("initial"))

# 1. new top-level Node PC
r1 = step("create Node PC at root", "POST", "/tool", tool="node.pc")
node = next((a for a in r1.get("added", []) if a["mapping"] == "PAB_PC"), None)

# 1b. does the new element have a GMF view without an editor? if not, sync explicitly
if node and node["gmf"] is None:
    step_no[0] += 1
    code, res, ms = j("POST", "/sync", uid=PAB)
    print(f"\n=== {step_no[0]:02d} explicit GMF canonical sync  http={code} {ms}ms -> {res}")
    node = next(e for e in elements() if e["uid"] == node["uid"])
    print("   node after sync gmf =", node["gmf"])
    print("  ", render("after_sync"))

# 2. rename it through the diagram's direct-edit tool
if node:
    tools = j("GET", "/tools", uid=PAB)[1]
    direct = next(t["name"] for t in tools if t["type"] == "DirectEditLabel")
    step("direct-edit rename", "POST", "/tool", tool=direct, element=node["uid"], name="Puppet Node")

# 3. deploy a new Behaviour PC into the new node
if node:
    step("deploy Behaviour PC into new node", "POST", "/tool", tool="deploy.behavior.pc", container=node["uid"],
         sync="true")

# 4. the nasty one: physical link between two nested node PCs in different parents, ports auto-created
vsu = find("VSU Processor", "PAB_PC")
cmu = find("CMU Processor", "PAB_PC")
step("physical link VSU Processor -> CMU Processor (nested, no ports)", "POST", "/tool", tool="physical.link",
     source=vsu["uid"], target=cmu["uid"], sync="true")

# 5. insert/remove-style tool: first without answers (dialog is cancelled but reports its choices), then answer it
asu = find("ASU Processor", "PAB_PC")
r5 = step("insert/remove 'deployed.node.pcs' with no answer", "POST", "/tool", tool="deployed.node.pcs",
          container=asu["uid"])
dlg = next((i for i in r5.get("interactions", []) if i.get("dialog") == "TransferTreeListDialog"), None)
if dlg:
    print(f"   dialog offers {len(dlg['available'])} available, {len(dlg['shown'])} shown:",
          [a["name"] for a in dlg["available"]][:8])
    if dlg["available"]:
        pick = dlg["available"][0]
        step(f"insert/remove answered: show '{pick['name']}'", "POST", "/tool", tool="deployed.node.pcs",
             container=asu["uid"], show=pick["id"])
    elif dlg["shown"]:
        pick = next((x for x in dlg["shown"] if x["name"] == "Cabin Video Player"), dlg["shown"][0])
        r = step(f"insert/remove answered: hide '{pick['name']}'", "POST", "/tool", tool="deployed.node.pcs",
                 container=asu["uid"], hide=pick["id"])
        print("   still on diagram:", any(e["name"] == pick["name"] for e in elements()))
        step(f"insert/remove answered: show '{pick['name']}' again", "POST", "/tool", tool="deployed.node.pcs",
             container=asu["uid"], show=pick["id"])
        print("   back on diagram:", [e["gmf"] for e in elements() if e["name"] == pick["name"]])

# 6. delete the new node from the model through Capella's own delete command, three ways
pushed = [0]
if node:
    step("Sirius delete (Capella disables it: expect no-op)", "POST", "/delete", element=node["uid"], via="sirius")
    step("Capella delete, confirmation answered NO via protocol", "POST", "/delete", element=node["uid"],
         confirm="false")
    step("Capella delete, raw Capella dialog (watchdog must close it)", "POST", "/delete", element=node["uid"],
         dialogs="raw")
    step("Capella delete, confirmation answered YES via protocol", "POST", "/delete", element=node["uid"],
         confirm="true")

# 7. undo our commands (stop before anything that predates this script)
first_label = ops[0] if ops else None
for i in range(15):
    code, res, ms = j("POST", "/undo")
    print(f"undo {i + 1}: {res.get('label')} (+{len(res.get('housekeeping', []))} housekeeping) "
          f"undone={res.get('undone')} {ms}ms interactions={res.get('interactions')}")
    if not res.get("undone") or res.get("label") == first_label:
        break
step_no[0] += 1
print("  ", render("after_undo"), "elements:", len(elements()))
