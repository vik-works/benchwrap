# SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
#
# SPDX-License-Identifier: Apache-2.0

"""A staged assistant workflow with the human in the loop: capability -> actors -> functions -> exchanges -> modes ->
sunny-day scenario -> rainy-day scenario -> architecture diagram.

Each stage is one ordinary assistant request (agent.plan with the stage's brief): it looks things up, proposes a plan
(or a scenario), the human approves, rejects with a comment, or answers questions; apply, verify and undo are the
assistant's own. Nothing here mutates the model: the stages only compose requests and record what was applied.

The dossier is what was decided so far (the capability, actors, functions with their allocation, exchanges, modes,
scenarios, diagrams, the questions asked and their answers). It is built from the applied steps (ids from the apply
results, names and types read back from the model, nothing the language model claims) and goes with every later
stage's request as model data with ids, so that later stages need not search for them again. Elements undone or
deleted since drop out when the next request is composed.

Between stages a checkpoint: "next" (go on), more requests within the stage ("change X": an ordinary message while
the stage is current), "skip" (go on without changing anything) or "stop".
"""

from __future__ import annotations

import re
import time
import uuid
from typing import Any, Callable

Puppet = Callable[..., Any]

# The stages: id, title, and the generic brief for a free goal. {goal} is the workflow's goal, {cap} the capability
# (its name once known), {system} the system (from the dossier, else "the system"); a preset gives briefs with names.
# Each brief says what the stage adds for this goal and points at the dossier (sent with it), so that a later stage
# builds on what was made and does not wander off: only elements the goal needs, a few of each, named in the model's
# terms. The scenario and diagram briefs name only what the dossier has (a skipped stage leaves no modes).
STAGES: list[tuple[str, str, str]] = [
    ("capability", "Capability",
     "Create the System Analysis capability {cap_new} in the System Analysis capabilities package, with a one- or "
     "two-sentence description of it, for this goal: {goal}"),
    ("actors", "Actors",
     "Involve in the capability {cap} the actors this goal needs ({goal}): look up the existing System Analysis "
     "actors first and use those that take part; create new System Analysis actors (in the Structure package of "
     "System Analysis) only for the people and outside systems that are missing. Usually two to four actors."),
    ("functions", "Functions",
     "Create the system functions this goal needs ({goal}) under the Root System Function: usually four to eight, "
     "each a verb phrase. Allocate each one: what an actor of the dossier does to that actor, what the system does "
     "to {system}. Involve each one in the capability {cap}."),
    ("exchanges", "Exchanges",
     "Connect the functions of the dossier with the named functional exchanges this goal needs ({goal}): what flows "
     "between them (requests, data, goods, confirmations), each from the function that sends it to the function "
     "that receives it. Only between the dossier's functions; usually one exchange per interaction."),
    ("modes", "Modes",
     "Create a state machine on {system} with an initial pseudo state and the modes (type Mode, with the state "
     "machine as parent) that this goal depends on ({goal}), usually two to four, the transitions between them with "
     "triggers, and make the capability {cap} available in the modes where it works."),
    ("sunny", "Sunny day",
     "Write the sunny-day scenario of the capability {cap} for this goal ({goal}): everything works, as a sequence "
     "of the dossier's exchanges between its actors and {system}{in_mode}."),
    ("rainy", "Rainy day",
     "Write the rainy-day scenario of the capability {cap} for this goal ({goal}): one thing that plausibly goes "
     "wrong in its flow (a failure or an exception, not the weather), and how the system and the actors cope "
     "with it, using the dossier's functions and exchanges{modes_too}."),
    ("diagram", "Architecture",
     "Create a System Architecture Blank diagram “[SAB] {cap_name}” on {system} showing the capability's actors, "
     "{system} and the functions of the dossier."),
]
STAGE_IDS = [s[0] for s in STAGES]

