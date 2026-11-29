#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
#
# SPDX-License-Identifier: Apache-2.0

"""Smoke + timing test against a running puppet.

usage: tools/capella/scripts/smoke.py [base_url] [model_dir_in_container] [svg_out_dir]
Imports the model, opens its .aird, renders one diagram per kind (cold, then warm), prints timings and stats.
"""
import json
import re
import sys
import time
import urllib.parse
import urllib.request
from collections import OrderedDict
from pathlib import Path

base = sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8642"
model = sys.argv[2] if len(sys.argv) > 2 else "/models/In-Flight Entertainment System"
out = Path(sys.argv[3]) if len(sys.argv) > 3 else None
q = urllib.parse.quote


def call(method, path, raw=False):
    t = time.time()
    with urllib.request.urlopen(urllib.request.Request(base + path, method=method), timeout=600) as r:
        body = r.read()
        ms = int((time.time() - t) * 1000)
        return (body if raw else json.loads(body)), ms, r.headers


imp, ms, _ = call("POST", f"/import?path={q(model)}")
print(f"import {ms} ms -> {imp}")
aird = imp["airds"][0]
A = q(aird)
opened, ms, _ = call("POST", f"/open?aird={A}")
print(f"open   {ms} ms -> {opened}")
diagrams, ms, _ = call("GET", f"/diagrams?aird={A}")
print(f"list   {ms} ms -> {len(diagrams)} representations")

one_per_kind = OrderedDict()
for d in diagrams:
    one_per_kind.setdefault(d["kind"], d)

if out:
    out.mkdir(parents=True, exist_ok=True)
total = {"cold": [], "warm": []}
for kind, d in one_per_kind.items():
    row = [kind[:38].ljust(38)]
    for run in ("cold", "warm"):
        try:
            svg, ms, h = call("GET", f"/svg?aird={A}&uid={q(d['uid'])}", raw=True)
            total[run].append(ms)
            row.append(f"{run} {ms:5d} ms")
        except Exception as e:  # noqa: BLE001
            row.append(f"{run} ERROR {e}")
            svg = b""
    row.append(f"{len(svg) // 1024:4d} KB  {d['name'][:50]}")
    print("  ".join(row))
    if out and svg:
        (out / (re.sub(r"[^A-Za-z0-9]+", "_", d["name"])[:70] + ".svg")).write_bytes(svg)

for run, xs in total.items():
    if xs:
        xs.sort()
        print(f"{run}: n={len(xs)} p50={xs[len(xs) // 2]} ms p95={xs[int(len(xs) * 0.95) - 1]} ms max={xs[-1]} ms")
stats, _, _ = call("POST", "/gc")
print("stats after gc:", stats)
