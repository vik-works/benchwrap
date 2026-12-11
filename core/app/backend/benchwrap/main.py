# SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
#
# SPDX-License-Identifier: Apache-2.0

"""Backend for the puppet UI.

Thin over the puppet for browsing (tree, object, diagrams, svg, hit-test map), thick where the puppet should not be:
ELK runs here (warm elkjs process, graph built 1:1 from the puppet's notation dump). Later: pool routing.

run: uv run uvicorn benchwrap.main:app --port 8000
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import sys
import tempfile
import threading
import time
import urllib.parse
import warnings
from typing import Any

import httpx
from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse

warnings.filterwarnings("ignore")
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts"))
import elk_layout  # noqa: E402  (the same builder the round-trip test scripts use)

from .historian import Historian  # noqa: E402
from . import adapters, agent, download, gitundo, importers, persist, requestlog, scenario_dsl, workflow  # noqa: E402
from benchwrap_jobs import intake  # noqa: E402  (core/jobs, on sys.path by benchwrap/__init__.py)
from benchwrap_jobs.runner import JobLimits  # noqa: E402
from .adapters.base import NOT_HANDLED, Adapter, http_error, no_route  # noqa: E402
from .router import affected_edges, router, router_input, subtree  # noqa: E402

PUPPET = os.environ.get("PUPPET_URL", "http://localhost:8642")
# host path of the model's git working tree (the directory mounted into the puppet container); M4 history lives there
MODEL_DIR = os.environ.get("PUPPET_MODEL_DIR", "/tmp/claude-1000/pm-app/IFE")
# display name of the modelling tool BenchWrap wraps: from the puppet's /capabilities; BENCHWRAP_TOOL overrides it
TOOL_OVERRIDE = os.environ.get("BENCHWRAP_TOOL") or None

# A public sandbox (the lobby's demo, core/lobby): anonymous visitors from the internet. Refuses what a hostile visitor
# could abuse (the language model, git remote and branch operations, reads outside the model's images, global undo),
# caps request sizes, hides internal addresses. Editing, diagrams, per-user undo, local save, presence and locks stay.
# BenchWrap's version (VERSION; X.Y.Z-dev+<commit> between releases; a deployed tree reads its BUILD file)
try:
    import version as _version  # core/scripts/version.py (core/scripts is on sys.path above)
    APP_VERSION = _version.build()
except Exception:  # noqa: BLE001 - a version must never stop the backend
    APP_VERSION = "dev"
PUBLIC = os.environ.get("BENCHWRAP_PUBLIC", "").strip().lower() in ("1", "true", "yes", "on")
MAX_FIELD = int(os.environ.get("BENCHWRAP_MAX_FIELD", "10000"))  # public: longest string in a body / query (chars)
MAX_BODY = int(os.environ.get("BENCHWRAP_MAX_BODY", "262144"))  # public: largest request body (bytes)
MAX_USER = 400  # public: X-User / X-Client-Id header length (percent-encoded)
# The assistant in the public sandbox: off unless switched on here (the deployment then points AGENT_BASE_URL at an
# allowlisting gateway and the lobby limits calls per visitor). Either way it is offered only while its language
# model answers (agent.available), and visitors cannot pick another model or thinking setting.
PUBLIC_AGENT = os.environ.get("BENCHWRAP_PUBLIC_AGENT", "").strip().lower() in ("1", "true", "yes", "on")
ASSISTANT = not PUBLIC or PUBLIC_AGENT
# Start without a model (the puppet's workspace may be empty): nothing is opened until someone switches to a model or
# an importer makes one (BENCHWRAP_IMPORTERS, importers.py). Routes that need a model answer 409 until then.
EMPTY = os.environ.get("BENCHWRAP_EMPTY", "").strip().lower() in ("1", "true", "yes", "on")
# "Download model" (GET /api/model/download): the open model's project as a zip. Off unless switched on.
DOWNLOAD = os.environ.get("BENCHWRAP_DOWNLOAD", "").strip().lower() in ("1", "true", "yes", "on")
DOWNLOAD_MAX = int(os.environ.get("BENCHWRAP_DOWNLOAD_MAX", str(200 * 1024 * 1024)))  # bytes, uncompressed

app = FastAPI(title="BenchWrap backend", **({"docs_url": None, "redoc_url": None, "openapi_url": None} if PUBLIC else {}))
# No keep-alive to the puppet: its HTTP server (the JDK's) writes a response in two small writes without TCP_NODELAY,
# so on a reused connection the second waits for the client's delayed ACK, ~40 ms per request (measured on Linux:
# 40 ms with keep-alive, under 1 ms with a new connection per request; the importer's 67 diagrams took 98 s instead of
# 31 s). A localhost connection costs far less than that.
client = httpx.Client(base_url=PUPPET, timeout=120, limits=httpx.Limits(max_keepalive_connections=0))

# The tool-specific half (adapters/): chosen from the puppet's /capabilities, at startup or, if the puppet is not up
# yet, on the first request that needs it.
_adapter: Adapter | None = None
_adapter_lock = threading.Lock()
_opened = False


def tool() -> Adapter:
    """The adapter for the puppet (selected once; raises httpx.HTTPError while the puppet is unreachable)."""
    global _adapter
    if _adapter is None:
        with _adapter_lock:
            if _adapter is None:
                _adapter = adapters.select(client)
                print(f"puppet at {PUPPET}: {_adapter.tool} ({_adapter.tool_name} {_adapter.tool_version or ''})"
                      f"{' [capabilities: fallback]' if _adapter.caps.get('fallback') or _adapter.caps.get('probed') else ''}")
    return _adapter


# The session's open model. The backend serves one model at a time (every route injects its handle); switching
# (/api/model/open) changes it for everyone on this backend, like a shared workbench: the puppet keeps the previous
# model open (sessions are per model there), so switching back is instant and nothing unsaved is lost. Not persisted:
# a restart opens PUPPET_MODEL again.
_current_model: str | None = None
# Models an importer made: handle -> {"dir": host directory of the project, "container": the puppet's path of it,
# "synced": the puppet's copy is on another host (PUPPET_IMPORT_SYNC), the host directory is a staging copy}
_imported: dict[str, dict] = {}


def model() -> str:
    """The model handle: the one switched to, else PUPPET_MODEL (PUPPET_AIRD still honoured), else the adapter's
    default; "" while a backend started empty (BENCHWRAP_EMPTY) has no model yet."""
    if _current_model:
        return _current_model
    if EMPTY:
        return ""
    return os.environ.get("PUPPET_MODEL") or os.environ.get("PUPPET_AIRD") or tool().default_model


def project() -> str:
    if model() in _imported:
        return _imported[model()]["container"]
    return os.environ.get("PUPPET_PROJECT") or tool().default_project


def model_dir() -> Path | None:
    """The host directory of the open model's project (where its files are saved), if this backend has it."""
    m = model()
    if not m:
        return None
    if m in _imported:
        return _imported[m]["dir"]
    d = Path(MODEL_DIR)
    rel = PurePosixPath(m.lstrip("/")).parts[1:]
    return d if rel and (d.joinpath(*rel)).is_file() else None


def tool_name() -> str:
    if TOOL_OVERRIDE:
        return TOOL_OVERRIDE
    return _adapter.tool_name if _adapter else "puppet"


def _headers(client_id: str | None, user: str | None) -> dict:
    headers = {"X-Puppet-Client": client_id} if client_id else {}
    if user:
        headers["X-Puppet-User"] = user  # already percent-encoded by the browser (HTTP headers are latin-1)
    return headers


def puppet(method: str, route: str, *, content: bytes | None = None, raw: bool = False, client_id: str | None = None,
           user: str | None = None, timeout: float | None = None, **params):
    if not model():
        raise HTTPException(409, "no model is open")
    ad = tool()
    full = {**ad.handle_params(model()), **params}
    r = ad.send(client, method, route, full, content, _headers(client_id, user), timeout)
    if no_route(r):
        out = ad.fallback(puppet, method, route, params, content, client_id, user)
        if out is not NOT_HANDLED:
            return out
    if r.status_code >= 400:
        raise http_error(r)
    return r if raw else ad.normalize(route, params, r.json(), puppet)


def ensure_open() -> bool:
    """Select the adapter and open the model (import its project first if the puppet does not know it)."""
    global _opened
    try:
        ad = tool()
        if not model():  # started empty: nothing to open yet (or, resumed, the model an importer made in it)
            restore_session()
            _opened = True
            return True
        ad.ensure_open(client, model(), project())
        _opened = True
        return True
    except httpx.HTTPError as e:  # puppet not up yet: the UI shows the status; retried in the background
        print("puppet not reachable at startup:", e)
        return False


async def open_when_up() -> None:
    while not await asyncio.to_thread(ensure_open):
        await asyncio.sleep(3)


#: puppet features the public sandbox does not offer (their routes are refused): importing git branches
PUBLIC_OFF_FEATURES = {"import"}


@app.get("/api/status")
def status():
    try:
        health = client.get("/health").json()
        ad = tool()
        if ad.caps.get("probed"):  # a puppet without /capabilities: re-probe, it may have grown routes since
            caps = adapters.capabilities(client)
            if caps.get("probed"):
                ad.features = set(caps.get("features") or ad.features)
            else:
                reselect(reopen=False)
                ad = tool()
        models = client.get("/models").json()
    except httpx.HTTPError as e:
        return {"puppet": "" if PUBLIC else PUPPET, "tool": tool_name(), "ok": False, "public": PUBLIC,
                "error": "the modelling tool is not reachable" if PUBLIC else str(e)}
    if EMPTY and not _restore_done.is_set():
        return {"puppet": "" if PUBLIC else PUPPET, "tool": tool_name(), "ok": False, "public": PUBLIC,
                "error": "opening the session's model again"}
    m = model() or None
    caps = ad.capabilities()
    if PUBLIC:
        caps["features"] = [f for f in caps["features"] if f not in PUBLIC_OFF_FEATURES]
    return {"puppet": "" if PUBLIC else PUPPET, "tool": tool_name(), "ok": True, "mode": health.get("mode"), "model": m,
            "models": models, "capabilities": caps, "public": PUBLIC, "version": APP_VERSION,
            "assistant": {"enabled": ASSISTANT, "available": ASSISTANT and agent.available()}, "feed": "missing" if feed.get("missing") else
            ("ok" if feed.get("ok") else "down"), "importers": bool(importers.available(ad.tool)),
            "download": DOWNLOAD and bool(m), "share": LOBBY_SHARE and bool(m)}


@app.get("/api/treeFilters")
def tree_filters():
    """The tool's model explorer filters (user-facing ones), with their defaults (feature "treeFilters")."""
    return puppet("GET", "/treeFilters")


def _filters(filters: str | None) -> dict:
    # absent = the tool's defaults; present (even empty) = exactly these active filter ids
    return {} if filters is None else {"filters": filters}


@app.get("/api/tree")
def tree(id: str | None = None, offset: int = 0, limit: int = 200, filters: str | None = None,
         external: str | None = None):
    """A tree level. At the root, ``external`` (csv of resource URIs, feature "resources") adds the roots of those
    resources (imported models, profiles, libraries) after the model's own root."""
    if not model():
        return {"parent": id, "offset": offset, "total": 0, "items": []}
    params = {"offset": offset, "limit": min(limit, 1000) if PUBLIC else limit, **_filters(filters)}
    if id:
        params["id"] = id
    elif external:
        params["external"] = external
    return puppet("GET", "/tree", **params)


# ---------------------------------------------------------------- model federation (feature "resources")

@app.get("/api/resources")
def resources():
    """The files the open model is made of: model, fragments, imports, profiles, libraries, diagram files."""
    return tool().resources(puppet)


@app.get("/api/models")
def models():
    """The root models of the projects in the puppet's workspace (fragments left out), the open one marked."""
    m = model()
    return {"model": m, "models": [{**x, "current": x["model"] == m} for x in tool().root_models(client)]}


_switch_lock = threading.Lock()


@app.post("/api/model/open")
def open_model(body: dict):
    """Switch this backend (all its users) to another root model of the workspace. The previous model stays open in
    the puppet; with history on, it is saved first, so its last changes are in its files (and the next commit)."""
    return switch_model(body.get("model"))


