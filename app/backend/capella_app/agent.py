# SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
#
# SPDX-License-Identifier: Apache-2.0

"""The modelling assistant: understand and confirm the need, plan, get the plan approved (or corrected), apply, verify.

Two phases, each with its own tools, so a model cannot skip one. "understand": look things up, then confirm_needs
(what was understood, the assumptions, open questions); the user confirms or corrects. "plan": propose_plan; the user
approves, or rejects with a comment and the model revises. Thinking (reasoning before answering) is a per-request
switch with a token budget: the larger models are much better with it on.

Any OpenAI-compatible chat endpoint with tool calls will do (AGENT_BASE_URL, AGENT_MODEL, AGENT_API_KEY); the default
is a local giq server. The language model only ever *reads* the model (search, inspect, what Capella offers to create
where, what is on the diagram at hand) and *proposes* a plan. The plan is checked against the model before anyone
sees it (ids exist, each new element's type is one Capella's own "Add Capella Element" menu offers under its parent);
problems go back to the model to fix. Applying an approved plan involves no language model at all: each step is an
ordinary puppet operation (attributed, undoable, in the history). Verifying re-reads what the steps touched and
compares, then asks the model whether the result does what was asked.
"""

import json
import os
import time
import urllib.parse
from collections.abc import Callable
from typing import Any

import httpx

BASE_URL = os.environ.get("AGENT_BASE_URL", "http://localhost:8084/v1").rstrip("/")
MODEL = os.environ.get("AGENT_MODEL", "gemma-4-12b")
API_KEY = os.environ.get("AGENT_API_KEY", "")
MAX_TURNS = int(os.environ.get("AGENT_MAX_TURNS", "10"))
TIMEOUT_S = float(os.environ.get("AGENT_TIMEOUT_S", "300"))
THINKING = os.environ.get("AGENT_THINKING", "off") == "on"
THINK_BUDGET = int(os.environ.get("AGENT_THINK_BUDGET", "2048"))
# Which model runs (and whether it thinks) is the deployment's decision; a test deployment may let requests choose
# (scripts/agent_eval.py compares models that way).
ALLOW_OVERRIDE = os.environ.get("AGENT_ALLOW_OVERRIDE", "0") == "1"


def _choose(model: str | None, thinking: bool | None) -> tuple[str, bool]:
    if not ALLOW_OVERRIDE:
        return MODEL, THINKING
    return model or MODEL, THINKING if thinking is None else thinking

# call(method, route, **params) -> json: the backend's puppet() (aird filled in); body via content=
Puppet = Callable[..., Any]

SYSTEM = """You are a modelling assistant for a Capella model (Arcadia method, MBSE). You change it for the user through
tools, in two phases. Never invent ids: use ids from tool results, or "$<ref>" for an element an earlier step creates.

Phase "understand" (the user made a new request, or corrected your understanding):
- Look up everything the request refers to: find_elements, list_children, get_element, current_diagram.
- Then call confirm_needs and stop. Say what you understood in model terms (which elements, where), the assumptions
  you made, and questions you cannot decide yourself.
- A name found in several places or layers when the request does not say which one: that is a question.
- Something the request refers to does not exist: say so as a question. A request missing what you need (where to
  put a new element, which layer, which name) is a question too. Do not fill gaps with guesses.

Phase "plan" (the user confirmed, or rejected a plan with a comment):
- For every parent you create under, call what_can_i_create(parent_id) and use one of its types, spelled exactly.
- Call propose_plan with all steps. Nothing changes until the user approves.
- A rejected plan comes with the user's comment: revise the plan accordingly.

Steps: {"op":"create","ref":"f1","parent":"<id or $ref>","type":"<from what_can_i_create>","name":"..."},
{"op":"rename","id":"<id or $ref>","name":"..."}, {"op":"set","id":"...","feature":"<attribute name>","value":"..."},
{"op":"delete","id":"..."}. A later step may use "$f1" for the element step "f1" creates.
Arcadia layers: Operational Analysis (OA), System Analysis (SA), Logical Architecture (LA), Physical Architecture (PA).
Keep your text short."""

