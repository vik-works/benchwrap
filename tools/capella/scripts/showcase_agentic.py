#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
#
# SPDX-License-Identifier: Apache-2.0

"""The agentic showcase with the language model and a scripted human: the staged workflow (backend workflow.py)
"Stream Video from a Cloud Provider", stage by stage, through the same routes the web UI uses.

  tools/capella/scripts/showcase_agentic.py [http://localhost:8719] [<model>:think=plan, default: $AGENT_MODEL:think=plan] [--out DIR]
      [--goal "passengers order snacks from the seat display and the crew delivers them"]

Runs against a backend on a fresh copy of the IFE sample with AGENT_ALLOW_OVERRIDE=1 (e.g. pm-stage :8660 and a
backend on :8719); it changes the model: never point it at a live stack. The model spec is as in agent_eval.py.

Per stage: POST /api/agent/plan {workflow, message: ""} (the stage's brief and the dossier go with it); the scripted
human answers questions (ANSWERS, else "follow the brief"), confirms an understanding, once rejects a plan with a
comment (REJECT), approves every plan (POST /api/agent/apply {workflow}) and checks it (/api/agent/verify); a failed
apply goes back as a rejection with the error. Then the checkpoint: POST /api/agent/workflow/{id}/advance "next".
At the end the diagrams the workflow made are exported as SVG (and PNG with rsvg-convert) to --out, with
showcase_agentic.json (per stage: rounds, what the human was asked and said, plan steps, apply and verify, seconds,
LLM turns and tokens) and the final dossier.

--goal: a free goal instead of the preset, started the way the web UI starts it from the chat: the goal goes to the
assistant as an ordinary request (POST /api/agent/plan, no workflow); when it offers the guided workflow (kind
"offer"), the scripted human presses "Start guided workflow" with the offer as it is (goal, capability name, stages
left out); when it does not, the workflow is started with the goal as typed (reported as "offered": false). No
scripted rejection then, and every question gets the default answer.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent))
from agent_eval import thinking_of, understood  # noqa: E402


def _opt(name: str) -> str | None:
    return sys.argv[sys.argv.index(name) + 1] if name in sys.argv else None


GOAL = _opt("--goal")
_VALUES = {sys.argv.index(n) + 1 for n in ("--out", "--goal") if n in sys.argv}
ARGS = [a for i, a in enumerate(sys.argv[1:], 1) if not a.startswith("--") and i not in _VALUES]
BASE = next((a for a in ARGS if a.startswith("http")), "http://localhost:8719")
SPEC = next((a for a in ARGS if not a.startswith("http")), f"{os.environ.get('AGENT_MODEL', '')}:think=plan")
OUT = Path(_opt("--out") or ("out/showcase-agentic-goal" if GOAL else "out/showcase-agentic"))

# what the scripted human answers when a stage asks (by stage; the first matching keyword wins)
ANSWERS = {
    "capability": [("package", "The System Analysis capabilities package “Capabilities”.")],
    "actors": [("", "Create the two new actors in the System Analysis Structure package; Passenger is the existing "
                    "System Analysis actor.")],
    "modes": [("", "Put the state machine directly under IFE System; the modes go under the state machine.")],
}
DEFAULT_ANSWER = "Follow the brief as written; where it leaves a choice, take the usual Capella one."
# once in the run, the human comments a plan instead of approving it (the "change X" checkpoint)
REJECT = {"capability": "Also give the capability a description: passengers stream on-demand films and series "
                        "from a cloud provider over the satellite link."}
MAX_ROUNDS = 5


def main() -> int:
    model, _, mode = SPEC.partition(":")
    thinking = thinking_of(mode)
    b = httpx.Client(base_url=BASE, timeout=900,
                     headers={"X-Client-Id": "showcase-agentic", "X-User": "showcase%20human"})
    OUT.mkdir(parents=True, exist_ok=True)
    t_all = time.time()
    report: dict = {"model": SPEC, "stages": []}
    if GOAL:  # as from the chat: the assistant is asked, and offers the workflow (or not)
        c0 = time.time()
        r = b.post("/api/agent/plan", json={"message": GOAL, "history": [], "phase": "understand", "model": model,
                                            "thinking": thinking}).json()
        offer = r.get("offer") if r.get("kind") == "offer" else None
        report["goal"] = GOAL
        report["offer"] = {"offered": bool(offer), "kind": r.get("kind"), "s": round(time.time() - c0, 1),
                           "offer": offer or r.get("offer"), "said": None if offer else str(
                               r.get("text") or r.get("error") or (r.get("plan") or {}).get("summary") or "")[:400]}
        print(f"chat: {'offered the workflow' if offer else 'did NOT offer (' + str(r.get('kind')) + ')'} in "
              f"{report['offer']['s']}s: {json.dumps(offer or {}, ensure_ascii=False)[:300]}", flush=True)
        o = offer or {"goal": GOAL}
        wf = b.post("/api/agent/workflow", json={k: o.get(k) for k in ("goal", "capability_name", "skip")}).json()
    else:
        wf = b.post("/api/agent/workflow", json={"preset": "stream-cloud-video"}).json()
    print(f"workflow {wf['id']}: {wf['title']} ({len(wf['stages'])} stages"
          + (f", left out: {', '.join(wf.get('skip') or [])}" if wf.get("skip") else "") + ")", flush=True)
    report["workflow"] = wf["id"]
    rejected_once = set()
    while wf["status"] in ("open", "applied"):
        stage = wf["current"]
        rec = {"stage": stage, "brief": wf["brief"], "rounds": [], "applied": False, "verified": None}
        if wf["status"] == "applied":  # in the model already (adopted): the checkpoint, go on
            rec.update(applied=True, adopted=True, seconds=0.0)
            report["stages"].append(rec)
            print(f"{stage:11} ADOPTED (in the model already)", flush=True)
            wf = b.post(f"/api/agent/workflow/{wf['id']}/advance", json={"action": "next"}).json()
            continue
        t0 = time.time()
        history: list[dict] = []
        message, phase = "", "understand"
        said: list[str] = []  # what the plan answers (the verifier's request): the stage's request, the answers
        for _ in range(MAX_ROUNDS):
            c0 = time.time()
            r = b.post("/api/agent/plan", json={"workflow": wf["id"], "message": message, "history": history,
                                                "phase": phase, "model": model, "thinking": thinking}).json()
            if "kind" not in r:
                rec["rounds"].append({"error": r})
                break
            tr = r.get("trace", [])
            u = r.get("usage") or {}
            rnd = {"human": message or "(the stage's brief)", "phase": phase, "kind": r["kind"],
                   "s": round(time.time() - c0, 1), "turns": len(tr),
                   "tokens": u.get("prompt_tokens", 0) + u.get("completion_tokens", 0),
                   "rejected_by_checks": sum(1 for x in tr if x.get("plan_problems"))}
            rec["rounds"].append(rnd)
            asked_text = (r.get("text") if r["kind"] == "answer" else understood(r) if r["kind"] == "confirm"
                          else r.get("error") if r["kind"] == "error" else None)
            history.append({"role": "user", "content": r.get("request") or message})
            if message != "Confirmed.":
                said.append(r.get("request") or message)
            if r["kind"] == "plan":
                p = r["plan"]
                steps = p["steps"]
                rnd["plan"] = {"summary": p.get("summary"), "steps": [s.get("label") or s.get("op") for s in steps]}
                history.append({"role": "assistant", "content": (
                    f"(I proposed a scenario with propose_scenario: {p.get('summary')} The text was:\n{p.get('dsl')})"
                    if p.get("kind") == "scenario" else
                    f"(I proposed a plan with propose_plan: {p.get('summary')} It had these steps: "
                    + json.dumps([{k: v for k, v in s.items() if k != 'label'} for s in steps]) + ")")})
                if not GOAL and stage in REJECT and stage not in rejected_once:
                    rejected_once.add(stage)
                    message, phase = "Rejected: " + REJECT[stage], "plan"
                    rnd["human_rejected"] = REJECT[stage]
                    continue
                a0 = time.time()
                applied = b.post("/api/agent/apply", json={"steps": steps, "workflow": wf["id"]}).json()
                rnd["apply_s"] = round(time.time() - a0, 1)
                if not applied.get("done"):
                    err = next((x.get("error") for x in applied.get("results", []) if not x.get("ok")), None) \
                        or applied.get("detail")
                    rnd["apply_error"] = str(err)[:300]
                    rnd["rolled_back"] = bool(applied.get("rolledBack"))
                    message, phase = (f"Rejected: applying it failed: {err}. "
                                      + ("Nothing of it is left in the model: propose the whole step again, corrected."
                                         if applied.get("rolledBack") else "")), "plan"
                    continue
                v0 = time.time()
                v = b.post("/api/agent/verify", json={"request": "\nThen: ".join(said), "steps": steps,
                                                      "applied": applied, "model": model}).json()
                rnd["verify_s"] = round(time.time() - v0, 1)
                rec["applied"], rec["verified"] = True, bool(v.get("ok"))
                if not v.get("ok"):
                    rnd["verify"] = {"verdict": v.get("verdict"),
                                     "failed": [c for c in v.get("checks", []) if not c.get("ok")][:8]}
                rnd["changes"] = sum(x.get("changes") or 1 for x in applied.get("results", []) if x.get("ok"))
                if p.get("kind") == "scenario":
                    rec["scenario_text"] = p.get("dsl")
                wf = applied.get("workflow") or wf
                break
            if asked_text:
                rnd["assistant_said"] = asked_text[:1200]
                history.append({"role": "assistant", "content": asked_text})
            if r["kind"] == "confirm" and r["needs"].get("questions"):
                qs = " ".join(r["needs"]["questions"]).lower()
                message = next((a for k, a in ([] if GOAL else ANSWERS.get(stage, [])) if k in qs), DEFAULT_ANSWER)
                rnd["human_asked"] = r["needs"]["questions"]
            elif r["kind"] == "confirm":
                message = "Confirmed."
            else:  # an answer instead of a plan, or an error: ask for the plan
                message = "Please propose the changes for this step now."
            phase = "plan"
        rec["seconds"] = round(time.time() - t0, 1)
        report["stages"].append(rec)
        last = rec["rounds"][-1] if rec["rounds"] else {}
        print(f"{stage:11} {'APPLIED' if rec['applied'] else 'NOT APPLIED'}"
              f"{'' if rec['verified'] is None else ' verified' if rec['verified'] else ' UNVERIFIED'} "
              f"{rec['seconds']:6.1f}s {len(rec['rounds'])} round(s), "
              f"{sum(x.get('turns', 0) for x in rec['rounds'])} turns; "
              + ("asked: " + "; ".join(q for x in rec["rounds"] for q in x.get("human_asked", [])) + "; "
                 if any(x.get("human_asked") for x in rec["rounds"]) else "")
              + (f"{len((last.get('plan') or {}).get('steps', []))} steps" if last.get("plan") else
                 str(last.get("assistant_said") or last.get("error") or "")[:200]), flush=True)
        wf = b.post(f"/api/agent/workflow/{wf['id']}/advance", json={"action": "next"}).json()
    report["seconds"] = round(time.time() - t_all, 1)
    report["dossier"] = wf["dossier"]
    d = wf["dossier"]
    shots = [(x["uid"], x["name"]) for x in d["diagrams"]] + [(s["diagram"], s["name"]) for s in d["scenarios"]
                                                              if s.get("diagram")]
    for uid, name in shots:
        safe = "".join(c if c.isalnum() else "-" for c in name).strip("-")[:60]
        svg = b.get(f"/api/diagram/{uid}/svg")
        if svg.status_code == 200:
            f = OUT / f"{safe}.svg"
            f.write_bytes(svg.content)
            if shutil.which("rsvg-convert"):
                subprocess.run(["rsvg-convert", "-b", "white", "-o", str(f.with_suffix(".png")), str(f)], check=False)
            report.setdefault("diagrams", []).append(str(f))
    (OUT / "showcase_agentic.json").write_text(json.dumps(report, indent=1, ensure_ascii=False), encoding="utf-8")
    ok = sum(1 for s in report["stages"] if s["applied"])
    print(f"\n{ok}/{len(report['stages'])} stages applied, "
          f"{sum(1 for s in report['stages'] if s['verified'])} verified, {report['seconds']}s in all; "
          f"report {OUT / 'showcase_agentic.json'}", flush=True)
    return 0 if ok == len(report["stages"]) else 1


if __name__ == "__main__":
    sys.exit(main())