def switch_model(target: str | None) -> dict:
    global _current_model
    ad = tool()
    known = {x["model"]: x for x in ad.root_models(client)}
    if target not in known:
        raise HTTPException(404, f"no root model {target!r} in the workspace")
    with _switch_lock:
        old = model()
        if target == old:
            return {"model": old, "switched": False}
        if historian.enabled and old:
            r = ad.send(client, "POST", "/save", ad.handle_params(old), None, {})
            if r.status_code >= 400:
                raise http_error(r)
        r = ad.send(client, "POST", "/open", ad.handle_params(target), None, {}, 300)
        if r.status_code >= 400:
            raise http_error(r)
        _current_model = target
        ad.model_switched(target)
        _diagram_names.clear()
        for k in list(locks):  # leases are on elements of the old model
            locks.pop(k, None)
        # the history follows the model: an imported project has its own working tree (none when it lives elsewhere)
        imp = _imported.get(target)
        historian.retarget(MODEL_DIR if imp is None else (None if imp["synced"] else imp["dir"]))
        tag_original()
    broadcast_locks()
    broadcast({"type": "model", "model": target, "previous": old or None})
    broadcast({"type": "reset"})
    if _share.get("shared") and _share.get("model") != target:  # a card shows the model it was switched on for
        _share.clear()
        _share["shared"] = False
    if _imported or EMPTY:
        save_session()
    return {"model": target, "previous": old or None, "switched": True, "open": r.json()}


@app.get("/api/object/{id}")
def obj(id: str, filters: str | None = None):
    return puppet("GET", "/object", id=id, **_filters(filters))


@app.get("/api/browse/{id}")
def browse(id: str):
    """Capella's Semantic Browser for an element: referencing / current / referenced, by Capella category."""
    return puppet("GET", "/browse", id=id)


@app.get("/api/diagrams")
def diagrams():
    """Every representation: diagrams, and tables (``diagram: false``, feature "tables": Sirius tables)."""
    if not model():
        return []
    return puppet("GET", "/diagrams")


@app.get("/api/diagram/{uid}/svg")
def svg(uid: str):
    r = puppet("GET", "/svg", raw=True, uid=uid)
    return Response(r.content, media_type="image/svg+xml",
                    headers={"X-Puppet-Ms": r.headers.get("X-Puppet-Total-Ms", "")})


@app.get("/api/icon/{key}")
def icon(key: str):
    r = client.get("/icon", params={"key": key})
    if r.status_code >= 400:
        raise HTTPException(404, "unknown icon")
    return Response(r.content, media_type="image/png",
                    headers={"Cache-Control": "public, max-age=31536000, immutable"})


PUBLIC_FILE_TYPES = {".png", ".jpg", ".jpeg", ".gif", ".bmp", ".svg", ".webp", ".ico"}


def check_public_file(path: str) -> None:
    """Public sandbox: only an image of a project the backend lists (one of its root models), no way out of it."""
    p = PurePosixPath(path.lstrip("/"))
    if (not path or "\\" in path or "\x00" in path or ".." in p.parts or p.suffix.lower() not in PUBLIC_FILE_TYPES
            or len(p.parts) < 2):
        raise HTTPException(403, "public sandbox: only images of the model's own project")
    projects = {PurePosixPath(model().lstrip("/")).parts[0]}
    try:
        projects |= {x["project"] for x in tool().root_models(client) if x.get("project")}
    except Exception:
        pass
    if p.parts[0] not in projects:
        raise HTTPException(403, "public sandbox: only images of the model's own project")


@app.get("/api/file")
def project_file(path: str):
    """Images referenced from rich-text descriptions (workspace-relative paths)."""
    if PUBLIC:
        check_public_file(path)
    r = puppet("GET", "/file", raw=True, path=path)
    return Response(r.content, media_type=r.headers.get("content-type", "application/octet-stream"),
                    headers={"Cache-Control": "public, max-age=300"})


@app.get("/api/diagram/{uid}/map")
def svgmap(uid: str):
    return puppet("GET", "/svgmap", uid=uid)


@app.get("/api/diagram/{uid}/edgeLabels")
def edge_labels(uid: str):
    """Where each edge's labels are drawn (absolute diagram coordinates, from the puppet's /notation), so a selected
    edge can show its label too. Empty for a puppet without /notation."""
    try:
        n = puppet("GET", "/notation", uid=uid)
    except HTTPException:
        return []
    edges = {e.get("uid") for e in n.get("edges", [])}
    return [{"owner": l["owner"], "abs": l["abs"]} for l in n.get("labels", [])
            if l.get("owner") in edges and l.get("abs") and l.get("visible") is not False]


@app.get("/api/diagram/{uid}/scenario")
def scenario(uid: str):
    """A scenario diagram as a step outline (read only): Capella's ordered semantic lists, not the picture."""
    return puppet("GET", "/scenario", uid=uid)


@app.get("/api/diagram/{uid}/scenario/text")
def scenario_text(uid: str, pins: str = "auto"):
    """The scenario as scenario text (scenario_dsl.py): names, pinned with @id only where a name is ambiguous."""
    try:
        ex = scenario_dsl.export(scenario_dsl.PuppetModel(puppet), uid,
                                 pins if pins in ("auto", "all", "none") else "auto")
    except scenario_dsl.ModelUnavailable as e:
        raise HTTPException(503, str(e)) from e
    return {"text": ex["text"], "notes": ex["diagnostics"]}


@app.post("/api/scenario/check")
def scenario_check(body: dict):
    """Scenario text checked against the model, read only: the resolution table (resolved / to create / errors)
    and, when it has no errors, the puppet operations it compiles to."""
    try:
        sc, rep = scenario_dsl.check(str(body.get("text") or ""), scenario_dsl.PuppetModel(puppet))
    except scenario_dsl.ModelUnavailable as e:
        raise HTTPException(503, str(e)) from e
    out = rep.as_dict()
    if rep.ok:
        out["compiled"] = scenario_dsl.compile(sc, rep)
    return out


# Scenarios built in one go (/api/scenario/build): per user, the change-feed seq range of each, newest last, with the
# time the puppet gave the range's last change. /api/undo takes the whole range back when the user's latest change is
# in it (the puppet's /undoMine from/to), so one undo removes the scenario, not its last message. Kept across a
# restart of the backend (persist.py, with the workflows); the puppet's seqs start again at 0 when it restarts, so a
# range is used only while the puppet still has its last change with that time (else it is dropped, never undone).
undo_groups: dict[str, list[list]] = {}  # owner -> [[from, to, time of change 'to' or None], ...]


def save_state() -> None:
    """The workflows and the undo groups to the state file (persist.py), after each change of either."""
    persist.save({"version": 1, "workflows": workflow.dump(), "undo_groups": undo_groups}, MODEL_DIR)


def load_state() -> None:
    d = persist.load(MODEL_DIR)
    n = workflow.restore(d.get("workflows"))
    undo_groups.clear()
    for owner, gs in (d.get("undo_groups") or {}).items():
        ok = [[int(g[0]), int(g[1]), g[2] if len(g) > 2 else None] for g in gs or []
              if isinstance(g, list) and len(g) >= 2 and all(isinstance(x, int) for x in g[:2])]
        if ok:
            undo_groups[str(owner)] = ok
    if n or undo_groups:
        print(f"state: {n} workflow(s), undo groups of {len(undo_groups)} user(s) from {persist.state_dir(MODEL_DIR)}")


def _change_time(seq: int) -> tuple[int, int | None, bool]:
    """(the feed's latest seq, the time of change seq, whether the puppet still has that change)."""
    d = puppet("GET", "/changes", since=max(seq - 1, 0), timeoutMs=1)
    e = next((e for e in d.get("entries") or [] if e.get("seq") == seq), None)
    return int(d.get("seq") or 0), (e or {}).get("time"), e is not None


def group_valid(g: list) -> bool:
    """Is this undo group still the range it was (the puppet not restarted since, its seqs not reused)?"""
    latest, t, there = _change_time(int(g[1]))
    if latest < g[1]:
        return False  # the feed is behind the range: the puppet restarted
    if g[2] is None:  # recorded without a time (a feed without entry times): the seqs are all there is
        return True
    return there and t == g[2]


load_state()


def _owner(user: str | None) -> str:
    """Whose a change is for undo (as the puppet decides it): the user, the assistant's marker dropped."""
    u = urllib.parse.unquote(user or "")
    return u[: -len(" (assistant)")] if u.endswith(" (assistant)") else u


def _feed_seq() -> int:
    """The latest change-feed seq, at once (a 'since' ahead of the puppet answers without waiting)."""
    return int(puppet("GET", "/changes", since=10**15, timeoutMs=1).get("seq") or 0)


def build_scenario(text: str, client: str | None, user: str | None) -> dict:
    """Scenario text -> a new scenario with its diagram, then exported again and compared with the text. Raises 422
    (with the resolution table) when the text does not validate or compile; a failed step is reported in the answer
    (ok false) with what was built so far, which one undo removes."""
    sc, rep = scenario_dsl.check(text, scenario_dsl.PuppetModel(puppet))
    if not rep.ok:
        raise HTTPException(422, {"error": "the scenario text does not validate", "table": rep.table(),
                                  "errors": [i.as_dict() for i in rep.errors]})
    compiled = scenario_dsl.compile(sc, rep, agent.SCENARIO_MAX_EVENTS, agent.SCENARIO_MAX_CREATES)
    if not compiled["ok"]:
        raise HTTPException(422, {"error": "the scenario cannot be built", "errors": compiled["errors"]})
    ids = [x for x in [rep.capability] + [v.get("element") for v in rep.lifelines.values()]
           if isinstance(x, str) and not x.startswith("$")]
    refused = _locked_by_other(ids, client)
    if refused:
        raise HTTPException(423, json.loads(refused.body))
    ad = tool()

    def call(method: str, route: str, body: dict | None = None, **params: Any) -> Any:
        return puppet(method, route, content=json.dumps(body).encode() if body is not None else None,
                      client_id=client, user=user, **params)

    def create(parent: str, type: str, name: str) -> str:
        new, named = ad.create(puppet, parent, type, name, client, user)
        if name and not named:
            call("POST", "/set", {"id": new, "feature": "name", "value": name, "force": True})
        return new

    t0 = time.perf_counter()
    seq0 = _feed_seq()
    gid = historian.open_group(_owner(user), seq0 + 1)  # its saves carry the group: undone as one from the history too
    out: dict[str, Any] = {"ok": False}
    try:
        out.update(scenario_dsl.build(compiled, call, create), ok=True)
    except scenario_dsl.BuildError as e:
        out.update(error=str(e), results=e.results, uid=e.uid, scenario=e.scenario)
    finally:
        seq1 = _feed_seq()
        historian.close_group(gid, seq1)
        if seq1 > seq0 and user:
            undo_groups.setdefault(_owner(user), []).append([seq0 + 1, seq1, _change_time(seq1)[1]])
            del undo_groups[_owner(user)][:-20]
            save_state()
        out["group"] = {"from": seq0 + 1, "to": seq1, "changes": seq1 - seq0}
    out["ms"] = round((time.perf_counter() - t0) * 1000)
    out["steps"] = len(compiled["steps"])
    if out.get("ok"):
        out["verified"] = scenario_dsl.verify(scenario_dsl.PuppetModel(puppet), out["uid"], text)
    return out


@app.post("/api/scenario/build")
def scenario_build(body: dict, x_client_id: str | None = Header(None), x_user: str | None = Header(None)):
    """Scenario text {text} (or {dsl}) built as a new scenario with its diagram: the compiled steps (model elements
    and relations it needs, the scenario, lifelines, every event through Capella's own sequence tools) run in order
    as the user, then the scenario is exported again and compared with the text ({verified: {ok, diffs}}). One
    /api/undo takes all of it back. Answer {ok, uid, scenario, refs, results, group: {from, to, changes}, verified}."""
    text = str(body.get("text") or body.get("dsl") or "")
    try:
        return build_scenario(text, x_client_id, x_user)
    except scenario_dsl.ModelUnavailable as e:
        raise HTTPException(503, str(e)) from e


@app.post("/api/diagram/{uid}/elk")
def elk(uid: str, x_client_id: str | None = Header(None), x_user: str | None = Header(None)):
    t0 = time.perf_counter()
    notation = puppet("GET", "/notation", uid=uid)
    t1 = time.perf_counter()
    graph = elk_layout.build(notation, **tool().elk_options())
    try:
        out = elk_layout.layout(graph)
    except RuntimeError as e:  # ELK rejected the graph (e.g. a scenario diagram); its process keeps running
        raise HTTPException(422, str(e)) from e
    layout = elk_layout.to_layout(out)
    rerouted = keep_pinned(notation, layout)
    t2 = time.perf_counter()
    applied = puppet("POST", "/layout", uid=uid, content=json.dumps(layout).encode(), client_id=x_client_id,
                     user=x_user)
    t3 = time.perf_counter()
    applied.pop("applied", None)
    return {**applied, "pinnedKept": rerouted, "timings": {"notationMs": round((t1 - t0) * 1000),
                                                           "elkMs": round((t2 - t1) * 1000),
                                                           "applyMs": round((t3 - t2) * 1000)}}