TOOLS = [
    {"type": "function", "function": {
        "name": "find_elements",
        "description": "Search the model by name (substring, case-insensitive). Returns id, name, type, path, layer.",
        "parameters": {"type": "object", "properties": {
            "query": {"type": "string", "description": "part of the name"},
            "type": {"type": "string", "description": "optional metaclass, e.g. SystemFunction, LogicalComponent, "
                                                       "AbstractFunction (any function), Component"}},
            "required": ["query"]}}},
    {"type": "function", "function": {
        "name": "get_element",
        "description": "An element's attributes, path, and what it references (names and ids).",
        "parameters": {"type": "object", "properties": {"id": {"type": "string"}}, "required": ["id"]}}},
    {"type": "function", "function": {
        "name": "list_children",
        "description": "The elements directly contained in an element (id, name, type, how many children each has).",
        "parameters": {"type": "object", "properties": {"id": {"type": "string"}}, "required": ["id"]}}},
    {"type": "function", "function": {
        "name": "what_can_i_create",
        "description": "The element types Capella allows to create directly under this parent.",
        "parameters": {"type": "object", "properties": {"parent_id": {"type": "string"}}, "required": ["parent_id"]}}},
    {"type": "function", "function": {
        "name": "current_diagram",
        "description": "What is shown on the diagram the user has open: elements with name, type, id.",
        "parameters": {"type": "object", "properties": {}}}},
    {"type": "function", "function": {
        "name": "confirm_needs",
        "description": "Phase 'understand': tell the user what you understood, then stop and wait for confirmation.",
        "parameters": {"type": "object", "properties": {
            "understanding": {"type": "string", "description": "what will change, in model terms (elements, where)"},
            "assumptions": {"type": "array", "items": {"type": "string"}},
            "questions": {"type": "array", "items": {"type": "string"},
                          "description": "what the user has to decide; empty if nothing"}},
            "required": ["understanding"]}}},
    {"type": "function", "function": {
        "name": "propose_plan",
        "description": "Propose the changes. The user approves them before anything happens.",
        "parameters": {"type": "object", "properties": {
            "summary": {"type": "string", "description": "one sentence: what the plan achieves"},
            "steps": {"type": "array", "items": {"type": "object", "properties": {
                "op": {"type": "string", "enum": ["create", "rename", "set", "delete"]},
                "ref": {"type": "string"}, "parent": {"type": "string"}, "type": {"type": "string"},
                "name": {"type": "string"}, "id": {"type": "string"}, "feature": {"type": "string"},
                "value": {"type": "string"}, "why": {"type": "string"}},
                "required": ["op"]}}},
            "required": ["summary", "steps"]}}},
]


READ_TOOLS = ("find_elements", "get_element", "list_children", "what_can_i_create", "current_diagram")


def _tools(phase: str) -> list[dict]:
    final = "confirm_needs" if phase == "understand" else "propose_plan"
    return [t for t in TOOLS if t["function"]["name"] in READ_TOOLS or t["function"]["name"] == final]


def _llm(messages: list[dict], tools: list[dict] | None, model: str, thinking: bool = False) -> tuple[dict, dict, float]:
    body: dict[str, Any] = {"model": model, "messages": messages, "max_tokens": 6000 if thinking else 1500,
                            "temperature": 0.6 if thinking else 0.2,
                            "chat_template_kwargs": {"enable_thinking": thinking}}
    if thinking:
        body["reasoning_budget_tokens"] = THINK_BUDGET
    if tools:
        body["tools"] = tools
    headers = {"Authorization": f"Bearer {API_KEY}"} if API_KEY else {}
    t0 = time.time()
    r = httpx.post(f"{BASE_URL}/chat/completions", json=body, headers=headers, timeout=TIMEOUT_S)
    r.raise_for_status()
    j = r.json()
    return j["choices"][0]["message"], j.get("usage") or {}, time.time() - t0


