#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
#
# SPDX-License-Identifier: Apache-2.0

"""Mutation soak: N cycles of create node -> link nested components -> render -> Capella-delete both -> render.
usage: tools/capella/scripts/soak_mutate.py <base_url> <container> <cycles>"""
import json, subprocess, sys, time, urllib.parse, urllib.request
base, container, cycles = sys.argv[1], sys.argv[2], int(sys.argv[3])
render = "--no-render" not in sys.argv
aird = "/In-Flight Entertainment System/In-Flight Entertainment System.aird"
def j(m, p, **kw):
    u = base + p + "?" + urllib.parse.urlencode({"aird": aird, **kw})
    with urllib.request.urlopen(urllib.request.Request(u, method=m), timeout=300) as r:
        b = r.read()
        return b if p == "/svg" else json.loads(b)
def heap(tag):
    j("POST", "/gc"); time.sleep(1); s = j("POST", "/gc")
    rss = subprocess.run(["docker", "exec", container, "ps", "-o", "rss=", "-C", "java"], capture_output=True, text=True).stdout.split()
    print(f"{tag:<34} heapLive={s['heapUsedMb']} MB nonHeap={s['nonHeapUsedMb']} MB RSS={int(rss[0])//1024 if rss else -1} MB")
    return s["heapUsedMb"]
PAB = next(d["uid"] for d in j("GET", "/diagrams") if d["name"].startswith("[PAB] Implementation"))
el = j("GET", "/elements", uid=PAB); f = lambda n: next(e for e in el if e["name"] == n)["uid"]
vsu, cmu = f("VSU Processor"), f("CMU Processor")
j("GET", "/svg", uid=PAB); j("POST", "/flushUndo"); h0 = heap("baseline (PAB rendered)")
lat = []
for i in range(cycles):
    t = time.time()
    node = j("POST", "/tool", uid=PAB, tool="node.pc")["added"][0]["uid"]
    added = j("POST", "/tool", uid=PAB, tool="physical.link", source=vsu, target=cmu)["added"]
    ports = [a["uid"] for a in added if a["kind"] == "DNode"]
    if render:
        j("GET", "/svg", uid=PAB)
    j("POST", "/delete", uid=PAB, element=node, confirm="true")
    for port in ports:  # deleting a link keeps its ports (Capella semantics); deleting the ports takes the link along
        try:
            j("POST", "/delete", uid=PAB, element=port, confirm="true")
        except Exception:
            pass  # second port may already be gone with the link
    if render:
        j("GET", "/svg", uid=PAB)
    lat.append((time.time() - t) * 1000)
    if (i + 1) % max(1, cycles // 4) == 0:
        heap(f"after {i+1} cycles, {len(j('GET', '/elements', uid=PAB))} elements")
print("flush:", j("POST", "/flushUndo")); h1 = heap("after flushUndo")
n = len(j("GET", "/elements", uid=PAB)); lat.sort()
print(f"cycle latency (6 calls): p50={lat[len(lat)//2]:.0f} ms p95={lat[int(len(lat)*.95)]:.0f} ms; elements now {n} (expect 129); heap drift {h1-h0:+d} MB")