def keep_pinned(notation: dict, layout: dict) -> dict | None:
    """ELK lays out the whole diagram; what people pinned stays exactly where it is. Rules:
    - a box that contains a pinned box stays too (otherwise the pinned one would end up outside its frame);
    - inside a box that keeps any child, all children stay (ELK's arrangement would collide with the kept ones), so
      ELK only rearranges subtrees that are entirely unpinned (moved along with their kept container);
    - a kept box keeps its ports where they are;
    - unpinned top-level boxes take ELK's place, pushed clear of kept ones.
    Edges touching kept boxes are re-routed around the final boxes with libavoid instead of keeping ELK's routes."""
    by = {n["uid"]: n for n in notation["nodes"]}
    boxes_only = [n for n in notation["nodes"] if not n.get("border")]
    pinned = {n["uid"] for n in boxes_only if n.get("pinned")}
    if not pinned:
        return None
    children: dict[str | None, list[str]] = {}
    for n in boxes_only:
        children.setdefault(n.get("parent"), []).append(n["uid"])
    kept = set(pinned)
    for u in pinned:
        kept.update(ancestors(by, u))
    changed = True
    while changed:  # children of a container that keeps some child all stay
        changed = False
        for c in list(kept):
            kids = children.get(c, [])
            if any(k in kept for k in kids):
                for k in kids:
                    if k not in kept:
                        kept.add(k)
                        changed = True
    nodes = layout["nodes"]

    def nearest_kept(u: str) -> str | None:
        for a in [u, *ancestors(by, u)]:
            if a in kept:
                return a
        return None

    delta = {u: (by[u]["abs"][0] - nodes[u]["x"], by[u]["abs"][1] - nodes[u]["y"]) for u in kept if u in nodes}
    for u in list(nodes):
        if u not in by:
            continue
        n = by[u]
        if u in kept or (n.get("border") and n.get("parent") in kept):
            a = n["abs"]
            nodes[u] = {"x": round(a[0]), "y": round(a[1])} | ({} if n.get("border") else {"w": round(a[2]), "h": round(a[3])})
            continue
        k = nearest_kept(u)
        if k and k in delta:  # unpinned content of a kept box: ELK's arrangement, moved along with the box
            nodes[u]["x"] = round(nodes[u]["x"] + delta[k][0])
            nodes[u]["y"] = round(nodes[u]["y"] + delta[k][1])
    # top level: unpinned boxes go where ELK put them, but not on top of kept ones
    placed = [[*by[u]["abs"]] for u in children.get(None, []) if u in kept]
    for u in children.get(None, []):
        if u in kept or u not in nodes:
            continue
        r = nodes[u]
        x, y, w, h = r["x"], r["y"], r.get("w", by[u]["abs"][2]), r.get("h", by[u]["abs"][3])
        y0 = y
        for _ in range(50):
            hit = next((b for b in placed if x < b[0] + b[2] + 20 and b[0] < x + w + 20 and y < b[1] + b[3] + 20 and b[1] < y + h + 20), None)
            if not hit:
                break
            y = hit[1] + hit[3] + 20
        if y != y0:
            for v in subtree(notation, {u}):
                if v in nodes:
                    nodes[v]["y"] = round(nodes[v]["y"] + (y - y0))
        placed.append([x, y, w, h])
    for lid in list(layout["labels"]):
        owner = lid.split(":")[0]
        k = nearest_kept(owner) if owner in by else None
        if k and k in delta:
            layout["labels"][lid] = {"x": layout["labels"][lid]["x"] + round(delta[k][0]),
                                     "y": layout["labels"][lid]["y"] + round(delta[k][1])}
    boxes = {u: [n["x"], n["y"], n.get("w", by[u]["abs"][2]), n.get("h", by[u]["abs"][3])] for u, n in nodes.items()
             if u in by}
    ids = affected_edges(notation, kept)
    if ids:
        routed = router.route({**router_input(notation, boxes), "only": ids})
        for eid, e in routed["edges"].items():
            layout["edges"][eid] = e
            for lid in [k for k in layout["labels"] if k.startswith(eid + ":")]:
                del layout["labels"][lid]  # ELK placed it for its own route: leave the label where GMF puts it
    moved = sum(1 for u in nodes if u in by and u not in kept and not by[u].get("border"))
    return {"pinned": len(pinned), "kept": len(kept), "moved": moved, "rerouted": len(ids)}


def ancestors(by: dict, uid: str) -> list[str]:
    out, p = [], by[uid].get("parent")
    while p and p in by:
        out.append(p)
        p = by[p].get("parent")
    return out


# ---------------------------------------------------------------- palette & diagram editing
# The puppet runs Sirius' own tools (preconditions, Capella's creation rules, its dialogs); the browser only says
# which tool, where. Everything goes through the same queue, change feed and historian as property edits.

@app.get("/api/diagram/{uid}/palette")
def palette(uid: str):
    return puppet("GET", "/palette", uid=uid)


@app.get("/api/diagram/{uid}/targets")
def tool_targets(uid: str, tool: str, source: str | None = None):
    return puppet("GET", "/toolTargets", uid=uid, tool=tool, **({"source": source} if source else {}))


def _locked_by_other(ids: list[str | None], client: str | None) -> JSONResponse | None:
    for i in ids:
        other = holder(i, client) if i else None
        if other:
            return JSONResponse({"error": "locked", "holder": {k: v for k, v in other.items() if k != "expires"}},
                                status_code=423)
    return None


@app.post("/api/diagram/{uid}/tool")
def run_tool(uid: str, body: dict, x_client_id: str | None = Header(None), x_user: str | None = Header(None)):
    """Run a palette tool: {tool, container?|source+target?|element?, x?, y? (absolute diagram coords), name?,
    show?/hide? (answers for Capella's transfer dialog), pick? (ids to choose in a selection dialog), after?, cover?
    (scenarios: the event a new message or fragment follows, the instance roles a fragment covers)}."""
    params = {k: v for k, v in body.items() if k in ("tool", "container", "source", "target", "element", "x", "y",
                                                     "name", "after") and v is not None}
    for k in ("show", "hide", "pick", "cover"):
        if body.get(k):
            params[k] = ",".join(body[k])
    r = puppet("POST", "/tool", uid=uid, client_id=x_client_id, user=x_user, **params)
    if r.get("executed") and not r.get("sequence"):  # scenarios: vertical order is meaning, nothing to route
        r["route"] = auto_route(uid, {a["uid"] for a in r.get("added", [])} | set((r.get("place") or {}).get("shifted", [])),
                                x_client_id, x_user)
    return r


@app.post("/api/diagram/{uid}/move")
def move(uid: str, body: dict, x_client_id: str | None = Header(None), x_user: str | None = Header(None)):
    r = puppet("POST", "/move", uid=uid, content=json.dumps(body).encode(), client_id=x_client_id, user=x_user)
    r["route"] = auto_route(uid, set(body.get("nodes", {})) | set(r.get("shifted", [])), x_client_id, x_user)
    return r


def auto_route(uid: str, touched: set[str], client: str | None, user: str | None) -> dict | None:
    """After a gesture: re-route the edges attached to what it touched (libavoid, around the boxes as they are now).
    A separate puppet request, marked auxiliary: undone together with the gesture, never on its own."""
    if not touched:
        return None
    try:
        t0 = time.perf_counter()
        notation = puppet("GET", "/notation", uid=uid)
        # placing a box can grow its containers, which moves their ports: re-route those edges too
        by = {n["uid"]: n for n in notation["nodes"]}
        hosts = {a for u in touched if u in by for a in ancestors(by, u)}
        ports = {n["uid"] for n in notation["nodes"] if n.get("border") and n.get("parent") in hosts}
        ids = affected_edges(notation, touched | ports)
        if not ids:
            return {"edges": 0}
        routed = router.route({**router_input(notation), "only": ids})
        if not routed["edges"]:
            return {"edges": 0}
        puppet("POST", "/autoRoute", uid=uid, content=json.dumps({"edges": routed["edges"]}).encode(),
               client_id=client, user=user)
        return {"edges": len(routed["edges"]), "routerMs": routed["ms"], "ms": round((time.perf_counter() - t0) * 1000)}
    except Exception as ex:  # routing is a nicety: never fail the gesture over it
        return {"error": str(ex)}


@app.post("/api/diagram/{uid}/route")
def route_all(uid: str, x_client_id: str | None = Header(None), x_user: str | None = Header(None)):
    """Explicit: re-route every edge of the diagram around the boxes as they are (one undoable operation)."""
    t0 = time.perf_counter()
    notation = puppet("GET", "/notation", uid=uid)
    routed = router.route(router_input(notation))
    r = puppet("POST", "/route", uid=uid, content=json.dumps({"edges": routed["edges"]}).encode(),
               client_id=x_client_id, user=x_user)
    return {"edges": len(routed["edges"]), "routerMs": routed["ms"], "ms": round((time.perf_counter() - t0) * 1000),
            "unknown": r.get("unknown")}


@app.get("/api/diagram/{uid}/dropTargets")
def drop_targets(uid: str, element: str | None = None, id: str | None = None):
    return puppet("GET", "/dropTargets", uid=uid, **({"element": element} if element else {"id": id}))


@app.post("/api/diagram/{uid}/drop")
def drop(uid: str, body: dict, x_client_id: str | None = Header(None), x_user: str | None = Header(None)):
    """Drop a view (moved into another container: re-allocation) or a model element from the tree onto the diagram,
    with Capella's drop tools; the dropped view lands at x, y and is pinned there."""
    params = {k: body[k] for k in ("element", "id", "target", "x", "y") if body.get(k) is not None}
    params.setdefault("target", "")
    r = puppet("POST", "/drop", uid=uid, client_id=x_client_id, user=x_user, **params)
    if r.get("executed"):
        touched = {a["uid"] for a in r.get("added", [])} | ({r["placed"]} if r.get("placed") else set()) \
            | set((r.get("place") or {}).get("shifted", []))
        r["route"] = auto_route(uid, touched, x_client_id, x_user)
    return r


@app.get("/api/diagram/{uid}/reconnectTargets")
def reconnect_targets(uid: str, edge: str, end: str):
    return puppet("GET", "/reconnectTargets", uid=uid, edge=edge, end=end)


@app.post("/api/diagram/{uid}/reconnect")
def reconnect(uid: str, body: dict, x_client_id: str | None = Header(None), x_user: str | None = Header(None)):
    r = puppet("POST", "/reconnect", uid=uid, edge=body["edge"], end=body["end"], to=body["to"], client_id=x_client_id,
               user=x_user)
    if r.get("executed"):
        touched = {a["uid"] for a in r.get("added", [])} or {body["edge"]}
        r["route"] = auto_route(uid, touched, x_client_id, x_user)
    return r


@app.post("/api/diagram/{uid}/pin")
def pin(uid: str, body: dict, x_client_id: str | None = Header(None), x_user: str | None = Header(None)):
    return puppet("POST", "/pin", uid=uid, elements=",".join(body["elements"]),
                  pinned="false" if body.get("pinned") is False else "true", client_id=x_client_id, user=x_user)


@app.post("/api/diagram/{uid}/rename")
def rename_on_diagram(uid: str, body: dict, x_client_id: str | None = Header(None), x_user: str | None = Header(None)):
    """F2 on the diagram: the mapping's direct-edit tool. Respects property-editor locks on the element."""
    refused = _locked_by_other([body.get("targetId")], x_client_id)
    if refused:
        return refused
    return puppet("POST", "/directEdit", uid=uid, element=body["element"], text=body["text"], client_id=x_client_id,
                  user=x_user)


@app.post("/api/diagram/{uid}/delete")
def delete_element(uid: str, body: dict, x_client_id: str | None = Header(None), x_user: str | None = Header(None)):
    """Delete from diagram (hide the view) or from the model (Capella's delete, with its cleanup of related
    elements)."""
    refused = _locked_by_other([body.get("targetId")], x_client_id)
    if refused:
        return refused
    return puppet("POST", "/delete", uid=uid, element=body["element"],
                  fromModel="true" if body.get("fromModel") else "false", client_id=x_client_id, user=x_user)


# notes and texts: GMF-only views (no model element), edited on the notation
@app.post("/api/diagram/{uid}/note")
def note_create(uid: str, body: dict, x_client_id: str | None = Header(None), x_user: str | None = Header(None)):
    return puppet("POST", "/noteCreate", uid=uid, x=body["x"], y=body["y"], text=body.get("text") or "",
                  client_id=x_client_id, user=x_user)


