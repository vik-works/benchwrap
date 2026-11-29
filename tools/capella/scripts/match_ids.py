# SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
#
# SPDX-License-Identifier: Apache-2.0

# usage: uv run --with capellambse python tools/capella/scripts/match_ids.py (capellambse is not a backend dependency)
import json, sys, warnings
warnings.filterwarnings("ignore")
from collections import Counter
import capellambse
m = capellambse.MelodyModel("models/In-Flight Entertainment System/In-Flight Entertainment System.aird")
els = json.load(open("out/pab_elements.json"))
o = json.load(open("out/elk/output.json"))
ids = {}
def walk(n):
    if n.get("type") in ("node", "port", "edge"): ids[n["id"]] = n["type"]
    for ch in n.get("children", []) + n.get("edges", []): walk(ch)
walk(o)
def sem(e):
    t = e.get("targetId")
    if e.get("targetType") == "Part":
        return m.by_uuid(t).type.uuid
    return t
print("sirius", len(els), Counter((e["kind"], e["mapping"], e["visible"]) for e in els))
print("elk", len(ids), Counter(ids.values()))
vis = [e for e in els if e["visible"]]
c = Counter(sem(e) for e in vis)
print("visible sirius matched:", sum(1 for e in vis if sem(e) in ids), "/", len(vis))
print("unmatched sirius:", Counter((e["mapping"]) for e in vis if sem(e) not in ids))
print("unmatched elk:", [(i, t, getattr(m.by_uuid(i), "name", "?") if True else "") for i, t in ids.items() if i not in c][:12])
print("dup semantic in sirius:", [(k, n) for k, n in c.items() if n > 1][:5])