CLOUD = "Stream Video from a Cloud Provider"
PRESETS: dict[str, dict[str, Any]] = {
    # the agentic showcase (tools/capella/scripts/showcase_golden.py does the same without a language model)
    "stream-cloud-video": {
        "title": CLOUD,
        "goal": f"“{CLOUD}”: after a Starlink retrofit, passengers stream films and series from a cloud streaming "
                "provider (Prime / Netflix style) over a satellite link.",
        "briefs": {
            "capability": f"Create the System Analysis capability “{CLOUD}” in the System Analysis capabilities "
                          "package: after a Starlink retrofit, passengers stream films and series from a cloud "
                          "streaming provider (Prime / Netflix style) over a satellite link.",
            "actors": "Involve the actors in the capability: the existing System Analysis actor “Passenger”, and two "
                      "new System Analysis actors “Cloud Streaming Provider” and “Satellite Link Provider” (create "
                      "them in the Structure package of System Analysis).",
            "functions": "Under the Root System Function create the system functions “Watch Streamed Video” "
                         "(allocated to Passenger), “Provide Video Stream” (allocated to Cloud Streaming Provider), "
                         "“Provide Satellite Link” (allocated to Satellite Link Provider), “Stream Video Content”, "
                         "“Monitor Satellite Link” and “Play Onboard Content” (these three allocated to IFE System), "
                         "and involve all six in the capability.",
            "exchanges": "Connect the functions with functional exchanges: “Title Selection” from Watch Streamed "
                         "Video to Stream Video Content, “Content Request” from Stream Video Content to Provide Video "
                         "Stream, “Video Stream” from Provide Video Stream to Stream Video Content, “Video Display” "
                         "from Stream Video Content to Watch Streamed Video, “Link Status” from Provide Satellite "
                         "Link to Monitor Satellite Link, “Onboard Video Display” from Play Onboard Content to Watch "
                         "Streamed Video.",
            "modes": "Create a state machine “Connectivity Modes” on IFE System with an initial pseudo state "
                     "“Initial” and the modes (type Mode) “Connected”, “Degraded” and “Offline” (all with the state "
                     "machine as parent), transitions Initial to Connected, Connected to Degraded (trigger “link degraded”), "
                     "Degraded to Connected (“link restored”), Degraded to Offline (“link lost”), Offline to "
                     "Connected (“link restored”), and make the capability available in Connected and Degraded.",
            "sunny": "Write the sunny-day scenario of the capability: the passenger selects a title, the system "
                     "requests the content from the cloud streaming provider, the video streams back and is "
                     "displayed to the passenger, while the satellite link reports its status; the system is "
                     "Connected.",
            "rainy": "Write the rainy-day scenario of the capability where the satellite link is lost and passengers "
                     "fall back to onboard content.",
            "diagram": f"Create a System Architecture Blank diagram “[SAB] {CLOUD}” on IFE System showing the three "
                       "actors, IFE System and the six functions of the capability.",
        },
    },
}

MAX_PER_OWNER = 5  # workflows kept per user (older ones are forgotten)
MAX_ALL = 200
MAX_ITEMS = 40  # per dossier list
MAX_NAME = 120

_flows: dict[str, dict] = {}


def _now() -> float:
    return round(time.time(), 1)


def skippable(skip: Any) -> list[str]:
    """The stages a workflow leaves out: known stage ids, in stage order; never the capability (the anchor of the
    others, adopted when it exists)."""
    want = {str(x) for x in skip} if isinstance(skip, (list, tuple)) else set()
    return [sid for sid in STAGE_IDS[1:] if sid in want]