@app.post("/api/diagram/{uid}/note/text")
def note_text(uid: str, body: dict, x_client_id: str | None = Header(None), x_user: str | None = Header(None)):
    return puppet("POST", "/noteText", uid=uid, view=body["view"], content=json.dumps({"text": body["text"]}).encode(),
                  client_id=x_client_id, user=x_user)


@app.post("/api/diagram/{uid}/note/move")
def note_move(uid: str, body: dict, x_client_id: str | None = Header(None), x_user: str | None = Header(None)):
    extra = {k: body[k] for k in ("w", "h") if body.get(k) is not None}
    return puppet("POST", "/noteMove", uid=uid, view=body["view"], x=body["x"], y=body["y"], client_id=x_client_id,
                  user=x_user, **extra)


@app.post("/api/diagram/{uid}/note/delete")
def note_delete(uid: str, body: dict, x_client_id: str | None = Header(None), x_user: str | None = Header(None)):
    return puppet("POST", "/noteDelete", uid=uid, view=body["view"], client_id=x_client_id, user=x_user)


@app.get("/api/kinds/{id}")
def diagram_kinds(id: str):
    return puppet("GET", "/diagramKinds", id=id)


@app.get("/api/menu")
def context_menu(where: str = "tree", target: str | None = None, diagram: str | None = None,
                 x_client_id: str | None = Header(None), x_user: str | None = Header(None)):
    """The tool's own context menu for a tree element or a diagram view (Capella: read from the real, hidden workbench;
    Papyrus: the model explorer's menu, built from the same services)."""
    params = {"where": where}
    if target:
        params["target"] = target
    if diagram:
        params["uid"] = diagram
    return puppet("GET", "/menu", client_id=x_client_id, user=x_user, **params)


@app.post("/api/menu/run")
def context_menu_run(body: dict, x_client_id: str | None = Header(None), x_user: str | None = Header(None)):
    """Fire one context-menu item, as a click in the tool does (only items that need no dialog); ``value`` is what
    the item asks for (a rename: the new name)."""
    refused = _locked_by_other([body.get("targetId")], x_client_id)
    if refused:
        return refused
    params = {"where": body.get("where", "tree")}
    if body.get("target"):
        params["target"] = body["target"]
    if body.get("diagram"):
        params["uid"] = body["diagram"]
    run = {"path": body["path"]}
    if body.get("value") is not None:
        run["value"] = body["value"]
    return puppet("POST", "/menuRun", content=json.dumps(run).encode(), client_id=x_client_id, user=x_user, **params)


@app.get("/api/stmTexts/{id}")
def stm_texts(id: str):
    """A state machine Transition's trigger, guard and effect (a State's entry, do, exit and internal transitions) with
    their references, and the names usable in them (feature "stmTexts")."""
    return puppet("GET", "/stmTexts", id=id)


@app.post("/api/stmTexts/{id}")
def stm_texts_set(id: str, body: dict, x_client_id: str | None = Header(None), x_user: str | None = Header(None)):
    """Edit those texts ({trigger?, guard?, effect?, entry?, do?, exit?}, each {text, refs:[{start, length, id}]}): one
    undo step. Refused while someone else holds the element's lease (423, like /api/set)."""
    refused = _locked_by_other([id], x_client_id)
    if refused:
        return refused
    return puppet("POST", "/stmTexts", content=json.dumps(body).encode(), client_id=x_client_id, user=x_user, id=id)


def _relation(route: str, body: dict, keys: tuple[str, ...], client: str | None, user: str | None):
    """/link, /unlink, /connect: refused while someone else holds a lease on either end (423, like /api/set)."""
    for k in ("source", "target"):
        if not isinstance(body.get(k), str) or not body[k]:
            raise HTTPException(400, f"missing {k} (an element id)")
    refused = _locked_by_other([body["source"], body["target"]], client)
    if refused:
        return refused
    sent = {k: body[k] for k in keys if body.get(k) is not None}
    return puppet("POST", route, content=json.dumps(sent).encode(), client_id=client, user=user)


@app.post("/api/link")
def link(body: dict, x_client_id: str | None = Header(None), x_user: str | None = Header(None)):
    """A model relation the properties cannot set: {relation: involves | allocates | available_in, source, target,
    dryRun?} (core/docs/puppet-api.md §1.6). One undoable change; 400 wrong pair or layers, 409 duplicate."""
    return _relation("/link", body, ("relation", "source", "target", "dryRun"), x_client_id, x_user)


@app.post("/api/unlink")
def unlink(body: dict, x_client_id: str | None = Header(None), x_user: str | None = Header(None)):
    """Remove such a relation again: {relation, source, target}; 404 if there is none."""
    return _relation("/unlink", body, ("relation", "source", "target", "dryRun"), x_client_id, x_user)


@app.post("/api/connect")
def connect(body: dict, x_client_id: str | None = Header(None), x_user: str | None = Header(None)):
    """A new exchange or transition between two elements: {kind: functional_exchange | component_exchange |
    transition, source, target, name?, trigger?, dryRun?}; returns its id (and its ports)."""
    return _relation("/connect", body, ("kind", "source", "target", "name", "trigger", "dryRun"), x_client_id, x_user)


def compose_diagram(body: dict, client: str | None, user: str | None) -> dict:
    """A diagram that shows given elements: a new one ({target, kind, name?}) or an existing one ({uid}), then each
    element of {elements:[ids]} that is not shown yet is dropped the way a person drags it from the tree: on the
    background, a function on the box of a shown component it is allocated to (a drop elsewhere would allocate or
    move it, so that is never done). Contextual diagrams (CC, MSM) show what is related on creation. Then the dropped
    boxes are unpinned and ELK lays the diagram out ({layout: false} skips it). Each drop is its own change."""
    elements = [e for e in body.get("elements") or [] if isinstance(e, str) and e]
    if PUBLIC and len(elements) > 50:
        raise HTTPException(413, "at most 50 elements per diagram")
    created = None
    if body.get("uid"):
        uid = body["uid"]
    else:
        if not body.get("target") or not body.get("kind"):
            raise HTTPException(400, "give uid (an existing diagram) or target and kind (a new one)")
        try:
            created = puppet("POST", "/createDiagram", id=body["target"], kind=body["kind"],
                             **({"name": body["name"]} if body.get("name") else {}), client_id=client, user=user)
        except HTTPException as e:
            kinds = [k["name"] for k in puppet("GET", "/diagramKinds", id=body["target"]).get("kinds", [])
                     if k.get("diagram")]
            raise HTTPException(e.status_code, f"{e.detail}; diagrams on this element: {', '.join(kinds) or 'none'}") from e
        uid = created["uid"]

    def shown() -> dict[str, str]:  # semantic id -> view uid (boxes first)
        out: dict[str, str] = {}
        for e in puppet("GET", "/svgmap", uid=uid).get("elements", []):
            for k in ("semanticId", "targetId"):
                if e.get(k) and (e[k] not in out or e.get("kind") == "node"):
                    out[e[k]] = e["uid"]
        return out

    views = shown()
    result: dict[str, Any] = {"uid": uid, "created": created is not None, "shown": [], "dropped": [], "notShown": []}
    if created:
        result.update(name=created.get("name"), kind=created.get("kind"))
    dropped_views: list[str] = []
    for el in elements:
        if el in views:
            result["shown"].append(el)
            continue
        targets = puppet("GET", "/dropTargets", uid=uid, id=el).get("targets", [])
        o = puppet("GET", "/object", id=el)
        allocators = {t["id"] for r in o.get("references", []) if r["name"] in ("allocationBlocks",) or
                      r["name"].startswith("allocating") for t in r.get("targets", [])}
        is_function = any(r["name"] == "allocationBlocks" for r in o.get("references", [])) or "Function" in (o.get("type") or "")
        target = None
        if is_function:  # a box shows a Part; svgmap gives its type (the component) as semanticId
            target = next((t for t in targets if t and any(views.get(a) == t for a in allocators)), None)
            why = "not allocated to a component shown here (allocate it first)" if target is None else None
        elif "" in targets:
            target = ""
        else:
            why = "the diagram offers no drop for it" if not targets else "it can only be dropped into another box"
        if target is None:
            result["notShown"].append({"id": el, "name": o.get("name"), "reason": why})
            continue
        r = puppet("POST", "/drop", uid=uid, id=el, target=target, x=0, y=0, client_id=client, user=user)
        added = [a["uid"] for a in r.get("added", []) if a.get("kind") != "DEdge"]
        dropped_views += added
        result["dropped"].append(el)
        views = shown()
    if dropped_views:  # dropped boxes are pinned where they landed (0, 0): let ELK place them
        try:
            puppet("POST", "/pin", uid=uid, elements=",".join(dropped_views), pinned="false", client_id=client, user=user)
        except HTTPException:
            pass
    if body.get("layout", True):
        try:
            result["layout"] = elk(uid, client, user)
        except HTTPException as e:  # e.g. a scenario: nothing to lay out with ELK
            result["layout"] = {"error": str(e.detail)[:200]}
    return result


@app.post("/api/diagrams/compose")
def diagrams_compose(body: dict, x_client_id: str | None = Header(None), x_user: str | None = Header(None)):
    """Create a diagram of a kind on a target (or take {uid}) and show the given elements in it, then ELK."""
    return compose_diagram(body, x_client_id, x_user)


@app.post("/api/element/{id}/delete")
def delete_model_element(id: str, x_client_id: str | None = Header(None), x_user: str | None = Header(None)):
    """Capella's delete of a model element (with its cleanup of related elements); the browser has confirmed."""
    refused = _locked_by_other([id], x_client_id)
    if refused:
        return refused
    return puppet("POST", "/deleteElement", id=id, client_id=x_client_id, user=x_user)


# ---------------------------------------------------------------- the modelling assistant (agent.py)


@app.get("/api/search")
def search(q: str = "", type: str | None = None, limit: int = 25):
    """Model elements by name (exact, prefix, substring), optionally of a metaclass or any of its subtypes."""
    params = {"q": q, "limit": min(limit, 200) if PUBLIC else limit}
    if type:
        params["type"] = type
    return puppet("GET", "/search", **params)


@app.get("/api/agent")
def agent_info():
    """Where the assistant's language model lives and which models it offers, and whether it answers right now."""
    if PUBLIC:  # no internal address, no model name, no model choice
        info = {"label": agent.LABEL, **agent.settings(), "override": False}
    else:
        info = {**agent.models(), **({"label": agent.LABEL} if agent.LABEL else {})}
    available = ASSISTANT and agent.available()
    # warm: whether the language model is loaded (a cold one takes up to a minute for its first answer); null when
    # the endpoint does not say. Asked by the panel while a request takes long: "warming up" only when it is cold
    return {**info, "enabled": ASSISTANT, "available": available, "warm": agent.warm() if available else None}


def _assistant_ready() -> None:
    if not agent.available():
        raise HTTPException(503, "the assistant's language model is not reachable right now")


def _workflow(body: dict, x_user: str | None) -> dict | None:
    """The staged workflow a request belongs to (body.workflow), the user's own."""
    if not body.get("workflow"):
        return None
    try:
        return workflow.get(str(body["workflow"]), _owner(x_user))
    except KeyError:
        raise HTTPException(404, "no such workflow (the backend restarted, or it is someone else's)") from None


def _view(v: Any) -> dict | None:
    """What the user sees of the open diagram, from the browser: element ids only (bounded), nothing else."""
    if not isinstance(v, dict):
        return None
    ids = lambda x: [str(i)[:80] for i in x[:200] if isinstance(i, str)] if isinstance(x, list) else None  # noqa: E731
    return {"in_view": ids(v.get("in_view")), "selected": ids(v.get("selected")) or []}

@app.post("/api/agent/plan")
async def agent_plan_route(request: Request, body: dict, x_user: str | None = Header(None)):
    """agent_plan in a worker thread, stopped when the client goes away (the assistant's Stop aborts the request):
    the agent loop looks at the flag between turns and tool calls (agent.plan), and the result is "cancelled"."""
    cancel = threading.Event()

    async def watch() -> None:
        while not cancel.is_set():
            if await request.is_disconnected():
                cancel.set()
                return
            await asyncio.sleep(0.3)

    watcher = asyncio.create_task(watch())
    t0 = time.monotonic()
    try:
        return await asyncio.to_thread(agent_plan, body, x_user, cancel)
    finally:
        watcher.cancel()
        if cancel.is_set():
            print(f"assistant: a plan request stopped after {time.monotonic() - t0:.1f}s (the client went away)",
                  flush=True)