def models() -> dict:
    """What the deployment configured (and, where overrides are allowed, what the endpoint offers)."""
    out: dict[str, Any] = {"baseUrl": BASE_URL, "model": MODEL, "thinking": THINKING, "override": ALLOW_OVERRIDE}
    if ALLOW_OVERRIDE:
        headers = {"Authorization": f"Bearer {API_KEY}"} if API_KEY else {}
        try:
            r = httpx.get(f"{BASE_URL}/models", headers=headers, timeout=10)
            out["models"] = [m["id"] for m in r.json().get("data", [])]
        except (httpx.HTTPError, ValueError, KeyError):
            out["models"] = []
    return out


# ------------------------------------------------------------------------------------------------ read tools


def _short(v: Any, n: int = 160) -> Any:
    if isinstance(v, str) and len(v) > n:
        return v[:n] + "…"
    return v


def _find(puppet: Puppet, query: str, type: str | None = None) -> dict:
    params = {"q": query, "limit": 12}
    if type:
        params["type"] = type
    r = puppet("GET", "/search", **params)
    return {"total": r["total"], "results": [{k: x[k] for k in ("id", "name", "type", "path", "layer")}
                                             for x in r["results"]]}


def _get(puppet: Puppet, id: str) -> dict:
    o = puppet("GET", "/object", id=id)
    attrs = {a["name"]: _short(a["value"]) for a in o.get("attributes", [])
             if a.get("value") not in (None, "", "false") and a["name"] not in ("id", "sid")}
    refs = {}
    for r in o.get("references", []):
        if r.get("targets"):
            refs[r["name"]] = [{"id": t["id"], "name": t.get("name"), "type": t.get("type")} for t in r["targets"][:8]]
    return {"id": o["id"], "name": o.get("name"), "type": o.get("type"),
            "path": " › ".join(p.get("name") or p.get("type") for p in o.get("path", [])[:-1]),
            "attributes": attrs, "references": refs, "children": o.get("childCount")}


def _creatable(puppet: Puppet, parent_id: str) -> list[str]:
    m = puppet("GET", "/menu", where="tree", target=parent_id)
    for it in m.get("items", []):
        if it.get("label") == "Add Capella Element":
            return [c["label"] for c in it.get("children") or [] if not c.get("sep") and c.get("enabled")]
    return []


def _diagram(puppet: Puppet, diagram: str | None) -> dict:
    if not diagram:
        return {"diagram": None, "note": "the user has no diagram open"}
    els = puppet("GET", "/elements", uid=diagram)
    seen, out = set(), []
    for e in els:
        sid = e.get("targetId")
        if not sid or sid in seen or e.get("kind") == "DEdge" and len(out) > 60:
            continue
        seen.add(sid)
        out.append({"id": sid, "name": e.get("name"), "type": e.get("targetType")})
    return {"diagram": diagram, "elements": out[:120]}


def _run_tool(puppet: Puppet, name: str, args: dict, diagram: str | None) -> Any:
    if name == "find_elements":
        return _find(puppet, args.get("query", ""), args.get("type"))
    if name == "get_element":
        return _get(puppet, args["id"])
    if name == "list_children":
        r = puppet("GET", "/tree", id=args["id"], limit=100)
        return {"id": args["id"], "total": r.get("total"),
                "children": [{"id": c["id"], "name": c.get("name"), "type": c.get("type"), "children": c.get("childCount")}
                             for c in r.get("items", []) if c.get("kind") == "object"]}
    if name == "what_can_i_create":
        return {"parent_id": args["parent_id"], "types": _creatable(puppet, args["parent_id"])}
    if name == "current_diagram":
        return _diagram(puppet, diagram)
    raise ValueError(f"unknown tool {name}")


# --------------------------------------------------------------------------------------------------- planning