def start(owner: str, preset: str | None = None, goal: str | None = None, capability_name: str | None = None,
          skip: Any = None) -> dict:
    """A new workflow for owner, at the first stage. preset: a known showcase (briefs with names); else goal, with
    the capability's name if known, and the stages to leave out (skip: stage ids; see skippable)."""
    p = PRESETS.get(preset or "") if preset else None
    if preset and p is None:
        raise ValueError(f"no workflow preset '{preset}'; known: {', '.join(PRESETS)}")
    if not p and not (goal or "").strip():
        raise ValueError("a workflow needs a goal or a preset")
    mine = sorted((w for w in _flows.values() if w["owner"] == owner), key=lambda w: w["created"])
    for w in mine[:max(0, len(mine) - MAX_PER_OWNER + 1)]:
        _flows.pop(w["id"], None)
    while len(_flows) >= MAX_ALL:
        _flows.pop(min(_flows.values(), key=lambda w: w["created"])["id"])
    name = " ".join(str(capability_name or "").split())[:MAX_NAME] if not p else ""
    wf = {"id": uuid.uuid4().hex[:12], "owner": owner, "preset": preset if p else None,
          "title": p["title"] if p else name or str(goal).strip()[:MAX_NAME],
          "goal": p["goal"] if p else str(goal).strip()[:600], "capability_name": name or None,
          "skip": [] if p else skippable(skip),
          "stage": 0, "status": "open",  # open: proposing in the stage; applied: checkpoint; stopped; done
          "created": _now(), "log": [], "pending": None,
          "dossier": {"capability": None, "actors": [], "system": None, "functions": [], "exchanges": [],
                      "state_machine": None, "modes": [], "transitions": [], "scenarios": [], "diagrams": [],
                      "decisions": []}}
    _flows[wf["id"]] = wf
    return wf


def dump() -> dict:
    """The workflows as data (persist.py keeps them across a restart of the backend)."""
    return {"flows": list(_flows.values())}


def restore(data: dict | None) -> int:
    """Workflows from dump(); the ones that do not look like one are left out. Returns how many."""
    _flows.clear()
    for w in (data or {}).get("flows") or []:
        if isinstance(w, dict) and isinstance(w.get("id"), str) and isinstance(w.get("dossier"), dict) \
                and isinstance(w.get("stage"), int) and 0 <= w["stage"] < len(STAGES):
            _flows[w["id"]] = w
    return len(_flows)


def get(id: str, owner: str) -> dict:
    wf = _flows.get(id)
    if not wf or wf["owner"] != owner:
        raise KeyError(id)
    return wf


def view(wf: dict) -> dict:
    """What the UI shows: stages with their state, the current one, the dossier."""
    stages = []
    for i, (sid, title, _) in enumerate(STAGES):
        st = "done" if i < wf["stage"] or wf["status"] == "done" else "current" if i == wf["stage"] else "next"
        if wf["status"] == "stopped" and i >= wf["stage"]:
            st = "stopped" if i == wf["stage"] else "next"
        if st == "done" and any(x["stage"] == sid and x["action"] == "skip" for x in wf["log"]):
            st = "skipped"
        adopted = any(x["stage"] == sid and x["action"] == "adopted" for x in wf["log"]) and not any(
            x["stage"] == sid and x["action"] == "applied" and x.get("ok") for x in wf["log"])
        omit = sid in (wf.get("skip") or []) and st in ("next", "skipped")
        stages.append({"id": sid, "title": title, "state": st, **({"adopted": True} if adopted else {}),
                       **({"omit": True} if omit else {})})
    return {k: wf[k] for k in ("id", "title", "goal", "status", "stage", "dossier", "log", "preset")} | {
        "capability_name": wf.get("capability_name"), "skip": list(wf.get("skip") or []),
        "stages": stages, "current": STAGE_IDS[wf["stage"]] if wf["stage"] < len(STAGES) else None,
        "brief": brief(wf) if wf["status"] in ("open", "applied") else None}


def brief(wf: dict) -> str:
    sid = STAGE_IDS[wf["stage"]]
    p = PRESETS.get(wf["preset"] or "")
    if p and sid in p["briefs"]:
        return p["briefs"][sid]
    d = wf["dossier"]
    name = (d.get("capability") or {}).get("name") or wf.get("capability_name")
    system = (d.get("system") or {}).get("name")
    modes = [m["name"] for m in d.get("modes") or []]
    avail = [m["name"] for m in d.get("modes") or [] if m.get("available")]
    return STAGES[wf["stage"]][2].format(
        goal=wf["goal"], cap=f"“{name}”" if name else "of the dossier",
        cap_new=f"“{name}”" if name else "(a short verb phrase as its name)", cap_name=name or "capability",
        system=f"“{system}”" if system else "the system (the System Analysis system component, not an actor)",
        in_mode=f", the system in the mode “{avail[0]}”" if avail else "",
        modes_too=" and its modes (" + ", ".join(f"“{m}”" for m in modes[:4]) + ")" if modes else "")