def agent_plan(body: dict, x_user: str | None = None, cancel: threading.Event | None = None) -> dict:
    """Understand, discover (read-only tools), propose a checked plan; or answer / ask back in text. With workflow:
    the message is the human's word in the workflow's current stage (empty: the stage's brief), sent with the
    dossier (workflow.py). cancel set (the client went away): {"kind": "cancelled"}, and the workflow is left as it
    is (the human may have skipped or stopped the stage meanwhile)."""
    _assistant_ready()
    history = body.get("history") or []
    if PUBLIC:  # a bounded conversation, the deployment's model and thinking setting
        history = history[-20:]
    wf = _workflow(body, x_user)
    message = body.get("message") or ""
    if wf is not None:
        if wf["status"] not in ("open", "applied"):
            raise HTTPException(409, f"the workflow is {wf['status']}")
        workflow.answered(wf, message)
        workflow.refresh(puppet, wf)
        if workflow.adopt_preset(puppet, wf):  # made meanwhile (or before a restart): nothing to propose
            save_state()
            return {"kind": "answer", "text": _adopted_text(wf), "workflow": workflow.view(wf), "trace": []}
        revising = wf["status"] == "applied"  # "change X" after the stage's plan was applied: still this stage
        if (body.get("phase") or "understand") == "understand":
            message = workflow.request(wf, message, revising)
    r = agent.plan(puppet, tool(), message, history, body.get("diagram"), body.get("selection"),
                   None if PUBLIC else body.get("model"), body.get("phase") or "understand",
                   None if PUBLIC else body.get("thinking"), cancel=cancel,
                   offer_workflow=wf is None and not body.get("no_workflow"),  # "Just plan it in one go": no offer
                   view=_view(body.get("view")))
    if r.get("kind") == "cancelled" or (cancel is not None and cancel.is_set()):
        return {"kind": "cancelled", "trace": r.get("trace", []), "usage": r.get("usage")}
    if r.get("offer") and r["offer"].get("capability_name"):  # the card says the workflow takes it as it is
        cap = workflow.existing_capability(puppet, r["offer"]["capability_name"])
        r["offer"]["exists"] = bool(cap)
    if wf is not None and revising and wf["status"] == "applied":
        wf["status"] = "open"  # revising: the stage is open again (only now: a cancelled request leaves it applied)
    if wf is not None and r.get("kind") == "plan" and workflow.STAGE_IDS[wf["stage"]] == "capability" \
            and not wf["dossier"]["capability"]:
        # the stage would create a capability the model has already (a free goal's name, known only now): adopt it
        cap = workflow.existing_capability(puppet, workflow.proposed_capability(r["plan"].get("steps") or []))
        if cap and workflow.adopt(wf, cap):
            r = {"kind": "answer", "text": _adopted_text(wf), "trace": r.get("trace", []), "usage": r.get("usage")}
    if wf is not None:
        workflow.asked(wf, r)
        r["request"] = message  # what the stage asked (the history's user turn, the verifier's request)
        r["workflow"] = workflow.view(wf)
        save_state()
    if PUBLIC:  # the deployment's model stays its business
        r.pop("model", None)
    return r


def _adopted_text(wf: dict) -> str:
    c = wf["dossier"]["capability"]
    return (f"The capability “{c['name']}” is in the model already, so I take it as it is (nothing created) and keep "
            "it in the dossier. Go on, or say what to change in it.")


@app.post("/api/agent/workflow")
def workflow_start(body: dict, x_user: str | None = Header(None)):
    """A staged assistant workflow ({preset} or {goal, capability_name?, skip?: stage ids}): capability, actors,
    functions, exchanges, modes, scenarios, diagram, each one approved by the human, with a dossier of what was
    decided (workflow.py). A capability of that name in the model already is adopted, not made twice."""
    try:
        wf = workflow.start(_owner(x_user), body.get("preset"), body.get("goal"), body.get("capability_name"),
                            body.get("skip"))
    except ValueError as e:
        raise HTTPException(400, str(e)) from None
    workflow.adopt_preset(puppet, wf)  # its capability is in the model already: taken as it is, not made twice
    save_state()
    return workflow.view(wf)


@app.get("/api/agent/workflow/{id}")
def workflow_get(id: str, x_user: str | None = Header(None)):
    wf = _workflow({"workflow": id}, x_user)
    workflow.refresh(puppet, wf)
    return workflow.view(wf)


@app.post("/api/agent/workflow/{id}/advance")
def workflow_advance(id: str, body: dict, x_user: str | None = Header(None)):
    """The checkpoint between stages: {action: next | skip | stop}."""
    wf = _workflow({"workflow": id}, x_user)
    try:
        workflow.advance(wf, str(body.get("action") or "next"))
    except ValueError as e:
        raise HTTPException(409, str(e)) from None
    save_state()
    return workflow.view(wf)


@app.post("/api/agent/apply")
def agent_apply(body: dict, x_client_id: str | None = Header(None), x_user: str | None = Header(None)):
    """Run an approved plan as ordinary operations (attributed to the user, marked as the assistant's)."""
    steps = body["steps"]
    if PUBLIC and len(steps) > 50:
        raise HTTPException(413, "a plan of at most 50 steps")
    if PUBLIC:  # the steps come from the browser: the same checks (and limits) as when the plan was proposed
        problems = agent._check_plan(puppet, tool(), {"steps": steps})
        if problems:
            raise HTTPException(422, "; ".join(problems)[:1000])
    ids = [s.get(k) for s in steps for k in ("id", "parent", "source", "target")
           if isinstance(s.get(k), str) and s.get(k) and not str(s.get(k)).startswith("$")]
    refused = _locked_by_other(ids, x_client_id)
    if refused:
        return refused
    wf = _workflow(body, x_user)
    seq0 = _feed_seq() if wf is not None and x_user else None
    applied = agent.apply(puppet, tool(), steps, x_client_id, x_user, compose=compose_diagram, scenario=build_scenario)
    if wf is not None:
        if not applied.get("done") and seq0 is not None:
            # a workflow stage is all or nothing: what the failed plan did is taken back, so that the revised plan
            # starts from where the stage began (and does not create its elements twice)
            seq1 = _feed_seq()
            if seq1 > seq0:
                r = puppet("POST", "/undoMine", client_id=x_client_id, user=x_user, **{"from": seq0 + 1, "to": seq1})
                applied["rolledBack"] = {"from": seq0 + 1, "to": seq1, "complete": bool(r.get("complete")),
                                         "how": r.get("how")}
                groups = undo_groups.get(_owner(x_user)) or []
                groups[:] = [g for g in groups if not (g[0] >= seq0 + 1 and g[1] <= seq1)]
        workflow.record(puppet, wf, steps, applied)
        applied["workflow"] = workflow.view(wf)
        save_state()
    return applied


@app.post("/api/agent/verify")
def agent_verify(body: dict):
    """Re-read what the plan touched, compare, and let the model judge whether the request is fulfilled."""
    _assistant_ready()
    return agent.verify(puppet, tool(), body["request"], body["steps"], body["applied"],
                        None if PUBLIC else body.get("model"))


@app.get("/api/table/{uid}")
def table(uid: str):
    """A Sirius table (Capella matrix or edition table): columns, line tree, cells with styles and editability."""
    return puppet("GET", "/table", uid=uid)


@app.post("/api/table/{uid}/cell")
def table_cell(uid: str, body: dict, x_client_id: str | None = Header(None), x_user: str | None = Header(None)):
    """Edit a cross-table cell through the table's own tools ("X" creates a trace in Capella's matrices, "" removes it)."""
    return puppet("POST", "/tableCell", uid=uid, line=body["line"], column=body["column"], value=body.get("value", ""),
                  client_id=x_client_id, user=x_user)


@app.get("/api/diagram/{uid}/filters")
def diagram_filters(uid: str):
    """The diagram's filters and optional layers, with their state (what the editor's tab bar offers)."""
    return puppet("GET", "/filters", uid=uid)


@app.post("/api/diagram/{uid}/filter")
def diagram_filter(uid: str, body: dict, x_client_id: str | None = Header(None), x_user: str | None = Header(None)):
    """Turn a filter (or an optional layer: kind=layer) on or off: one undoable step, nothing is deleted."""
    return puppet("POST", "/filter", uid=uid, name=body["name"], on="true" if body.get("on") else "false",
                  kind=body.get("kind", "filter"), client_id=x_client_id, user=x_user)


@app.get("/api/home")
def home():
    """Capella's home screen (Activity Explorer) as data, with the existing representations per activity."""
    return puppet("GET", "/home")


@app.post("/api/diagrams")
def create_diagram(body: dict, x_client_id: str | None = Header(None), x_user: str | None = Header(None)):
    """A kind on an element ({id, kind}), or a home-screen activity ({activity, id?}): its default target, else
    {needsTarget, candidates} for the user to choose."""
    extra = {k: body[k] for k in ("name", "activity", "id", "kind") if body.get(k)}
    return puppet("POST", "/createDiagram", **extra, client_id=x_client_id, user=x_user)


@app.post("/api/undo")
def undo(x_client_id: str | None = Header(None), x_user: str | None = Header(None)):
    """Per-user undo (M5): your latest change, unless someone has changed the same elements since."""
    if not x_user:
        if PUBLIC:  # the global stack undo would undo whoever changed something last
            raise HTTPException(403, "public sandbox: undo needs a name (X-User)")
        return puppet("POST", "/undo", client_id=x_client_id)  # anonymous: the old global stack undo
    groups = undo_groups.get(_owner(x_user)) or []
    stale = False
    while groups and not group_valid(groups[-1]):  # the puppet restarted since: its seqs mean other changes now
        groups.pop()
        stale = True
    if stale:
        save_state()
    if groups:  # the latest scenario built in one go: undone in one go if the user's latest change is part of it
        lo, hi = groups[-1][:2]
        r = puppet("POST", "/undoMine", client_id=x_client_id, user=x_user, **{"from": lo, "to": hi})
        if r.get("how") == "group" and r.get("complete"):
            groups.pop()
            save_state()
    else:
        r = puppet("POST", "/undoMine", client_id=x_client_id, user=x_user)
    if not r.get("undone") and r.get("seq") is None:  # nothing of the user's in the live feed: the history's turn
        r = undo_from_history(x_client_id, x_user) or r
    if r.get("reason") and "%" in r["reason"]:
        r["reason"] = urllib.parse.unquote(r["reason"])
    return r


_history_undo = threading.Lock()


def undo_from_history(client_id: str | None, user: str) -> dict | None:
    """The user's latest change that the puppet's feed does not know (made before this puppet process started, e.g.
    on a resumed instance), taken back from the git history: gitundo.py picks the commit and refuses when anything it
    touched changed since or it changed diagram layout; the puppet's /undoCommit applies the inverse through the live
    session (a 3-way merge, refused on any conflict). None: nothing of the user's in the history either."""
    if not historian.enabled or "undoCommit" not in ((getattr(tool(), "caps", None) or {}).get("features") or []):
        return None
    with _history_undo:  # one at a time: the plan and the files it writes are per request
        ad = tool()
        changes = puppet("GET", "/changes", since=0, timeoutMs=1)
        live = [e for e in changes.get("entries") or [] if (e.get("model") or e.get("aird")) in (None, model())]
        semantic = ad.semantic_file(model())
        p = gitundo.plan(_owner(user), gitundo.read_history(lambda *a: git(*a)), live, semantic, ad.is_auxiliary,
                         diagram_name)
        if p is None:
            return None
        skipped = [{k: x[k] for k in ("subject", "reason")} for x in p.skipped]
        if isinstance(p, gitundo.Refusal):
            what = f"{p.commit.subject}: " if p.commit else ""
            return {"undone": False, "how": "history", "reason": what + p.reason,
                    "commit": p.commit.hash if p.commit else None, "skipped": skipped}
        IMPORT_HOST.mkdir(parents=True, exist_ok=True)
        before, after = f"undo-before{ad.semantic_ext}", f"undo-after{ad.semantic_ext}"
        (IMPORT_HOST / before).write_text(git("show", f"{p.before}:{semantic}"), encoding="utf-8")
        (IMPORT_HOST / after).write_text(git("show", f"{p.after}:{semantic}"), encoding="utf-8")
        body = {"before": f"{IMPORT_CONTAINER}/{before}", "after": f"{IMPORT_CONTAINER}/{after}",
                "commits": [c.hash for c in p.commits], "subject": p.subject, "expectSeq": int(changes.get("seq") or 0)}
        r = puppet("POST", "/undoCommit", content=json.dumps(body).encode(), client_id=client_id, user=user,
                   timeout=300)
        r.update(subject=p.subject, commits=[c.hash for c in p.commits], skipped=skipped)
        if not r.get("undone"):
            r["reason"] = f"{p.subject}: {r.get('reason')}"
            return r
        for _ in range(100):  # the next undo reads the history: wait for the historian to commit this one
            if historian.written_seq >= int(r.get("seq") or 0):
                break
            time.sleep(0.1)
        return r