def _check_plan(puppet: Puppet, plan: dict) -> list[str]:
    """What is wrong with the plan, as the model can fix it (empty: fine)."""
    problems: list[str] = []
    refs: set[str] = set()
    steps = plan.get("steps") or []
    if not steps:
        return ["the plan has no steps"]
    for i, s in enumerate(steps, 1):
        op = s.get("op")

        def known(x: str | None, what: str) -> bool:
            if not x:
                problems.append(f"step {i} ({op}): {what} is missing")
                return False
            if x.startswith("$"):
                if x[1:] not in refs:
                    problems.append(f"step {i}: {x} refers to no earlier create step with ref '{x[1:]}'")
                    return False
                return True
            try:
                puppet("GET", "/object", id=x)
                return True
            except Exception:  # noqa: BLE001 - any failure means: not an element id
                problems.append(f"step {i}: no element with id {x}; use find_elements to get real ids")
                return False

        if op == "create":
            if known(s.get("parent"), "parent") and not s["parent"].startswith("$"):
                allowed = _creatable(puppet, s["parent"])
                if s.get("type") not in allowed:
                    problems.append(f"step {i}: '{s.get('type')}' cannot be created under {s['parent']}; "
                                    f"allowed: {', '.join(allowed) or 'nothing'}")
            if not s.get("name"):
                problems.append(f"step {i}: a new element needs a name")
            if s.get("ref"):
                refs.add(s["ref"])
        elif op in ("rename", "set", "delete"):
            known(s.get("id"), "id")
            if op == "rename" and not s.get("name"):
                problems.append(f"step {i}: rename needs a name")
            if op == "set" and not s.get("feature"):
                problems.append(f"step {i}: set needs a feature")
        else:
            problems.append(f"step {i}: unknown op '{op}'")
    return problems


def _label(puppet: Puppet, plan: dict) -> None:
    """Add a readable line to each step ("Create System Function “X” under “Y”"), for the approval card."""
    names: dict[str, str] = {}

    def name(x: str | None) -> str:
        if not x:
            return "?"
        if x.startswith("$"):
            return f"“{names.get(x[1:], x)}” (new)"
        try:
            o = puppet("GET", "/object", id=x)
            return f"{o.get('type')} “{o.get('name')}”"
        except Exception:  # noqa: BLE001
            return x

    for s in plan.get("steps", []):
        op = s.get("op")
        if op == "create":
            if s.get("ref"):
                names[s["ref"]] = s.get("name", "")
            s["label"] = f"Create {s.get('type')} “{s.get('name')}” under {name(s.get('parent'))}"
        elif op == "rename":
            s["label"] = f"Rename {name(s.get('id'))} to “{s.get('name')}”"
        elif op == "set":
            s["label"] = f"Set {s.get('feature')} of {name(s.get('id'))} to “{s.get('value')}”"
        elif op == "delete":
            s["label"] = f"Delete {name(s.get('id'))}"