def _q(x: dict | None) -> str:
    return f"“{x['name']}” {x.get('type', '')} id {x['id']}".replace("  ", " ") if x else "none yet"


def dossier_text(d: dict) -> str:
    """The dossier as lines of model data (names and ids as the model holds them)."""
    lines = [f"Capability: {_q(d['capability'])}"]
    if d.get("system"):
        lines.append(f"System: {_q(d['system'])}")
    if d["actors"]:
        lines.append("Actors involved: " + "; ".join(_q(a) for a in d["actors"]))
    if d["functions"]:
        lines.append("Functions: " + "; ".join(
            _q(f) + (f" (allocated to “{f['allocated_to']}”)" if f.get("allocated_to") else "")
            + (" (involved)" if f.get("involved") else "") for f in d["functions"]))
    if d["exchanges"]:
        lines.append("Functional exchanges: " + "; ".join(
            f"“{x['name']}” id {x['id']} from “{x.get('source', '?')}” to “{x.get('target', '?')}”"
            for x in d["exchanges"]))
    if d.get("state_machine"):
        lines.append(f"State machine: {_q(d['state_machine'])}")
    if d["modes"]:
        lines.append("Modes: " + "; ".join(_q(m) + (" (capability available)" if m.get("available") else "")
                                         for m in d["modes"]))
    if d["transitions"]:
        lines.append(f"Transitions: {len(d['transitions'])}")
    if d["scenarios"]:
        lines.append("Scenarios: " + "; ".join(_q(s) for s in d["scenarios"]))
    if d["diagrams"]:
        lines.append("Diagrams: " + "; ".join(f"“{x['name']}” uid {x['uid']}" for x in d["diagrams"]))
    for q in d["decisions"][-8:]:
        lines.append(f"Decided ({q['stage']}): asked “{'; '.join(q['questions'])[:300]}”, answer “{q['answer'][:300]}”")
    return "\n".join(lines)


def request(wf: dict, message: str | None, revising: bool = False) -> str:
    """The stage's request as the assistant gets it: the brief (with what the human added) and the dossier.
    revising: the stage's plan is applied already and the human wants something changed in it."""
    skip = wf.get("skip") or []
    n = sum(1 for sid in STAGE_IDS if sid not in skip)
    k = sum(1 for sid in STAGE_IDS[:wf["stage"] + 1] if sid not in skip)
    head = f"Step {k} of {n} of the workflow “{wf['title']}”: {STAGES[wf['stage']][1].lower()}."
    said = (message or "").strip()
    parts = [head, brief(wf)]
    if said and revising:
        parts[1] = (f"This step ({brief(wf)}) is applied already, see below. Now the user wants this changed in it, "
                    f"and only this: {said}")
    elif said and said != brief(wf):
        parts[1] = f"{brief(wf)}\nThe user adds: {said}"
    parts.append("Only this step's changes; the later steps follow. Decided so far (model data from earlier steps, "
                 "ids included, no need to look these up again):\n" + dossier_text(wf["dossier"]))
    return "\n".join(parts)


def asked(wf: dict, result: dict) -> None:
    """A stage reply: questions the assistant asked are remembered, so the human's answer becomes a decision."""
    if result.get("kind") == "confirm" and (result.get("needs") or {}).get("questions"):
        wf["pending"] = {"stage": STAGE_IDS[wf["stage"]], "questions": [str(q)[:300] for q in
                                                                         result["needs"]["questions"][:6]]}


def answered(wf: dict, message: str | None) -> None:
    if wf.get("pending") and (message or "").strip():
        wf["dossier"]["decisions"] = (wf["dossier"]["decisions"] + [
            {**wf["pending"], "answer": str(message).strip()[:600]}])[-MAX_ITEMS:]
        wf["pending"] = None


