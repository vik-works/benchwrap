#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
#
# SPDX-License-Identifier: Apache-2.0

"""Per-model memory cost and leak soak in a single puppet JVM.

usage: tools/capella/scripts/multi.py <base_url> <container_name> <model_dir_in_container>... [--soak N]
For each model: import, open, render EVERY diagram once (worst case: all representations loaded), then GC and
record live heap + container RSS. Finally render N random diagrams across all models and check heap drift.
"""
import json
import random
import subprocess
import sys
import time
import urllib.parse
import urllib.request

args = sys.argv[1:]
soak = 0
if "--soak" in args:
    i = args.index("--soak")
    soak = int(args[i + 1])
    del args[i:i + 2]
base, container, models = args[0], args[1], args[2:]
q = urllib.parse.quote


def call(method, path, raw=False):
    with urllib.request.urlopen(urllib.request.Request(base + path, method=method), timeout=600) as r:
        body = r.read()
        return body if raw else json.loads(body)


def rss_mb():
    out = subprocess.run(["docker", "exec", container, "ps", "-o", "rss=", "-C", "java"],
                         capture_output=True, text=True).stdout.split()
    return int(out[0]) // 1024 if out else -1


def snapshot(label):
    call("POST", "/gc")
    time.sleep(1)
    s = call("POST", "/gc")
    print(f"{label:<28} heapLive={s['heapUsedMb']:5d} MB  heapCommitted={s['heapCommittedMb']:5d} MB  "
          f"nonHeap={s['nonHeapUsedMb']:4d} MB  RSS={rss_mb():5d} MB")
    return s


snapshot("baseline (no model)")
all_diagrams = []
for m in models:
    imp = call("POST", f"/import?path={q(m)}")
    aird = imp["airds"][0]
    t = time.time()
    call("POST", f"/open?aird={q(aird)}")
    open_ms = int((time.time() - t) * 1000)
    ds = [d for d in call("GET", f"/diagrams?aird={q(aird)}") if d["diagram"]]
    t = time.time()
    for d in ds:
        call("GET", f"/svg?aird={q(aird)}&uid={q(d['uid'])}", raw=True)
        all_diagrams.append((aird, d["uid"]))
    render_s = time.time() - t
    snapshot(f"+{m.split('/')[-1]} (open {open_ms}ms, {len(ds)} diagrams rendered in {render_s:.1f}s)")

if soak:
    first = snapshot(f"before soak")["heapUsedMb"]
    lat = []
    for i in range(soak):
        aird, uid = random.choice(all_diagrams)
        t = time.time()
        call("GET", f"/svg?aird={q(aird)}&uid={q(uid)}", raw=True)
        lat.append((time.time() - t) * 1000)
    lat.sort()
    last = snapshot(f"after soak ({soak} renders)")["heapUsedMb"]
    print(f"soak latency p50={lat[len(lat) // 2]:.0f} ms p95={lat[int(len(lat) * .95)]:.0f} ms "
          f"p99={lat[int(len(lat) * .99)]:.0f} ms; heap drift {last - first:+d} MB")
