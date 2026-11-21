# SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
#
# SPDX-License-Identifier: Apache-2.0

"""Minimal 2b mutation set for the spike-3 round trip: new Node PC, deployed Behaviour PC inside it, and a physical
link between two nested node PCs (ports auto-created). usage: mutate_min.py <base-url> <diagram-uid>"""
import json, sys, urllib.parse, urllib.request
BASE, PAB = sys.argv[1], sys.argv[2]
AIRD = "/In-Flight Entertainment System/In-Flight Entertainment System.aird"
def call(method, path, **p):
    q = urllib.parse.urlencode(dict(aird=AIRD, uid=PAB, **p))
    with urllib.request.urlopen(urllib.request.Request(f"{BASE}{path}?{q}", method=method)) as r:
        return json.load(r)
els = call("GET", "/elements")
find = lambda name, m: next(e for e in els if e["name"] == name and e["mapping"] == m)
r = call("POST", "/tool", tool="node.pc", name="Puppet Node")
node = next(a for a in r["added"] if a["mapping"] == "PAB_PC")
print("  +", node["name"], node["gmf"])
r = call("POST", "/tool", tool="deploy.behavior.pc", container=node["uid"], sync="true")
print("  + deployed:", [a["name"] for a in r["added"]])
r = call("POST", "/tool", tool="physical.link", source=find("VSU Processor", "PAB_PC")["uid"],
         target=find("CMU Processor", "PAB_PC")["uid"], sync="true")
print("  + link:", [(a["mapping"], a["name"], a["gmf"]) for a in r["added"]])