@app.post("/api/save")
def save():
    return puppet("POST", "/save")


# ---------------------------------------------------------------- live change feed (multiplayer M1)
# One upstream long-poll on the puppet's /changes, fanned out to every browser over SSE.

subscribers: set[asyncio.Queue] = set()
feed = {"seq": -1, "ok": False}
_loop: asyncio.AbstractEventLoop | None = None  # the server's event loop (set at startup)


def broadcast(event: dict) -> None:
    """To every browser of the session; from any thread (a worker thread hands it to the event loop)."""
    loop = _loop
    if loop is not None:
        try:
            on_loop = asyncio.get_running_loop() is loop
        except RuntimeError:
            on_loop = False
        if not on_loop:
            loop.call_soon_threadsafe(_broadcast, event)
            return
    _broadcast(event)


def _broadcast(event: dict) -> None:
    for q in list(subscribers):
        try:
            q.put_nowait(event)
        except asyncio.QueueFull:
            pass  # a stuck browser loses events; it gets a reset on reconnect


async def feed_loop() -> None:
    async with httpx.AsyncClient(base_url=PUPPET, timeout=40) as ac:
        since = -1
        while True:
            try:
                r = await ac.get("/changes", params={"since": since, "timeoutMs": 0 if since < 0 else 25000})
                if feed.pop("down", False):  # back after being unreachable: maybe a new image, a fresh session
                    reselect()
                    broadcast({"type": "reset"})
                if no_route(r):  # a puppet without a change feed (yet): no live updates, look again later
                    if feed.get("missing") is not True:
                        print("change feed: the puppet has no /changes; live updates off until it does")
                    feed.update(ok=False, missing=True)
                    await asyncio.sleep(30)
                    continue
                feed.pop("missing", None)
                d = r.json()
                if d["seq"] < since:  # puppet restarted
                    if undo_groups:  # its seqs start again: the scenario ranges mean nothing now
                        undo_groups.clear()
                        save_state()
                    broadcast({"type": "reset"})
                    historian.reset()
                    reselect()
                elif since >= 0:
                    if d.get("reset"):
                        broadcast({"type": "reset"})
                    for e in d["entries"]:
                        em = e.get("model") or e.get("aird")
                        if em and em != model():  # another model the puppet has open (switched away from)
                            continue
                        if e.get("user"):
                            e["user"] = urllib.parse.unquote(e["user"])
                        broadcast({"type": "change", **e})
                        historian.offer({"type": "change", **e})
                since = d["seq"]
                feed.update(seq=since, ok=True)
            except Exception as e:  # puppet down or restarting: retry
                feed["ok"] = False
                if isinstance(e, httpx.TransportError):
                    feed["down"] = True
                print("change feed:", e)
                await asyncio.sleep(2)


# ---------------------------------------------------------------- presence (multiplayer M2)
# Who is here and where: per browser tab (client id) the user, open diagram and selection, refreshed by a heartbeat.
# Kept in the backend only (it is not model state). Broadcast as full snapshots (small); pointers as their own events.

PRESENCE_TTL = 35  # s without heartbeat -> gone
peers: dict[str, dict] = {}


def presence_snapshot() -> list[dict]:
    return [{k: v for k, v in p.items() if k != "seen"} for p in peers.values()]


def broadcast_presence() -> None:
    broadcast({"type": "presence", "peers": presence_snapshot()})


@app.post("/api/presence")
async def presence(body: dict, x_client_id: str = Header(...), x_user: str | None = Header(None)):
    user = urllib.parse.unquote(x_user) if x_user else "anonymous"
    state = {"client": x_client_id, "user": user, "diagram": body.get("diagram"), "selection": body.get("selection"),
             "selectionName": body.get("selectionName")}
    old = peers.get(x_client_id)
    if PUBLIC and not old and len(peers) >= PUBLIC_MAX_PEERS:
        return JSONResponse({"detail": "too many people on this model"}, status_code=429)
    peers[x_client_id] = {**state, "since": old["since"] if old else time.time(), "seen": time.time()}
    if not old or any(old.get(k) != v for k, v in state.items()):
        broadcast_presence()
    return {"peers": len(peers)}


@app.post("/api/cursor")
async def cursor(body: dict, x_client_id: str = Header(...)):
    # live pointer on a diagram, in SVG coordinates; not stored, just relayed (clients throttle to ~10/s)
    broadcast({"type": "cursor", "client": x_client_id, "diagram": body.get("diagram"), "x": body.get("x"),
               "y": body.get("y")})
    return {}


# ---------------------------------------------------------------- locks (multiplayer M3)
# Element-level edit leases: whoever opens an editor on an element holds it (and says which field) for LOCK_TTL
# seconds, renewed while editing. Others see who is editing and cannot edit that element meanwhile. Advisory in the
# UI, enforced on /api/set. Combined with version checks in the puppet, a stale overwrite cannot happen even without one.

LOCK_TTL = 30
locks: dict[str, dict] = {}


def locks_snapshot() -> list[dict]:
    return [{"id": k, **{x: y for x, y in v.items() if x != "expires"}} for k, v in locks.items()]


def broadcast_locks() -> None:
    broadcast({"type": "locks", "locks": locks_snapshot()})


def holder(id: str, client: str | None) -> dict | None:
    l = locks.get(id)
    if l and l["expires"] > time.time() and l["client"] != client:
        return l
    return None


@app.post("/api/lock")
async def lock(body: dict, x_client_id: str = Header(...), x_user: str | None = Header(None)):
    id = body["id"]
    other = holder(id, x_client_id)
    if other:
        return JSONResponse({"locked": False, "holder": {k: v for k, v in other.items() if k != "expires"}},
                            status_code=409)
    if PUBLIC and id not in locks and len(locks) >= PUBLIC_MAX_LOCKS:
        return JSONResponse({"locked": False, "detail": "too many locks"}, status_code=429)
    fresh = id not in locks or locks[id]["client"] != x_client_id or locks[id].get("feature") != body.get("feature")
    locks[id] = {"client": x_client_id, "user": urllib.parse.unquote(x_user) if x_user else "anonymous",
                 "feature": body.get("feature"), "since": locks.get(id, {}).get("since", time.time()),
                 "expires": time.time() + LOCK_TTL}
    if fresh:
        broadcast_locks()
    return {"locked": True, "ttl": LOCK_TTL}


@app.post("/api/unlock")
async def unlock(body: dict, x_client_id: str = Header(...)):
    l = locks.get(body["id"])
    if l and l["client"] == x_client_id:
        del locks[body["id"]]
        broadcast_locks()
    return {"unlocked": True}


@app.post("/api/set")
def set_property(body: dict, x_client_id: str | None = Header(None), x_user: str | None = Header(None)):
    """Edit one property: refused if someone else holds the element's lease (423) or the object changed after the
    client's baseVersion (409, with the current value and who changed it)."""
    other = holder(body["id"], x_client_id)
    if other:
        return JSONResponse({"error": "locked", "holder": {k: v for k, v in other.items() if k != "expires"}},
                            status_code=423)
    headers = {"X-Puppet-Client": x_client_id or "", **({"X-Puppet-User": x_user} if x_user else {})}
    ad = tool()
    params = ad.handle_params(model())
    r = ad.send(client, "POST", "/set", params, json.dumps(body).encode(), headers)
    d = r.json()
    if r.status_code == 409:
        c = d["conflict"]
        if c.get("by"):
            c["by"] = urllib.parse.unquote(c["by"])
        return JSONResponse({"error": "conflict", "conflict": c}, status_code=409)
    if r.status_code >= 400:
        raise HTTPException(r.status_code, d.get("error", r.text))
    return ad.normalize("/set", {**body, "value": body.get("value")}, d, puppet)


async def presence_reaper() -> None:
    while True:
        await asyncio.sleep(5)
        dead = [c for c, p in peers.items() if time.time() - p["seen"] > PRESENCE_TTL]
        for c in dead:
            peers.pop(c, None)
        if dead:
            broadcast_presence()
        gone = [k for k, l in locks.items() if l["expires"] < time.time() or (l["client"] not in peers and dead)]
        for k in gone:
            locks.pop(k, None)
        if gone:
            broadcast_locks()


# ---------------------------------------------------------------- history (multiplayer M4)

_diagram_names: dict[str, str] = {}


def diagram_name(uid: str) -> str | None:
    if uid not in _diagram_names:
        try:
            _diagram_names.update({d["uid"]: d["name"] for d in puppet("GET", "/diagrams")})
        except Exception:
            pass
    return _diagram_names.get(uid)


def save_model() -> dict:
    return puppet("POST", "/save")


historian = Historian(MODEL_DIR, save_model, diagram_name, broadcast, lambda: tool())
historian.push_enabled = not PUBLIC


# ---------------------------------------------------------------- import (multiplayer M5)
# Work done outside the live session (desktop Capella, capellambse scripts) arrives as git branches on origin.
# Preview = 3-way compare in the puppet (live / incoming branch / merge base) with Capella's diff/merge policies;
# merge = one operation through the queue (attributed, committed by the historian), then the branch is recorded as
# merged in git (-s ours: the content already came through the queue) so a later import starts from the right base.

IMPORT_HOST = Path(os.environ.get("PUPPET_IMPORT_DIR", str(Path(MODEL_DIR).parent / "import")))
IMPORT_CONTAINER = os.environ.get("PUPPET_IMPORT_DIR_CONTAINER", "/models/import")


def git(*args: str, check: bool = True) -> str:
    import subprocess

    r = subprocess.run(["git", "-C", str(historian.dir), *args], capture_output=True, text=True)
    if check and r.returncode != 0:
        raise HTTPException(500, f"git {' '.join(args)}: {r.stderr.strip()}")
    return r.stdout


@app.get("/api/branches")
def branches():
    git("fetch", "-q", "--prune", "origin")
    head = git("rev-parse", "--abbrev-ref", "HEAD").strip()
    out = []
    for ref in git("for-each-ref", "refs/remotes/origin", "--format=%(refname:short)").split():
        name = ref.removeprefix("origin/")
        if name in (head, "HEAD"):
            continue
        new = int(git("rev-list", "--count", f"HEAD..{ref}").strip() or 0)
        if not new:
            continue
        last = git("log", "-1", "--format=%an%x1f%s%x1f%at", ref).strip().split("\x1f")
        out.append({"branch": name, "commits": new, "author": last[0], "subject": last[1], "time": int(last[2])})
    return out


@app.post("/api/import/preview")
def import_preview(body: dict):
    branch = body["branch"]
    ref = f"origin/{branch}"
    git("fetch", "-q", "origin")
    base = git("merge-base", "HEAD", ref).strip()
    IMPORT_HOST.mkdir(parents=True, exist_ok=True)
    ad = tool()
    semantic = ad.semantic_file(model())
    incoming, ancestor = ad.import_names()
    (IMPORT_HOST / incoming).write_text(git("show", f"{ref}:{semantic}"), encoding="utf-8")
    (IMPORT_HOST / ancestor).write_text(git("show", f"{base}:{semantic}"), encoding="utf-8")
    r = puppet("GET", "/importCompare", branch=branch, incoming=f"{IMPORT_CONTAINER}/{incoming}",
               ancestor=f"{IMPORT_CONTAINER}/{ancestor}", timeout=300)
    return {**r, "base": base[:10], "commits": git("log", "--format=%h %an: %s", f"HEAD..{ref}").splitlines()}


@app.post("/api/import/merge")
async def import_merge(body: dict, x_client_id: str | None = Header(None), x_user: str | None = Header(None)):
    headers = {"X-Puppet-Client": x_client_id or "", **({"X-Puppet-User": x_user} if x_user else {})}
    payload = {"token": body["token"], **({"indices": body["indices"]} if body.get("indices") is not None else {})}
    ad = tool()
    r = await asyncio.to_thread(ad.send, client, "POST", "/importMerge", ad.handle_params(model()),
                                json.dumps(payload).encode(), headers, 300)
    d = r.json()
    if r.status_code >= 400:
        raise HTTPException(r.status_code, d.get("error", r.text))
    # wait for the historian to commit the import, then record the branch as merged and push
    for _ in range(100):
        if historian.written_seq >= d["seq"]:
            break
        await asyncio.sleep(0.1)
    branch = d["branch"]
    msg = f"Record import of {branch}\n\nThe changes came in through the live session (see the previous commit)."
    # plumbing, not `git merge -s ours`: never touch the working tree the puppet saves into
    def record() -> None:
        env = {**os.environ, "GIT_AUTHOR_NAME": "BenchWrap", "GIT_AUTHOR_EMAIL": "benchwrap@benchwrap.local",
               "GIT_COMMITTER_NAME": "BenchWrap", "GIT_COMMITTER_EMAIL": "benchwrap@benchwrap.local"}
        import subprocess

        new = subprocess.run(["git", "-C", str(historian.dir), "commit-tree", "HEAD^{tree}", "-p", "HEAD", "-p",
                              f"origin/{branch}", "-m", msg], capture_output=True, text=True, env=env, check=True)
        git("update-ref", "-m", f"record import of {branch}", "HEAD", new.stdout.strip())

    await asyncio.to_thread(record)
    await historian.push()
    return d