# --------------------------------------------------------------------------------------------- recording applies


def _obj(puppet: Puppet, id: str, cache: dict) -> dict | None:
    if id not in cache:
        try:
            o = puppet("GET", "/object", id=id)
            actor = any(a.get("name") == "actor" and str(a.get("value")).lower() == "true"
                        for a in o.get("attributes") or [])
            cache[id] = {"id": id, "name": str(o.get("name") or "")[:MAX_NAME], "type": o.get("type"),
                         **({"actor": True} if actor else {})}
        except Exception:  # noqa: BLE001 - gone, or not an element
            cache[id] = None
    return cache[id]


def _put(lst: list, item: dict) -> dict:
    for x in lst:
        if x["id"] == item["id"]:
            x.update({k: v for k, v in item.items() if v is not None})
            return x
    if len(lst) < MAX_ITEMS:
        lst.append(item)
    return item


def _place(d: dict, o: dict) -> dict | None:
    """Put a model element into its place in the dossier (by its type); returns the dossier entry."""
    t = o.get("type") or ""
    plain = {k: o[k] for k in ("id", "name", "type")}
    if t == "Capability":
        if not d["capability"] or d["capability"]["id"] == o["id"]:
            d["capability"] = plain
        return d["capability"]
    if t == "SystemComponent":
        if o.get("actor"):
            return _put(d["actors"], plain)
        d["system"] = plain
        return d["system"]
    if t == "SystemFunction":
        return _put(d["functions"], plain)
    if t == "FunctionalExchange":
        return _put(d["exchanges"], plain)
    if t == "StateMachine":
        d["state_machine"] = plain
        return plain
    if t in ("Mode", "State"):
        return _put(d["modes"], plain)
    if t == "StateTransition":
        return _put(d["transitions"], plain)
    if t == "Scenario":
        return _put(d["scenarios"], plain)
    return None


def record(puppet: Puppet, wf: dict, steps: list[dict], applied: dict) -> None:
    """What an approved plan of the current stage did, into the dossier; the stage reaches its checkpoint."""
    d = wf["dossier"]
    cache: dict[str, Any] = {}
    refs = applied.get("refs") or {}

    def rid(x: Any) -> str | None:
        return refs.get(x[1:], None) if isinstance(x, str) and x.startswith("$") else x if isinstance(x, str) else None

    oks = {} if applied.get("rolledBack") else {r["step"]: r for r in applied.get("results") or [] if r.get("ok")}
    for i, s in enumerate(steps, 1):
        r = oks.get(i)
        if not r:
            continue
        op = s.get("op")
        if op in ("create", "rename", "set", "scenario", "connect") and r.get("id"):
            o = _obj(puppet, r["id"], cache)
            e = _place(d, o) if o else None
            if op == "connect" and e is not None and o and o.get("type") == "FunctionalExchange":
                src, tgt = (_obj(puppet, rid(s.get(k)) or "", cache) for k in ("source", "target"))
                e["source"], e["target"] = (x["name"] if x else None for x in (src, tgt))
            if op == "scenario" and e is not None and r.get("diagram"):
                e["diagram"] = r["diagram"]
        elif op == "link":
            src, tgt = (_obj(puppet, rid(s.get(k)) or "", cache) for k in ("source", "target"))
            if not src or not tgt:
                continue
            rel = s.get("relation")
            _place(d, src)
            et = _place(d, tgt)
            if rel == "allocates" and et is not None and tgt.get("type") == "SystemFunction":
                et["allocated_to"] = src["name"]
                if src.get("type") == "SystemComponent" and not src.get("actor"):
                    d["system"] = {k: src[k] for k in ("id", "name", "type")}
            elif rel == "involves" and et is not None and tgt.get("type") == "SystemFunction":
                et["involved"] = True
            elif rel == "available_in" and et is not None and tgt.get("type") in ("Mode", "State"):
                et["available"] = True
        elif op == "diagram" and r.get("diagram"):
            _put(d["diagrams"], {"id": r["diagram"], "uid": r["diagram"], "name": str(s.get("name") or s.get("kind"))[
                :MAX_NAME], "kind": s.get("kind")})
    wf["log"].append({"stage": STAGE_IDS[wf["stage"]], "action": "applied", "at": _now(),
                      "steps": len(steps), "ok": bool(applied.get("done"))})
    if applied.get("done"):
        wf["status"] = "applied"


