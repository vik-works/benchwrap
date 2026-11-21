#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
#
# SPDX-License-Identifier: Apache-2.0

"""Compare language models on the assistant's planning: fixed requests, plans checked automatically, nothing applied.

  scripts/agent_eval.py http://localhost:8711 gemma-4-12b qwen3.8-27b-nvfp4 ...

Runs against a backend on the IFE sample model (use a test stack). Each task's check reads the plan's steps and resolves
names to ids through the backend's search, so the expectations do not depend on how a model phrases things. Prints one
line per task and a summary per model: tasks passed, median seconds, turns and tokens.
"""

import json
import statistics
import sys
import time

import httpx


def sid(b: httpx.Client, name: str, type: str) -> str | None:
    r = b.get("/api/search", params={"q": name, "type": type, "limit": 5}).json()
    exact = [x for x in r["results"] if x["name"] == name]
    return exact[0]["id"] if exact else None


def creates(steps):
    return [s for s in steps if s.get("op") == "create"]


TASKS = [
    {
        "id": "create-simple",
        "ask": "Add a system function 'Stream Radio' under the system function 'Entertain with IFE System'.",
        "check": lambda b, steps: (len(steps) == 1 and steps[0]["op"] == "create" and steps[0].get("name") == "Stream Radio"
                                   and steps[0].get("parent") == sid(b, "Entertain with IFE System", "SystemFunction")
                                   and steps[0].get("type") == "System Function"),
    },
    {
        "id": "layer-disambiguation",
        "ask": "Add a logical function 'Decode Radio Stream' under the logical function 'Entertain with IFE System'.",
        "check": lambda b, steps: (len(creates(steps)) == 1
                                   and creates(steps)[0].get("parent") == sid(b, "Entertain with IFE System", "LogicalFunction")
                                   and creates(steps)[0].get("type") == "Logical Function"),
    },
    {
        "id": "rename",
        "ask": "Rename the system function 'Select Passenger Service' to 'Select Passenger Services'.",
        "check": lambda b, steps: (len(steps) == 1 and steps[0]["op"] in ("rename", "set")
                                   and steps[0].get("id") == sid(b, "Select Passenger Service", "SystemFunction")
                                   and (steps[0].get("name") or steps[0].get("value")) == "Select Passenger Services"),
    },
    {
        "id": "multi-step-refs",
        "ask": "Under the system function 'Entertain with IFE System', create a system function 'Manage Playlists' with "
               "two sub-functions 'Create Playlist' and 'Delete Playlist'.",
        "check": lambda b, steps: (
            len(creates(steps)) == 3
            and any(s.get("name") == "Manage Playlists" and s.get("parent") == sid(b, "Entertain with IFE System", "SystemFunction")
                    for s in steps)
            and all(any(s.get("name") == n and str(s.get("parent", "")).startswith("$") for s in steps)
                    for n in ("Create Playlist", "Delete Playlist"))),
    },
    {
        "id": "delete",
        "ask": "Delete the system function 'Listen to Audio Announcement'.",
        "check": lambda b, steps: (len(steps) == 1 and steps[0]["op"] == "delete"
                                   and steps[0].get("id") == sid(b, "Listen to Audio Announcement", "SystemFunction")),
    },
    {
        "id": "ask-back",
        "ask": "Add a function called 'Do Stuff'.",  # which parent, which layer? a question is the right answer
        "expect": "answer",
    },
]


def run(base: str, model: str) -> list[dict]:
    b = httpx.Client(base_url=base, timeout=600, headers={"X-Client-Id": "agent-eval", "X-User": "eval"})
    out = []
    for t in TASKS:
        t0 = time.time()
        try:
            r = b.post("/api/agent/plan", json={"message": t["ask"], "model": model}).json()
        except httpx.HTTPError as e:
            r = {"kind": "error", "error": str(e), "trace": []}
        dt = time.time() - t0
        if t.get("expect") == "answer":
            ok = r["kind"] == "answer"
        else:
            ok = r["kind"] == "plan" and bool(t["check"](b, r["plan"]["steps"]))
        u = r.get("usage") or {}
        rec = {"model": model, "task": t["id"], "ok": ok, "kind": r["kind"], "seconds": round(dt, 1),
               "turns": len(r.get("trace", [])), "tokens": u.get("prompt_tokens", 0) + u.get("completion_tokens", 0),
               "rejected_plans": sum(1 for x in r.get("trace", []) if x.get("plan_problems")),
               "detail": (json.dumps(r["plan"]["steps"], ensure_ascii=False) if r["kind"] == "plan"
                          else (r.get("text") or r.get("error") or ""))[:240]}
        print(f"{model:24} {t['id']:22} {'PASS' if ok else 'FAIL'}  {rec['seconds']:5.1f}s  {rec['turns']} turns  "
              f"{rec['tokens']:5} tok  {rec['rejected_plans']} rejected  {'' if ok else rec['detail']}", flush=True)
        out.append(rec)
    return out


def main() -> int:
    if len(sys.argv) < 3:
        print(__doc__, file=sys.stderr)
        return 2
    base, models = sys.argv[1], sys.argv[2:]
    allrecs = []
    for m in models:
        allrecs += run(base, m)
    print()
    for m in models:
        rs = [r for r in allrecs if r["model"] == m]
        print(f"{m:24} {sum(r['ok'] for r in rs)}/{len(rs)} passed · median {statistics.median(r['seconds'] for r in rs):.1f}s · "
              f"median {statistics.median(r['turns'] for r in rs)} turns · median {statistics.median(r['tokens'] for r in rs):.0f} tokens")
    return 0


if __name__ == "__main__":
    sys.exit(main())