def plan(puppet: Puppet, request: str, history: list[dict], diagram: str | None, selection: str | None,
         model: str | None = None, phase: str = "understand", thinking: bool | None = None) -> dict:
    """One phase of the conversation. Returns {"kind": "confirm"|"plan"|"answer"|"error", ...}, trace and usage."""
    model, thinking = _choose(model, thinking)
    tools = _tools(phase)
    context = []
    if diagram:
        context.append(f"Open diagram: {diagram} (current_diagram lists its elements).")
    if selection:
        context.append(f"Selected element id: {selection}.")
    context.append(f"Current phase: {phase}.")
    messages = [{"role": "system", "content": SYSTEM + "\n" + " ".join(context)}]
    messages += [m for m in history if m.get("role") in ("user", "assistant") and m.get("content")]
    messages.append({"role": "user", "content": request})
    trace: list[dict] = []
    usage = {"prompt_tokens": 0, "completion_tokens": 0}
    t_start = time.time()
    nudged = False
    for turn in range(MAX_TURNS):
        try:
            msg, u, dt = _llm(messages, tools, model, thinking)
        except httpx.HTTPError as e:
            return {"kind": "error", "error": f"language model: {e}", "trace": trace, "usage": usage}
        for k in usage:
            usage[k] += u.get(k, 0)
        calls = msg.get("tool_calls") or []
        trace.append({"turn": turn + 1, "llm_s": round(dt, 2), "text": msg.get("content"),
                      "calls": [{"name": c["function"]["name"], "args": c["function"]["arguments"]} for c in calls]})
        if not calls and phase == "plan" and not nudged:
            # models that see earlier plans in the history like to write the revised plan as text: ask for the tool
            nudged = True
            trace[-1]["nudged"] = True
            messages.append({"role": "assistant", "content": msg.get("content") or ""})
            messages.append({"role": "user", "content": "Call propose_plan with the steps (do not write the plan as "
                                                        "text). If you need something from me first, ask it briefly."})
            continue
        if not calls:
            return {"kind": "answer", "text": msg.get("content") or "", "trace": trace, "usage": usage,
                    "seconds": round(time.time() - t_start, 1), "model": model, "thinking": thinking}
        messages.append({"role": "assistant", "content": msg.get("content") or "", "tool_calls": calls})
        for c in calls:
            name = c["function"]["name"]
            try:
                args = json.loads(c["function"]["arguments"] or "{}")
            except json.JSONDecodeError as e:
                result: Any = {"error": f"arguments are not valid JSON: {e}"}
                args = {}
            else:
                if name == "confirm_needs":
                    return {"kind": "confirm", "needs": {"understanding": args.get("understanding", ""),
                                                         "assumptions": args.get("assumptions") or [],
                                                         "questions": args.get("questions") or []},
                            "trace": trace, "usage": usage, "seconds": round(time.time() - t_start, 1),
                            "model": model, "thinking": thinking}
                if name not in [t["function"]["name"] for t in tools]:
                    result = {"error": f"{name} is not available in phase '{phase}'"}
                elif name == "propose_plan":
                    problems = _check_plan(puppet, args)
                    if not problems:
                        trace[-1]["plan_ok"] = True
                        _label(puppet, args)
                        return {"kind": "plan", "plan": args, "trace": trace, "usage": usage,
                                "seconds": round(time.time() - t_start, 1), "model": model, "thinking": thinking}
                    result = {"rejected": problems, "hint": "fix these and call propose_plan again"}
                    trace[-1].setdefault("plan_problems", []).extend(problems)
                else:
                    try:
                        result = _run_tool(puppet, name, args, diagram)
                    except Exception as e:  # noqa: BLE001 - reported to the model, which can try otherwise
                        result = {"error": str(e)[:300]}
            messages.append({"role": "tool", "tool_call_id": c.get("id", name), "name": name,
                             "content": json.dumps(result, ensure_ascii=False)[:6000]})
    return {"kind": "error", "error": f"no plan after {MAX_TURNS} turns", "trace": trace, "usage": usage,
            "model": model}


# ------------------------------------------------------------------------------------------- apply and verify