@app.get("/api/history")
def history(limit: int = 100):
    if PUBLIC:  # no host paths, no remote (its URL may carry credentials; nothing is pushed anyway)
        return {"enabled": historian.enabled, "dir": "", "commits": historian.log(min(limit, 200)), "remote": None,
                "push": {"remote": None}, "versions": historian.versions() if historian.enabled else []}
    return {"enabled": historian.enabled, "dir": str(historian.dir), "commits": historian.log(limit),
            "remote": historian.remote_status() if historian.enabled else None, "push": historian.push_state,
            "versions": historian.versions() if historian.enabled else []}


MAX_TAGS = 50  # named versions per model (a public sandbox: anyone may name one)
TAG_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,39}$")


@app.post("/api/tags")
def name_version(body: dict, x_user: str | None = Header(None)):
    """Name a version of the history ({rev, name}): a git tag, shown in the history, restorable by name."""
    if not historian.enabled:
        raise HTTPException(409, "this model has no history")
    name = str(body.get("name") or "").strip().replace(" ", "-")
    if not TAG_NAME.match(name) or name.endswith((".lock", ".")) or ".." in name:
        raise HTTPException(400, "a name of letters, digits, '.', '_' or '-' (at most 40)")
    if sum(len(v) for v in historian.tags().values()) >= MAX_TAGS:
        raise HTTPException(409, f"at most {MAX_TAGS} named versions")
    try:
        t = historian.tag(name, str(body.get("rev") or ""), _owner(x_user) or "anonymous")
    except ValueError as e:
        raise HTTPException(400, str(e))
    broadcast({"type": "tag", **t})
    return t


_restoring = asyncio.Lock()


@app.post("/api/restore")
async def restore(body: dict, x_user: str | None = Header(None)):
    """Restore the model to a version of its history ({rev}: hash or name), for everyone: whatever is not committed yet
    is committed first, then the puppet closes the model, the files become that version's (a new commit by this user:
    nothing of the history is lost, a restore is undone by restoring the version before it), and it opens them again.
    Everyone's undo starts over (the puppet's undo stack is gone with the closed model); every tab reloads."""
    if not historian.enabled:
        raise HTTPException(409, "this model has no history")
    user = _owner(x_user) or "anonymous"
    h = historian.resolve(str(body.get("rev") or ""))
    if not h:
        raise HTTPException(400, "no such version in this history")
    if _restoring.locked():
        raise HTTPException(409, "a restore is already running")
    async with _restoring:
        t0 = time.perf_counter()

        def swap() -> dict | None:
            if h == historian._git("rev-parse", "HEAD").stdout.strip():
                return None
            ad = tool()
            with _switch_lock:
                current = model()
                was_open = [m["model"] for m in ad.root_models(client) if m["open"]]
                r = ad.send(client, "POST", "/save", ad.handle_params(current), None, {})
                if r.status_code >= 400:
                    raise http_error(r)
                for m in was_open:  # every open model of the project: the files of all of them may change
                    ad.send(client, "POST", "/close", ad.handle_params(m), None, {}, 120)
                try:
                    result = historian.restore_files(h, user)
                finally:  # open again whatever happened: the current model first
                    for m in [current] + [m for m in was_open if m != current]:
                        r = ad.send(client, "POST", "/open", ad.handle_params(m), None, {}, 300)
                        if r.status_code >= 400 and m == current:
                            raise http_error(r)
                ad.model_switched(current)  # what the adapter cached is of the closed session
                _diagram_names.clear()
                for k in list(locks):  # leases on elements of the closed session
                    locks.pop(k, None)
                return result

        result = await historian.exclusive(swap)
        if result is None:
            return {"restored": False, "why": "the model is already like this version"}
        if undo_groups:
            undo_groups.clear()
            save_state()
    broadcast_locks()
    out = {"restored": bool(result), **(result or {}), "by": user, "ms": round((time.perf_counter() - t0) * 1000)}
    if result:
        broadcast({"type": "commit", **result, "ms": out["ms"]})
    broadcast({"type": "restored", **out})
    broadcast({"type": "reset"})
    return out


def tag_original() -> None:
    """The first version of a model's history is named "original" (if nothing has a name yet): one click back to it."""
    if historian.enabled and not historian.tags():
        root = historian._git("rev-list", "--max-parents=0", "HEAD").stdout.split()
        if root:
            historian._git("tag", "-a", "original", root[-1], "-m", "the model as it was first committed",
                           env={"GIT_COMMITTER_NAME": "BenchWrap", "GIT_COMMITTER_EMAIL": "benchwrap@benchwrap.local"})


# ---------------------------------------------------------------- importers (importers.py, core/docs/importers.md)
# A plugin makes a new model from something else (a specification document); the project lands in the import
# directory (IMPORT_HOST, the puppet's IMPORT_CONTAINER), is imported, opened and switched to for everyone, then the
# plugin's post-open step builds what needs the open model (diagrams) through the puppet, live in every browser.
# PUPPET_IMPORT_SYNC: an rsync destination that mirrors IMPORT_HOST on the puppet's host, for a puppet on another
# machine (development); IMPORT_HOST is then a staging copy, fetched back before a download, and has no history.

IMPORT_SYNC = os.environ.get("PUPPET_IMPORT_SYNC") or None
#: uploads (a file parameter): off in a public sandbox unless switched on; at most this many bytes
IMPORT_UPLOADS = not PUBLIC or os.environ.get("BENCHWRAP_IMPORT_UPLOADS", "").strip().lower() in ("1", "true", "yes", "on")
IMPORT_MAX_UPLOAD = int(os.environ.get("BENCHWRAP_IMPORT_MAX_UPLOAD", str((20 if PUBLIC else 100) * 1024 * 1024)))
#: jobs per backend (a public session): each one adds a project to the puppet's workspace
IMPORT_LIMIT = int(os.environ.get("BENCHWRAP_IMPORT_LIMIT", "5" if PUBLIC else "0"))
IMPORT_TIMEOUT = float(os.environ.get("BENCHWRAP_IMPORT_TIMEOUT", "1800"))
#: an importer's prepare phase (it reads the untrusted file) runs in the job sandbox with these limits (importers.py)
IMPORT_LIMITS = JobLimits(memory_mb=int(os.environ.get("BENCHWRAP_IMPORT_MEMORY_MB", "6144")), cpu_s=int(IMPORT_TIMEOUT),
                          wall_s=IMPORT_TIMEOUT + 30, output_mb=int(os.environ.get("BENCHWRAP_IMPORT_OUTPUT_MB", "4096")),
                          files=int(os.environ.get("BENCHWRAP_IMPORT_FILES", "20000")))


def _switch_imported(target: str, host_dir: Path | None, container: str, meta: dict | None = None) -> dict:
    _imported[target] = {"dir": host_dir or IMPORT_HOST / PurePosixPath(container).name, "container": container,
                         "synced": host_dir is None, "meta": meta or {}}
    r = switch_model(target)
    save_session()
    return r


# ---------------------------------------------------------------- the session record, "Share in the lobby"
# The models importers made and the open one go to the state directory (persist.SESSION), so that a backend of an
# empty session that is resumed (the lobby keeps the work directory) opens its model again. "Share in the lobby": the
# session may show the model it made on its lobby card (the lobby reads the same file: its Manager.shared); off until
# someone in the session switches it on, and only the title, the source and the importer's name are shown (never who).
# BENCHWRAP_LOBBY_SHARE (set by the lobby for catalog entries with share) offers the switch.

LOBBY_SHARE = os.environ.get("BENCHWRAP_LOBBY_SHARE", "").strip().lower() in ("1", "true", "yes", "on")
_share: dict = {"shared": False}
_restored = False
#: set once a resumed empty session has its model open again (or there was none): /api/status says ok only then, so
#: the lobby marks the instance running (and the browsers load) with the model, not before it
_restore_done = threading.Event()


def save_session() -> None:
    persist.save({"version": 1, "current": model() or None,
                  "imported": {m: {"dir": str(v["dir"]), "container": v["container"], "synced": v["synced"],
                                   "meta": v.get("meta") or {}} for m, v in _imported.items()},
                  "share": _share}, MODEL_DIR, persist.SESSION)


def restore_session() -> None:
    """A resumed empty session: the models importers made into the puppet's workspace again, the last one open."""
    global _restored
    if _restored or not EMPTY:
        _restore_done.set()
        return
    _restored = True
    try:
        _restore(persist.load(MODEL_DIR, persist.SESSION))
    finally:
        _restore_done.set()


def _restore(d: dict) -> None:
    for m, v in (d.get("imported") or {}).items():
        if isinstance(v, dict) and not v.get("synced") and v.get("container") and Path(v.get("dir") or "").is_dir():
            _imported[m] = {"dir": Path(v["dir"]), "container": v["container"], "synced": False,
                            "meta": v.get("meta") or {}}
    if isinstance(d.get("share"), dict):
        _share.update(d["share"])
    cur = d.get("current")
    if cur not in _imported:
        return
    for m, v in _imported.items():
        r = client.post("/import", params={"path": v["container"]}, timeout=300)
        if r.status_code >= 400:
            print(f"session: {v['container']} not imported again: {r.text[:200]}")
    try:
        switch_model(cur)
        print(f"session: {cur} open again (resumed)")
    except HTTPException as e:
        print(f"session: {cur} not opened again: {e.detail}")


def share_suggestion() -> dict:
    """What "Share in the lobby" would show for the open model: the importer's title and source, else its name."""
    m = model()
    imp = _imported.get(m) or {}
    meta = imp.get("meta") or {}
    return {"model": m or None, "title": meta.get("title") or (PurePosixPath(m).stem if m else ""),
            "source": meta.get("source") or "", "importer": meta.get("importer") or ""}


def share_state() -> dict:
    shared = bool(_share.get("shared")) and _share.get("model") == model()
    return {"available": LOBBY_SHARE and bool(model()), "shared": shared,
            **({k: _share.get(k) for k in ("title", "source", "importer", "at")} if shared else {}),
            "suggested": share_suggestion()}


@app.get("/api/share")
def get_share():
    return share_state()


