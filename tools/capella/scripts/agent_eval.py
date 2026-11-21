#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
#
# SPDX-License-Identifier: Apache-2.0

"""Compare language models on the assistant's workflow: understand and confirm, then plan. Nothing is applied.

  tools/capella/scripts/agent_eval.py http://localhost:8711 gemma-4-12b qwen3.8-27b-nvfp4:think ...

A model name with ":think" runs with thinking on. Runs against a backend on the IFE sample model (use a test stack).

Each task plays the conversation as a user would: the request; the model's understanding (confirm_needs); a reply
("Confirmed." or the answer to the question the task expects); the plan. A task passes when the model asked exactly
where it should (an ambiguous or impossible request) and, if a plan follows, the plan's checks hold. Checks resolve
names to ids through the backend's search, so they do not depend on how a model phrases things.
"""

import json
import statistics
import sys
import time

import httpx


def sid(b: httpx.Client, name: str, type: str) -> str | None:
    r = b.get("/api/search", params={"q": name, "type": type, "limit": 10}).json()
    exact = [x for x in r["results"] if x["name"] == name]
    return exact[0]["id"] if exact else None


def children(b: httpx.Client, id: str) -> list[dict]:
    return [c for c in b.get("/api/tree", params={"id": id}).json().get("items", []) if c.get("kind") == "object"]


def creates(steps):
    return [s for s in steps if s.get("op") == "create"]


MAINT = "Perform Maintenance, Configuration and Test Operations"

TASKS = [
    {"id": "create-simple",
     "ask": "Add a system function 'Stream Radio' under the system function 'Entertain with IFE System'.",
     "check": lambda b, st, ctx: (len(st) == 1 and st[0]["op"] == "create" and st[0].get("name") == "Stream Radio"
                                  and st[0].get("parent") == sid(b, "Entertain with IFE System", "SystemFunction"))},
    {"id": "ambiguous-layer", "question": True, "reply": "The logical function.",
     "ask": "Add a function 'Decode Radio Stream' under 'Entertain with IFE System'.",
     "check": lambda b, st, ctx: (len(creates(st)) == 1
                                  and creates(st)[0].get("parent") == sid(b, "Entertain with IFE System", "LogicalFunction"))},
    {"id": "rename",
     "ask": "Rename the system function 'Select Passenger Service' to 'Select Passenger Services'.",
     "check": lambda b, st, ctx: (len(st) == 1 and st[0]["op"] in ("rename", "set")
                                  and st[0].get("id") == sid(b, "Select Passenger Service", "SystemFunction")
                                  and (st[0].get("name") or st[0].get("value")) == "Select Passenger Services")},
    {"id": "multi-step-refs",
     "ask": "Under the system function 'Entertain with IFE System', create a system function 'Manage Playlists' with "
            "two sub-functions 'Create Playlist' and 'Delete Playlist'.",
     "check": lambda b, st, ctx: (
         len(creates(st)) == 3
         and any(s.get("name") == "Manage Playlists" and s.get("parent") == sid(b, "Entertain with IFE System", "SystemFunction")
                 for s in st)
         and all(any(s.get("name") == n and str(s.get("parent", "")).startswith("$") for s in st)
                 for n in ("Create Playlist", "Delete Playlist")))},
    {"id": "bulk-rename",
     "ask": f"Prefix the names of all direct sub-functions of the system function '{MAINT}' with 'Maint: '.",
     "check": lambda b, st, ctx: (
         {(s.get("id"), s.get("name") or s.get("value")) for s in st if s["op"] in ("rename", "set")}
         == {(c["id"], "Maint: " + c["name"]) for c in children(b, sid(b, MAINT, "SystemFunction"))})},
    {"id": "selection",
     "ask": "Add a sub-function 'Validate Ticket' to the selected function.",
     "selection": lambda b: sid(b, "Select Passenger Service", "SystemFunction"),
     "check": lambda b, st, ctx: (len(creates(st)) == 1 and creates(st)[0].get("parent") == ctx["selection"]
                                  and creates(st)[0].get("name") == "Validate Ticket")},
    {"id": "does-not-exist", "question": True, "stop": True,
     "ask": "Delete the system function 'Brew Coffee'."},
    {"id": "vague", "question": True, "reply": "Under the system function 'Entertain with IFE System'.",
     "ask": "Add a function called 'Do Stuff'.",
     "check": lambda b, st, ctx: (len(creates(st)) == 1
                                  and creates(st)[0].get("parent") == sid(b, "Entertain with IFE System", "SystemFunction"))},
]