def apply(puppet: Puppet, steps: list[dict], client: str | None, user: str | None) -> dict:
    """Run an approved plan, step by step, as ordinary attributed operations. Stops at the first failure."""
    who = urllib.parse.quote(f"{urllib.parse.unquote(user or 'someone')} (assistant)")
    refs: dict[str, str] = {}
    results = []

    def resolve(x: str | None) -> str | None:
        return refs.get(x[1:], x) if x and x.startswith("$") else x

    for i, s in enumerate(steps, 1):
        op = s.get("op")
        try:
            if op == "create":
                parent = resolve(s["parent"])
                r = puppet("POST", "/menuRun", where="tree", target=parent, client_id=client, user=who,
                           content=json.dumps({"path": ["Add Capella Element", s["type"]]}).encode())
                if not r.get("created"):
                    raise RuntimeError(f"Capella created no {s['type']}")
                new = r["created"][0]
                if s.get("ref"):
                    refs[s["ref"]] = new
                if s.get("name"):
                    puppet("POST", "/set", client_id=client, user=who,
                           content=json.dumps({"id": new, "feature": "name", "value": s["name"], "force": True}).encode())
                results.append({"step": i, "ok": True, "id": new})
            elif op in ("rename", "set"):
                id_ = resolve(s["id"])
                feature = "name" if op == "rename" else s["feature"]
                value = s["name"] if op == "rename" else s.get("value")
                puppet("POST", "/set", client_id=client, user=who,
                       content=json.dumps({"id": id_, "feature": feature, "value": value, "force": True}).encode())
                results.append({"step": i, "ok": True, "id": id_})
            elif op == "delete":
                id_ = resolve(s["id"])
                r = puppet("POST", "/deleteElement", id=id_, client_id=client, user=who)
                if not r.get("executed"):
                    raise RuntimeError("Capella did not delete it")
                results.append({"step": i, "ok": True, "id": id_})
            else:
                raise ValueError(f"unknown op {op}")
        except Exception as e:  # noqa: BLE001 - reported per step
            results.append({"step": i, "ok": False, "error": str(e)[:300]})
            break
    return {"results": results, "refs": refs, "done": all(r["ok"] for r in results) and len(results) == len(steps)}


def verify(puppet: Puppet, request: str, steps: list[dict], applied: dict, model: str | None = None) -> dict:
    """Re-read what the steps touched and compare; then ask the model whether the request is fulfilled."""
    refs = applied.get("refs", {})
    checks = []
    for s, r in zip(steps, applied.get("results", [])):
        if not r.get("ok"):
            checks.append({"step": r["step"], "ok": False, "detail": r.get("error")})
            continue
        try:
            o = puppet("GET", "/object", id=r["id"]) if s.get("op") != "delete" else None
        except Exception:  # noqa: BLE001
            o = None
        if s.get("op") == "delete":
            try:
                puppet("GET", "/object", id=r["id"])
                checks.append({"step": r["step"], "ok": False, "detail": "still there"})
            except Exception:  # noqa: BLE001 - gone, as intended
                checks.append({"step": r["step"], "ok": True, "detail": "deleted"})
            continue
        if o is None:
            checks.append({"step": r["step"], "ok": False, "detail": "element not found"})
            continue
        ok, detail = True, f"{o.get('type')} “{o.get('name')}”"
        if s.get("op") == "create":
            parent = s["parent"]
            parent = refs.get(parent[1:], parent) if parent.startswith("$") else parent
            in_parent = any(p.get("id") == parent for p in o.get("path", []))
            ok = in_parent and (not s.get("name") or o.get("name") == s["name"])
            detail += "" if in_parent else " (not under the intended parent)"
        elif s.get("op") == "rename":
            ok = o.get("name") == s["name"]
        elif s.get("op") == "set":
            vals = {a["name"]: a.get("value") for a in o.get("attributes", [])}
            ok = str(vals.get(s["feature"])) == str(s.get("value"))
            detail += f": {s['feature']} = {vals.get(s['feature'])}"
        checks.append({"step": r["step"], "ok": ok, "detail": detail})
    verdict = None
    try:
        msg, _, _ = _llm([
            {"role": "system", "content": "You check modelling work. Answer in one or two short sentences, starting "
                                          "with 'Yes' or 'No'."},
            {"role": "user", "content": f"Request: {request}\nSteps: {json.dumps(steps, ensure_ascii=False)}\n"
                                        f"Checks after applying: {json.dumps(checks, ensure_ascii=False)}\n"
                                        "Does the model now do what was requested?"}], None, _choose(model, None)[0])
        verdict = (msg.get("content") or "").strip()
    except httpx.HTTPError as e:
        verdict = f"(no verdict: {e})"
    return {"checks": checks, "ok": all(c["ok"] for c in checks) and len(checks) == len(steps), "verdict": verdict}