def refresh(puppet: Puppet, wf: dict) -> None:
    """Drop what is no longer in the model (undone, deleted by someone), keep names current."""
    d = wf["dossier"]
    cache: dict[str, Any] = {}
    for k in ("capability", "system", "state_machine"):
        if d.get(k):
            o = _obj(puppet, d[k]["id"], cache)
            d[k] = None if not o else {**d[k], "name": o["name"]}
    for k in ("actors", "functions", "exchanges", "modes", "transitions", "scenarios"):
        keep = []
        for x in d[k]:
            o = _obj(puppet, x["id"], cache)
            if o:
                keep.append({**x, "name": o["name"]})
        d[k] = keep


# ------------------------------------------------------------------------------- what is in the model already

CAPABILITY_LAYER = "SystemAnalysis"


def existing_capability(puppet: Puppet, name: str | None) -> dict | None:
    """The System Analysis capability of this name (case and spaces aside), if the model has one."""
    want = " ".join(str(name or "").split()).lower()
    if not want:
        return None
    try:
        hits = puppet("GET", "/search", q=str(name).strip(), type="Capability", limit=25).get("results") or []
    except Exception:  # noqa: BLE001 - not found then: the stage proposes it as before
        return None
    for h in hits:
        if " ".join(str(h.get("name") or "").split()).lower() == want and "apabilit" in str(h.get("type")) \
                and h.get("layer") in (None, CAPABILITY_LAYER):
            return {"id": h["id"], "name": str(h.get("name"))[:MAX_NAME], "type": h.get("type") or "Capability"}
    return None


def adopt(wf: dict, cap: dict) -> bool:
    """The capability stage when its capability exists already: taken into the dossier as it is (nothing created),
    and the stage at its checkpoint (go on, or change something in it). False when it is not that stage any more."""
    if STAGE_IDS[wf["stage"]] != "capability" or wf["status"] not in ("open", "applied"):
        return False
    if wf["dossier"]["capability"] and wf["dossier"]["capability"]["id"] != cap["id"]:
        return False
    wf["dossier"]["capability"] = {k: cap[k] for k in ("id", "name", "type")}
    wf["status"] = "applied"
    wf["pending"] = None
    wf["log"].append({"stage": "capability", "action": "adopted", "at": _now(), "id": cap["id"]})
    return True


def adopt_preset(puppet: Puppet, wf: dict) -> bool:
    """A capability stage with a known name (a preset's, or the one a free goal was started with), not begun yet:
    if the model has the capability (an earlier run, the golden showcase, "take X to architecture"), adopt it instead
    of asking the assistant to create it a second time."""
    name = wf["title"] if wf.get("preset") else wf.get("capability_name")
    if not name or STAGE_IDS[wf["stage"]] != "capability" or wf["status"] != "open" \
            or wf["dossier"]["capability"] or any(x["stage"] == "capability" for x in wf["log"]):
        return False
    cap = existing_capability(puppet, name)
    return adopt(wf, cap) if cap else False


def proposed_capability(steps: list[dict]) -> str | None:
    """The name of the one capability a plan creates (the capability stage's plan), else None."""
    caps = [s for s in steps if s.get("op") == "create" and "apabilit" in str(s.get("type")) and s.get("name")]
    return str(caps[0]["name"]) if len(caps) == 1 else None


