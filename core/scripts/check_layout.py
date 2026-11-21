# SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
#
# SPDX-License-Identifier: Apache-2.0

"""Compare a requested /layout body with what the Sirius figures actually show (/notation after apply).
usage: check_layout.py <layout.json> <notation-after.json> [apply-response.json]"""
import json, sys
lay = json.load(open(sys.argv[1])); after = json.load(open(sys.argv[2]))
nodes = {n["uid"]: n for n in after["nodes"]}; edges = {e["uid"]: e for e in after["edges"]}
def ends_ok(e, pts):
    out = []
    for uid, p in ((e["source"], pts[0]), (e["target"], pts[-1])):
        r = lay["nodes"].get(uid)
        if r is None: out.append(None); continue
        w = nodes[uid]["abs"][2]; h = nodes[uid]["abs"][3]
        inside = r["x"] - 0.6 <= p[0] <= r["x"] + w + 0.6 and r["y"] - 0.6 <= p[1] <= r["y"] + h + 0.6
        out.append(inside)
    return out
print("edge endpoints on their port box (requested):", sum(all(ends_ok(edges[k], v["points"])) for k, v in lay["edges"].items()), "/", len(lay["edges"]))
worst = []
for uid, r in lay["nodes"].items():
    a = nodes[uid]["abs"]
    d = max(abs(a[0] - r["x"]), abs(a[1] - r["y"]), abs(a[2] - r["w"]) if "w" in r else 0, abs(a[3] - r["h"]) if "h" in r else 0)
    worst.append((round(d, 2), nodes[uid]["name"], nodes[uid]["border"], r, a))
worst.sort(key=lambda x: -x[0])
print("nodes: max |figure - requested| =", worst[0][0], "; >1px:", sum(1 for w in worst if w[0] > 1), "/", len(worst))
for w in worst[:6]: print("  ", w)
applied = {}
if len(sys.argv) > 3:
    applied = {e["uid"]: e["points"] for e in json.load(open(sys.argv[3]))["applied"]["edges"]}
    print("(edges compared against the settled points the puppet wrote)")
ed = []
for uid, v in lay["edges"].items():
    got = edges[uid]["points"]; want = applied.get(uid, v["points"])
    if len(got) != len(want):
        ed.append((99, uid, len(want), len(got), want, got)); continue
    ed.append((max(max(abs(a - b) for a, b in zip(p, q)) for p, q in zip(got, want)), uid, len(want), len(got)))
ed.sort(key=lambda x: -x[0])
print("edges: max point deviation =", ed[0][0], "; >1px:", sum(1 for e in ed if e[0] > 1), "/", len(ed))
for e in ed[:4]: print("  ", e)