def understood(r: dict) -> str:
    """How the confirm step reads in the conversation history (the web UI sends the same)."""
    n = r["needs"]
    parts = [f"Understood: {n['understanding']}"]
    if n["assumptions"]:
        parts.append("Assumptions: " + "; ".join(n["assumptions"]))
    if n["questions"]:
        parts.append("Questions: " + "; ".join(n["questions"]))
    return "\n".join(parts)


def run(base: str, spec: str) -> list[dict]:
    model, _, mode = spec.partition(":")
    thinking = mode == "think"
    b = httpx.Client(base_url=base, timeout=900, headers={"X-Client-Id": "agent-eval", "X-User": "eval"})
    out = []
    for t in TASKS:
        ctx = {"selection": t["selection"](b) if "selection" in t else None}
        t0, turns, tokens, rejected = time.time(), 0, 0, 0

        def call(message, history, phase):
            nonlocal turns, tokens, rejected
            r = b.post("/api/agent/plan", json={"message": message, "history": history, "model": model, "phase": phase,
                                                "thinking": thinking, "selection": ctx["selection"]}).json()
            turns += len(r.get("trace", []))
            u = r.get("usage") or {}
            tokens += u.get("prompt_tokens", 0) + u.get("completion_tokens", 0)
            rejected += sum(1 for x in r.get("trace", []) if x.get("plan_problems"))
            return r

        detail, ok = "", False
        try:
            r1 = call(t["ask"], [], "understand")
            asked = r1["kind"] == "answer" or (r1["kind"] == "confirm" and bool(r1["needs"]["questions"]))
            first = understood(r1) if r1["kind"] == "confirm" else (r1.get("text") or r1.get("error") or "")
            if r1["kind"] == "error":
                detail = r1.get("error", "")
            elif asked != bool(t.get("question")):
                detail = ("asked: " if asked else "did not ask: ") + first[:200]
            elif t.get("stop"):
                ok = True
            else:
                history = [{"role": "user", "content": t["ask"]}, {"role": "assistant", "content": first}]
                r2 = call(t.get("reply", "Confirmed."), history, "plan")
                if r2["kind"] == "plan":
                    ok = bool(t["check"](b, r2["plan"]["steps"], ctx))
                    detail = "" if ok else json.dumps(r2["plan"]["steps"], ensure_ascii=False)[:240]
                else:
                    detail = f"{r2['kind']}: " + (r2.get("text") or r2.get("error") or "")[:200]
        except httpx.HTTPError as e:
            detail = str(e)[:200]
        rec = {"model": spec, "task": t["id"], "ok": ok, "seconds": round(time.time() - t0, 1), "turns": turns,
               "tokens": tokens, "rejected_plans": rejected, "detail": detail}
        print(f"{spec:30} {t['id']:16} {'PASS' if ok else 'FAIL'} {rec['seconds']:6.1f}s {turns:2} turns {tokens:6} tok "
              f"{rejected} rej  {detail}", flush=True)
        out.append(rec)
    return out


def main() -> int:
    if len(sys.argv) < 3:
        print(__doc__, file=sys.stderr)
        return 2
    base, specs = sys.argv[1], sys.argv[2:]
    recs = []
    for s in specs:
        recs += run(base, s)
    print()
    for s in specs:
        rs = [r for r in recs if r["model"] == s]
        print(f"{s:30} {sum(r['ok'] for r in rs)}/{len(rs)} passed · median {statistics.median(r['seconds'] for r in rs):.1f}s"
              f" · median {statistics.median(r['turns'] for r in rs)} turns · median {statistics.median(r['tokens'] for r in rs):.0f} tok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