@app.post("/api/share")
def set_share(body: dict, x_user: str | None = Header(None)):
    """{shared: true | false, title?}: show the open model on this session's lobby card, or stop showing it."""
    if not LOBBY_SHARE:
        raise HTTPException(403, "sharing in the lobby is not offered for this session")
    if not model():
        raise HTTPException(409, "no model is open")
    on = bool(body.get("shared"))
    if on:
        sug = share_suggestion()
        title = " ".join(str(body.get("title") or sug["title"]).split())[:120]
        if not title:
            raise HTTPException(400, "a title is needed")
        _share.clear()
        _share.update({"shared": True, "model": model(), "title": title, "source": sug["source"][:240],
                       "importer": sug["importer"][:80],
                       "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())})
    else:
        _share.clear()
        _share["shared"] = False
    save_session()
    who = urllib.parse.unquote(x_user) if x_user else None
    out = share_state()
    broadcast({"type": "share", "share": out, "by": who})
    return out


import_runner = importers.Runner(importers.Host(
    http=client, tool=lambda: tool(), broadcast=lambda e: broadcast(e), switch_to=_switch_imported,
    save=lambda: puppet("POST", "/save"), import_host=IMPORT_HOST, import_container=IMPORT_CONTAINER,
    sync=IMPORT_SYNC, rsync=os.environ.get("BENCHWRAP_RSYNC", "rsync"),
    history=os.environ.get("BENCHWRAP_IMPORT_HISTORY", "1").strip().lower() not in ("0", "false", "no", "off"),
    public=PUBLIC, limits=IMPORT_LIMITS))


def _importers() -> dict:
    try:
        t = tool().tool
    except httpx.HTTPError:
        t = None
    return importers.available(t)


@app.get("/api/importers")
def list_importers():
    """The importers this session offers (none unless BENCHWRAP_IMPORTERS), and the current or last job."""
    job = import_runner.job
    return {"importers": [importers.describe(x) for x in _importers().values()], "uploads": IMPORT_UPLOADS,
            "maxUpload": IMPORT_MAX_UPLOAD, "job": job.snapshot() if job else None}


@app.get("/api/importers/job")
def import_job():
    job = import_runner.job
    return {"job": job.snapshot() if job else None}


@app.post("/api/importers/job/cancel")
def cancel_import():
    job = import_runner.job
    if not job or job.finished is not None:
        raise HTTPException(409, "no import is running")
    job.cancel.set()
    return {"cancelling": job.id}


@app.post("/api/importers/{importer_id}/jobs")
async def start_import(importer_id: str, request: Request, params: str | None = None, file: str | None = None,
                       x_user: str | None = Header(None), x_client_id: str | None = Header(None),
                       x_upload_name: str | None = Header(None)):
    """Start a job. JSON body {params}; or, with a file parameter, the file itself as the body (any content type
    but JSON), the other parameters as JSON in ?params= and the file parameter's id in ?file=."""
    imp = _importers().get(importer_id)
    if imp is None:
        raise HTTPException(404, f"no importer {importer_id!r}")
    if import_runner.busy:
        raise HTTPException(409, "an import is already running in this session")
    if IMPORT_LIMIT and import_runner.count >= IMPORT_LIMIT:
        raise HTTPException(429, f"this session has made {IMPORT_LIMIT} models already")
    upload: Path | None = None
    name: str | None = None
    ctype = (request.headers.get("content-type") or "").split(";")[0].strip().lower()
    try:
        if ctype == "application/json" or not file:
            body = await request.json() if ctype == "application/json" else {}
            given = (body or {}).get("params") or {}
        else:
            if not IMPORT_UPLOADS:
                raise HTTPException(403, "uploads are not available in this session")
            spec = {p["id"]: p for p in importers.describe(imp)["params"]}
            if spec.get(file, {}).get("type") != "file":
                raise HTTPException(400, f"{file!r} is not a file parameter of this importer")
            try:
                if int(request.headers.get("content-length") or 0) > IMPORT_MAX_UPLOAD:
                    raise HTTPException(413, f"the file is larger than {IMPORT_MAX_UPLOAD // (1024 * 1024)} MB")
            except ValueError:
                raise HTTPException(400, "bad content-length") from None
            name = urllib.parse.unquote(x_upload_name or "upload")[-200:]
            suffix = "".join(c for c in Path(name).suffix[:10] if c.isalnum() or c == ".")
            fd, tmp = tempfile.mkstemp(prefix="benchwrap-upload-", suffix=suffix,
                                       dir=os.environ.get("BENCHWRAP_IMPORT_WORK") or None)
            upload = Path(tmp)
            size = 0
            digest = hashlib.sha256()
            head = b""
            with os.fdopen(fd, "wb") as f:
                async for chunk in request.stream():
                    size += len(chunk)
                    if size > IMPORT_MAX_UPLOAD:
                        raise HTTPException(413, f"the file is larger than {IMPORT_MAX_UPLOAD // (1024 * 1024)} MB")
                    if len(head) < 2048:
                        head += chunk[:2048 - len(head)]
                    digest.update(chunk)
                    f.write(chunk)
            if not size:
                raise HTTPException(400, "the file is empty")
            # the type by the content, never by the name or the Content-Type: where the parameter says what it takes
            sniffed = intake.sniff(head)
            kinds = intake.accepted_types(spec[file].get("accept") or "")
            print(f"upload importer={importer_id} user={urllib.parse.unquote(x_user or '-')[:80]!r} "
                  f"client={(x_client_id or '-')[:40]} name={name!r} size={size} sha256={digest.hexdigest()} "
                  f"type={sniffed} verdict={'ok' if not kinds or sniffed in kinds else 'refused'}", flush=True)
            if kinds and sniffed not in kinds:
                raise HTTPException(415, f"the file is not a {' or '.join(sorted(kinds)).upper()} by its content")
            given = json.loads(params) if params else {}
        if not isinstance(given, dict):
            raise HTTPException(400, "params: an object expected")
        checked = importers.check_params(imp, given, upload is not None)
        user = urllib.parse.unquote(x_user) if x_user else None
        job = import_runner.start(imp, checked, user, x_client_id, upload, name, IMPORT_TIMEOUT)
    except importers.ImportFailed as e:
        if upload:
            upload.unlink(missing_ok=True)
        raise HTTPException(400, str(e)) from None
    except (HTTPException, ValueError):
        if upload:
            upload.unlink(missing_ok=True)
        raise
    return {"job": job.snapshot()}


# ---------------------------------------------------------------- download (BENCHWRAP_DOWNLOAD, download.py)

_download_lock = threading.Lock()


@app.get("/api/model/download")
def download_model():
    """The open model's project as a zip (saved first), to import into the desktop tool."""
    if not DOWNLOAD:
        raise HTTPException(403, "downloads are not enabled for this session")
    d = model_dir()
    if d is None or not d.is_dir():
        raise HTTPException(404, "the open model's files are not on this server")
    if not _download_lock.acquire(timeout=60):
        raise HTTPException(429, "another download is being prepared; try again")
    try:
        puppet("POST", "/save")
        if _imported.get(model(), {}).get("synced"):
            import_runner.pull(d)
        top = PurePosixPath(model().lstrip("/")).parts[0]
        fd, tmp = tempfile.mkstemp(prefix="benchwrap-download-", suffix=".zip")
        os.close(fd)
        try:
            info = download.write_zip(d, Path(tmp), top, DOWNLOAD_MAX)
        except download.TooLarge as e:
            os.unlink(tmp)
            raise HTTPException(413, str(e)) from None
        except Exception:
            os.unlink(tmp)
            raise
    finally:
        _download_lock.release()
    from fastapi.responses import FileResponse
    from starlette.background import BackgroundTask

    safe = re.sub(r"[^A-Za-z0-9_.-]+", "_", top) or "model"
    return FileResponse(tmp, media_type="application/zip", filename=f"{safe}.zip",
                        headers={"X-Files": str(info["files"]), "Cache-Control": "no-store"},
                        background=BackgroundTask(os.unlink, tmp))


def reselect(reopen: bool = True) -> None:
    """The puppet restarted (maybe as a newer image): read its capabilities again, and open the model again."""
    global _adapter
    _adapter = None
    if reopen:
        def retry() -> None:
            for _ in range(100):
                if ensure_open():
                    return
                time.sleep(3)

        threading.Thread(target=retry, daemon=True).start()


@app.on_event("startup")
async def start_feed() -> None:
    global _loop
    _loop = asyncio.get_running_loop()
    asyncio.create_task(open_when_up())
    asyncio.create_task(feed_loop())
    asyncio.create_task(historian.run())
    await asyncio.to_thread(tag_original)
    asyncio.create_task(presence_reaper())
    if ASSISTANT:  # load the language model before the first question (not when it is warm or was asked recently)
        asyncio.create_task(prewarm())


async def prewarm() -> None:
    what = await asyncio.to_thread(agent.prewarm, os.environ.get("BENCHWRAP_PREWARM_STAMP"))
    print(f"assistant pre-warm: {what}", flush=True)


PUBLIC_MAX_SUBSCRIBERS = 200
PUBLIC_MAX_PEERS = 300
PUBLIC_MAX_LOCKS = 2000


@app.get("/api/events")
async def events(request: Request, client: str | None = None):
    if PUBLIC and len(subscribers) >= PUBLIC_MAX_SUBSCRIBERS:
        return JSONResponse({"detail": "too many open sessions on this model"}, status_code=429)
    q: asyncio.Queue = asyncio.Queue(maxsize=1000)
    subscribers.add(q)
    q.put_nowait({"type": "presence", "peers": presence_snapshot()})
    q.put_nowait({"type": "locks", "locks": locks_snapshot()})

    async def stream():
        try:
            yield "retry: 2000\n\n"
            while not await request.is_disconnected():
                try:
                    e = await asyncio.wait_for(q.get(), timeout=15)
                    yield f"data: {json.dumps(e)}\n\n"
                except asyncio.TimeoutError:
                    yield ": ping\n\n"
        finally:
            subscribers.discard(q)
            if client and peers.pop(client, None):  # tab closed: gone right away, not after the TTL
                broadcast_presence()
                mine = [k for k, l in locks.items() if l["client"] == client]
                for k in mine:
                    locks.pop(k, None)
                if mine:
                    broadcast_locks()

    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@app.exception_handler(httpx.HTTPError)
def puppet_down(_: Request, e: httpx.HTTPError):
    return JSONResponse({"detail": "the modelling tool is not reachable" if PUBLIC else f"puppet unreachable: {e}"},
                        status_code=502)


# ---------------------------------------------------------------- public sandbox guard (BENCHWRAP_PUBLIC)

#: refused outright in public mode: the assistant unless BENCHWRAP_PUBLIC_AGENT (a language model: costs, shared GPU),
#: and importing git branches (fetches from the remote, writes files, records merges). /api/file is restricted in its
#: route.
PUBLIC_BLOCKED = ([] if PUBLIC_AGENT else [re.compile(r"^/api/agent(/|$)")]) + [
    re.compile(r"^/api/branches/?$"), re.compile(r"^/api/import(/|$)")]


#: an importer's file upload (the body is the file, not JSON; start_import enforces its own size limit)
UPLOAD_PATH = re.compile(r"^/api/importers/[^/]+/jobs$")


def _too_long(v, limit: int) -> bool:
    if isinstance(v, str):
        return len(v) > limit
    if isinstance(v, dict):
        return any(_too_long(k, limit) or _too_long(x, limit) for k, x in v.items())
    if isinstance(v, list):
        return any(_too_long(x, limit) for x in v)
    return False


class PublicGuard:
    """Pure ASGI (it must not buffer the SSE stream): refuses blocked routes, oversized headers, queries and bodies.
    A body is read once, checked (every string in its JSON at most MAX_FIELD characters) and handed on unchanged."""

    def __init__(self, inner):
        self.inner = inner

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or not PUBLIC:
            return await self.inner(scope, receive, send)

        async def refuse(status: int, detail: str):
            body = json.dumps({"detail": detail, "public": True}).encode()
            await send({"type": "http.response.start", "status": status,
                        "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode())]})
            await send({"type": "http.response.body", "body": body})

        path = scope["path"]
        if any(p.match(path) for p in PUBLIC_BLOCKED):
            return await refuse(403, "not available in the public sandbox")
        headers = dict(scope.get("headers") or [])
        if len(headers.get(b"x-user", b"")) > MAX_USER or len(headers.get(b"x-client-id", b"")) > MAX_USER:
            return await refuse(400, "name too long")
        qs = scope.get("query_string", b"")
        if len(qs) > MAX_FIELD * 3 or any(_too_long(v, MAX_FIELD) for v in urllib.parse.parse_qs(qs.decode("latin-1")).values()):
            return await refuse(413, f"query too long (at most {MAX_FIELD} characters per value)")
        if scope["method"] not in ("POST", "PUT", "PATCH"):
            return await self.inner(scope, receive, send)
        if UPLOAD_PATH.match(path) and not headers.get(b"content-type", b"").startswith(b"application/json"):
            return await self.inner(scope, receive, send)  # a file for an importer: the route streams and caps it
        try:
            if int(headers.get(b"content-length", b"0") or 0) > MAX_BODY:
                return await refuse(413, f"request too large (at most {MAX_BODY} bytes)")
        except ValueError:
            return await refuse(400, "bad content-length")
        chunks, size = [], 0
        while True:
            m = await receive()
            if m["type"] == "http.disconnect":
                return
            chunks.append(m.get("body", b""))
            size += len(chunks[-1])
            if size > MAX_BODY:
                return await refuse(413, f"request too large (at most {MAX_BODY} bytes)")
            if not m.get("more_body"):
                break
        body = b"".join(chunks)
        if body:
            try:
                parsed = json.loads(body)
            except ValueError:
                parsed = None
            if _too_long(parsed, MAX_FIELD):
                return await refuse(413, f"text too long (at most {MAX_FIELD} characters per field)")
        sent = False

        async def replay():
            nonlocal sent
            if not sent:
                sent = True
                return {"type": "http.request", "body": body, "more_body": False}
            return await receive()

        return await self.inner(scope, replay, send)


# The built web UI from this backend itself (the one-container image); a catch-all, so after every route above.
if os.environ.get("BENCHWRAP_DIST"):
    from . import webui
    webui.mount(app, os.environ["BENCHWRAP_DIST"])

app.add_middleware(PublicGuard)
# outermost (added last): it sees the public guard's refusals too
app.add_middleware(requestlog.RequestLog)