def advance(wf: dict, action: str) -> dict:
    """The human's checkpoint: next (go on), skip (go on without this stage), stop."""
    if wf["status"] in ("stopped", "done"):
        raise ValueError(f"the workflow is {wf['status']}")
    sid = STAGE_IDS[wf["stage"]]
    if action == "stop":
        wf["status"] = "stopped"
    elif action in ("next", "skip"):
        wf["stage"] += 1
        while wf["stage"] < len(STAGES) and STAGE_IDS[wf["stage"]] in (wf.get("skip") or []):
            # left out when the workflow was started (the human saw and chose the stages)
            wf["log"].append({"stage": STAGE_IDS[wf["stage"]], "action": "skip", "at": _now(), "planned": True})
            wf["stage"] += 1
        wf["status"] = "done" if wf["stage"] >= len(STAGES) else "open"
        if wf["status"] == "done":
            wf["stage"] = len(STAGES) - 1
    else:
        raise ValueError("action is one of next, skip, stop")
    wf["pending"] = None
    wf["log"].append({"stage": sid, "action": action, "at": _now()})
    return wf


# --------------------------------------------------------------------- offering the workflow for a chat request

# what a request names of the stages' work (a cheap look at the words, a hint for the model, never a decision)
_STAGE_WORDS = {
    "actors": r"\bactors?\b",
    "functions": r"\bfunctions?\b",
    "exchanges": r"\b(functional )?exchanges?\b|\bflows?\b|\binterfaces?\b",
    "modes": r"\bmodes?\b|\bstates?\b|\bstate machines?\b",
    "scenarios": r"\bscenarios?\b|\bsunny[- ]day\b|\brainy[- ]day\b|\bsequence\b",
    "architecture": r"\barchitecture\b|\bdiagrams?\b|\b(SAB|blank)\b",
}
_NEW_CAPABILITY = re.compile(r"\b(new|model|add|create|introduce|design|build)\b[^.?!]{0,80}\bcapabilit(y|ies)\b"
                             r"|\bcapabilit(y|ies)\b[^.?!]{0,60}\b(for|to support|that)\b", re.I)
_END_TO_END = re.compile(r"\bfrom (the )?capabilit(y|ies) (all the way )?(to|through|down to)\b"
                         r"|\bend[- ]to[- ]end\b|\bstep by step\b|\bguided\b|\ball the way to\b", re.I)
_SMALL = re.compile(r"^\s*(rename|delete|remove|move|set|change|show|list|what|how|which|where|why|who|is|are|does)\b",
                    re.I)


def looks_multi_stage(text: str) -> bool:
    """Whether a chat request reads like several of the workflow's stages (a new capability with its actors,
    functions, scenarios; "take X from capability to architecture"), rather than one change or a question."""
    t = " ".join(str(text or "").split())
    if not t or len(t) > 2000 or _SMALL.match(t):
        return False
    named = sum(1 for w in _STAGE_WORDS.values() if re.search(w, t, re.I))
    if _END_TO_END.search(t) and (named >= 1 or re.search(r"\bcapabilit", t, re.I)):
        return True
    return bool(_NEW_CAPABILITY.search(t)) and named >= 2


def offer(request: str, args: dict | None = None) -> dict:
    """The workflow the assistant offers for a chat request (nothing starts: the human decides in the reply card):
    the goal, the capability's name if the request gives one, the stages with the ones proposed to leave out."""
    a = args or {}
    goal = " ".join(str(a.get("goal") or "").split())[:600] or " ".join(str(request).split())[:600]
    name = " ".join(str(a.get("capability_name") or "").split())[:MAX_NAME]
    if not name:
        m = re.search(r"capabilit(?:y|ies)\s+(?:called|named)?\s*[“\"'‘]([^”\"'’]{3,%d})[”\"'’]" % MAX_NAME, request, re.I) \
            or re.search(r"[“\"'‘]([^”\"'’]{3,%d})[”\"'’]\s+capabilit" % MAX_NAME, request, re.I)
        name = m.group(1).strip() if m else ""
    skip = skippable(a.get("skip_stages") or a.get("skip") or [])
    return {"goal": goal, "capability_name": name or None, "skip": skip,
            "stages": [{"id": sid, "title": title, **({"skip": True} if sid in skip else {})}
                       for sid, title, _ in STAGES]}
