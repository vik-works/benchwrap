# SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
#
# SPDX-License-Identifier: Apache-2.0

"""Importers: plugins that produce a new model (a project directory) from something else, e.g. a specification
document. The contract is documented in core/docs/importers.md.

A plugin is any installed distribution with an entry point in the group ``benchwrap.importers``; the entry point
names a class (instantiated without arguments), a factory function, or an instance. An importer has

    id, label, tool ("papyrus" | "capella"), description, params (a list of parameter dicts)
    run(params, ctx)        a generator: yields progress events, returns the project directory
    post_open(ctx)          optional generator: runs after the model is open, ctx.puppet set; yields progress events

Events are dicts ``{stage, status: running|done|failed|warning, message?, counts?}``. This module discovers the
plugins, checks parameters, and runs one job at a time per backend (= per session): run() in a worker thread, the
project copied to where the puppet imports projects from, imported, opened and switched to for everyone, then
post_open(). Every change of a job's state is broadcast to the session's browsers (the "import" event of /api/events).
main.py wires it to the puppet (``Host``) and mounts the routes.

Off unless BENCHWRAP_IMPORTERS is set: "on" / "all" (every installed plugin) or a comma-separated list of ids. One
importer is built in, "project-archive" (ProjectArchive: an Eclipse project as a zip, the lobby's "New model"); it is
offered only when named in the list.

The sandbox split: an importer may have prepare(params, inputs, out_dir, emit) -> {"project": <folder in out_dir>,
"meta"?: {...}} and apply(ctx) instead of run(). prepare() reads the untrusted input and runs in the sandbox (an
import-prepare job: benchwrap_jobs.runner, BENCHWRAP_JOB_RUNNER subprocess | container; no secrets, resource limits, a
wall clock, writes only into out_dir, plus an optional plan.json there); the core validates its output (no links, inside
out_dir, size and file caps, the project's name), installs and opens the project, then apply(ctx) runs in the backend
(ctx.out_dir, ctx.plan = plan.json parsed or None, ctx.puppet, ctx.model) to build what needs the open model. An
importer with run() only runs in the backend's process, as before, with a warning in the log that it is not sandboxed.
params of prepare() carry "_context": {tool, taken (project names in use), user, spec}. core/docs/security-uploads.md
has the threat model.

``python -m benchwrap.importers`` prints the installed importers as JSON (the lobby's "+" dialog lists their choices).
"""

from __future__ import annotations

import inspect
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import urllib.parse
import uuid
from dataclasses import dataclass, field
from importlib.metadata import entry_points
from pathlib import Path
from typing import Any, Callable, Iterator

import httpx

GROUP = "benchwrap.importers"
#: importers BenchWrap ships: offered only when BENCHWRAP_IMPORTERS names them
BUILTINS = {"project-archive": "benchwrap.importers:ProjectArchive"}
STATUSES = ("running", "done", "failed", "warning")
PARAM_TYPES = ("choice", "file", "text")

log = logging.getLogger("benchwrap.importers")


def _flag(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in ("1", "true", "yes", "on")


def enabled_ids() -> set[str] | None:
    """BENCHWRAP_IMPORTERS: None = off, an empty set = all installed, else these ids."""
    v = os.environ.get("BENCHWRAP_IMPORTERS", "").strip()
    if not v or v.lower() in ("0", "off", "no", "false"):
        return None
    if v.lower() in ("1", "on", "yes", "true", "all"):
        return set()
    return {x.strip() for x in v.split(",") if x.strip()}


class ImportFailed(Exception):
    """Raised by an importer (or by the core) to fail the job with a message meant for the user."""


class Cancelled(Exception):
    """The job was cancelled (the user, the time limit): raised from ctx.check() and the puppet client."""


# ---------------------------------------------------------------------------------------------------- discovery

_lock = threading.Lock()
_found: dict[str, Any] | None = None
_errors: list[str] = []


def discover(refresh: bool = False) -> dict[str, Any]:
    """id -> importer object, from every entry point of the group (loaded once). A plugin that fails to load is
    reported in the log and left out."""
    global _found
    with _lock:
        if _found is None or refresh:
            found: dict[str, Any] = {}
            _errors.clear()
            builtins = [(k, v, None) for k, v in BUILTINS.items()]
            for name, value, ep in builtins + [(ep.name, ep.value, ep) for ep in entry_points(group=GROUP)]:
                try:
                    obj = ep.load() if ep else _load_spec(value, instantiate=False)
                    if inspect.isclass(obj) or (callable(obj) and not hasattr(obj, "run")):
                        obj = obj()
                    describe(obj)  # validates
                    if obj.id in found:
                        raise ValueError(f"duplicate importer id {obj.id!r}")
                    try:
                        obj._benchwrap_spec = value  # how an isolated job loads it again (module:attribute)
                    except (AttributeError, TypeError):
                        pass
                    found[obj.id] = obj
                except Exception as e:  # noqa: BLE001 - a broken plugin must not stop the backend
                    msg = f"importer {name} ({value}): {e}"
                    _errors.append(msg)
                    print("importers:", msg)
            _found = found
        return _found


def available(tool: str | None = None) -> dict[str, Any]:
    """The importers this backend offers: installed, enabled (BENCHWRAP_IMPORTERS), for the puppet's tool."""
    ids = enabled_ids()
    if ids is None:
        return {}
    return {k: v for k, v in discover().items()
            if (k in ids if (ids or k in BUILTINS) else True)
            and (tool is None or getattr(v, "tool", None) in (tool, "*"))}


def _load_spec(spec: str, instantiate: bool = True) -> Any:
    """"module:attr.path" -> the object (a class instantiated, a factory called, when instantiate)."""
    import importlib

    mod, _, attr = spec.partition(":")
    obj: Any = importlib.import_module(mod)
    for part in attr.split("."):
        obj = getattr(obj, part)
    if instantiate and (inspect.isclass(obj) or (callable(obj) and not hasattr(obj, "run"))):
        obj = obj()
    return obj


def _params(obj: Any) -> list[dict]:
    p = getattr(obj, "params", None) or []
    return list(p() if callable(p) else p)


def describe(obj: Any) -> dict:
    """What the browser gets about an importer (and the shape check of a plugin)."""
    for a in ("id", "label", "tool"):
        if not isinstance(getattr(obj, a, None), str) or not getattr(obj, a):
            raise ValueError(f"an importer needs a string {a!r}")
    if not callable(getattr(obj, "run", None)) and not callable(getattr(obj, "prepare", None)):
        raise ValueError("an importer needs run(params, ctx), or prepare(params, inputs, out_dir, emit) and apply(ctx)")
    params = []
    files = 0
    for p in _params(obj):
        if p.get("type") not in PARAM_TYPES or not p.get("id"):
            raise ValueError(f"parameter {p.get('id')!r}: type must be one of {', '.join(PARAM_TYPES)}")
        files += p["type"] == "file"
        q = {"id": str(p["id"]), "label": str(p.get("label") or p["id"]), "type": p["type"],
             "required": bool(p.get("required", False))}
        for k in ("help", "default", "accept", "placeholder"):
            if p.get(k) is not None:
                q[k] = p[k]
        if p["type"] == "choice":
            q["choices"] = [{"value": str(c["value"]), "label": str(c.get("label") or c["value"]),
                             **({"description": str(c["description"])} if c.get("description") else {})}
                            for c in (p.get("choices") or [])]
        params.append(q)
    if files > 1:
        raise ValueError("at most one file parameter")
    return {"id": obj.id, "label": obj.label, "tool": obj.tool, "description": str(getattr(obj, "description", "") or ""),
            "params": params, "postOpen": callable(getattr(obj, "post_open", None)) or callable(getattr(obj, "apply", None)),
            "sandboxed": callable(getattr(obj, "prepare", None))}


def check_params(obj: Any, given: dict, upload: bool) -> dict:
    """The parameters as run() gets them: strings, choices among the declared values, required ones present.
    Unknown keys are refused."""
    spec = {p["id"]: p for p in describe(obj)["params"]}
    unknown = sorted(set(given) - set(spec))
    if unknown:
        raise ImportFailed(f"unknown parameter(s): {', '.join(unknown)}")
    out: dict[str, Any] = {}
    for pid, p in spec.items():
        v = given.get(pid)
        if p["type"] == "file":
            if p["required"] and not upload:
                raise ImportFailed(f"{p['label']}: a file is needed")
            continue
        if v in (None, ""):
            if p.get("default") not in (None, ""):
                v = p["default"]
            elif p["required"]:
                raise ImportFailed(f"{p['label']}: required")
            else:
                continue
        if not isinstance(v, str):
            raise ImportFailed(f"{p['label']}: a text value is expected")
        if len(v) > 2000:
            raise ImportFailed(f"{p['label']}: too long")
        if p["type"] == "choice" and v not in {c["value"] for c in p["choices"]}:
            raise ImportFailed(f"{p['label']}: not one of the choices")
        out[pid] = v
    return out


# ---------------------------------------------------------------------------------------------------- context

class PuppetClient:
    """What post_open() gets as ctx.puppet: the puppet's HTTP API with the new model's handle on every call, the
    user who started the import as the author of every change (the change feed, undo, the history)."""

    def __init__(self, http: httpx.Client, model: str, handle_params: Callable[[str], dict], user: str | None,
                 client_id: str, cancelled: Callable[[], bool]) -> None:
        self.http, self.model, self._handle, self._cancelled = http, model, handle_params, cancelled
        self.base = str(http.base_url).rstrip("/")
        self.headers = {"X-Puppet-Client": client_id, **({"X-Puppet-User": urllib.parse.quote(user)} if user else {})}

    def call(self, route: str, params: dict | None = None, body: Any = None, method: str | None = None,
             timeout: float = 300) -> Any:
        """One request: GET, or POST when there is a body (JSON); returns the JSON answer. Raises on HTTP errors."""
        if self._cancelled():
            raise Cancelled("cancelled")
        import json as _json

        q = {**self._handle(self.model), **(params or {})}
        content = None if body is None else _json.dumps(body).encode()
        headers = {**self.headers, **({"Content-Type": "application/json"} if content else {})}
        r = self.http.request(method or ("POST" if body is not None else "GET"), route, params=q, content=content,
                              headers=headers, timeout=timeout)
        if r.status_code >= 400:
            try:
                detail = r.json().get("error", r.text)
            except ValueError:
                detail = r.text
            raise RuntimeError(f"{route}: {r.status_code} {str(detail)[:300]}")
        return _json.loads(r.text, strict=False) if r.content else {}

    def post(self, route: str, **params: Any) -> Any:
        return self.call(route, params, method="POST")


@dataclass
class ImportContext:
    """What run() and post_open() get. run(): work_dir, upload, log, cancelled(); post_open() additionally:
    puppet, model, project_dir."""
    work_dir: Path
    log: logging.Logger
    tool: str
    user: str | None = None
    upload: Path | None = None
    upload_name: str | None = None
    #: the importer's own state from run() to post_open()
    state: dict = field(default_factory=dict)
    #: what the session may show about the model (set in run()): "title" (e.g. the document's subject), "source"
    #: (the document it came from); the workbench offers it for "Share in the lobby"
    meta: dict = field(default_factory=dict)
    puppet: PuppetClient | None = None
    model: str | None = None
    project_dir: Path | None = None
    #: the sandbox split: prepare()'s output directory and its plan.json (parsed), for apply()
    out_dir: Path | None = None
    plan: Any = None
    _cancel: threading.Event = field(default_factory=threading.Event)
    _taken: Callable[[], set[str]] = field(default=lambda: set())

    def cancelled(self) -> bool:
        return self._cancel.is_set()

    def check(self) -> None:
        """Raise Cancelled if the job was cancelled (call it between steps of a long stage)."""
        if self._cancel.is_set():
            raise Cancelled("cancelled")

    def free_project_name(self, base: str, spaces: bool = False) -> str:
        """base, or base-2, base-3 …: an Eclipse project name not yet used in the puppet's workspace or the import
        directory (two projects of one name cannot be in one workspace). spaces: keep spaces (not at either end)."""
        base = (re.sub(r"[^A-Za-z0-9_. -]+", "", base).strip(" ") if spaces else re.sub(r"[^A-Za-z0-9_.-]+", "", base)) or "Model"
        taken = {t.lower() for t in self._taken()}
        name, n = base, 1
        while name.lower() in taken:
            n += 1
            name = f"{base}-{n}"
        return name


# ---------------------------------------------------------------------------------------------------- jobs

@dataclass
class Host:
    """What the job runner needs from the backend (main.py)."""
    http: httpx.Client
    tool: Callable[[], Any]  # the adapter: .tool, .handle_params(model), .root_models(http)
    broadcast: Callable[[dict], None]  # thread-safe
    switch_to: Callable[..., dict]  # (model handle, host dir or None, container path, meta) -> result
    save: Callable[[], Any]
    import_host: Path  # where the puppet imports projects from (host side)
    import_container: str  # the same directory as the puppet sees it
    sync: str | None = None  # an rsync destination mirroring import_host, when the puppet runs elsewhere
    rsync: str = "rsync"
    history: bool = True  # git-init an imported project (local only), so the historian commits its changes
    public: bool = False
    limits: Any = None  # benchwrap_jobs.runner.JobLimits of a prepare() job
    runner: Any = None  # a benchwrap_jobs Runner (default: get_runner(), BENCHWRAP_JOB_RUNNER)


class Job:
    def __init__(self, importer: Any, user: str | None, client: str | None) -> None:
        self.id = uuid.uuid4().hex[:10]
        self.importer = importer
        self.user = user
        self.client = client
        self.state = "running"  # running | opening | post | done | failed | cancelled
        self.events: list[dict] = []
        self.error: str | None = None
        self.model: str | None = None
        self.project: str | None = None
        self.meta: dict = {}
        self.started = time.time()
        self.finished: float | None = None
        self.cancel = threading.Event()

    def snapshot(self) -> dict:
        return {"id": self.id, "importer": self.importer.id, "label": self.importer.label, "user": self.user,
                "state": self.state, "events": self.events, "error": self.error, "model": self.model,
                "project": self.project, "meta": self.meta, "started": self.started, "finished": self.finished}


def _clean_event(e: Any, phase: str) -> dict:
    if not isinstance(e, dict):
        raise ImportFailed(f"the importer yielded {type(e).__name__}, not an event dict")
    stage = str(e.get("stage") or "").strip()[:120]
    status = e.get("status") or "running"
    if not stage or status not in STATUSES:
        raise ImportFailed(f"bad event from the importer: {str(e)[:200]}")
    out = {"stage": stage, "status": status, "phase": phase, "time": time.time()}
    if e.get("message"):
        out["message"] = str(e["message"])[:4000]
    counts = e.get("counts")
    if isinstance(counts, dict):
        out["counts"] = {str(k)[:80]: (v if isinstance(v, (int, float)) and not isinstance(v, bool) else str(v)[:200])
                         for k, v in list(counts.items())[:40]}
    return out


class Runner:
    """One job at a time (per backend, i.e. per session)."""

    def __init__(self, host: Host) -> None:
        self.host = host
        self.job: Job | None = None
        self.count = 0  # jobs started since the backend started (the public cap)
        self._lock = threading.Lock()

    @property
    def busy(self) -> bool:
        return self.job is not None and self.job.finished is None

    def start(self, importer: Any, params: dict, user: str | None, client: str | None,
              upload: Path | None = None, upload_name: str | None = None, timeout: float = 1800) -> Job:
        with self._lock:
            if self.busy:
                raise ImportFailed("an import is already running in this session")
            job = Job(importer, user, client)
            self.job = job
            self.count += 1
        threading.Thread(target=self._run, args=(job, params, upload, upload_name), daemon=True,
                         name=f"import-{job.id}").start()
        if timeout:
            t = threading.Timer(timeout, lambda: (job.finished is None and job.cancel.set()))
            t.daemon = True
            t.start()
        return job

    # -------------------------------------------------------------- the job

    def _emit(self, job: Job, e: dict) -> None:
        # one row per stage: a later event of the same stage (and phase) replaces it
        for i, old in enumerate(job.events):
            if old["stage"] == e["stage"] and old["phase"] == e["phase"]:
                if "counts" not in e and "counts" in old and e["status"] != "running":
                    e = {**e, "counts": old["counts"]}
                job.events[i] = e
                break
        else:
            job.events.append(e)
        self._send(job)

    def _send(self, job: Job) -> None:
        try:
            self.host.broadcast({"type": "import", "job": job.snapshot()})
        except Exception as ex:  # noqa: BLE001
            print("importers: broadcast:", ex)

    def _drive(self, job: Job, gen: Any, phase: str) -> Any:
        """Iterate an importer generator (or take a plain return value), emitting its events; the generator's
        return value is returned. A failed event ends the job."""
        if not inspect.isgenerator(gen):
            return gen
        try:
            while True:
                if job.cancel.is_set():
                    gen.close()
                    raise Cancelled("cancelled")
                try:
                    e = next(gen)
                except StopIteration as stop:
                    return stop.value
                ev = _clean_event(e, phase)
                self._emit(job, ev)
                if ev["status"] == "failed":
                    gen.close()
                    raise ImportFailed(f"{ev['stage']}: {ev.get('message') or 'failed'}")
        finally:
            gen.close()

    def _core(self, job: Job, stage: str, status: str, message: str | None = None, counts: dict | None = None) -> None:
        self._emit(job, _clean_event({"stage": stage, "status": status, "message": message, "counts": counts},
                                     "open"))

    def _taken(self) -> set[str]:
        names = set()
        try:
            names |= {m["project"] for m in self.host.tool().root_models(self.host.http)}
        except Exception:  # noqa: BLE001
            pass
        if self.host.import_host.is_dir():
            names |= {p.name for p in self.host.import_host.iterdir()}
        return names

    def _run(self, job: Job, params: dict, upload: Path | None, upload_name: str | None) -> None:
        imp = job.importer
        work = Path(tempfile.mkdtemp(prefix=f"benchwrap-import-{job.id}-",
                                     dir=os.environ.get("BENCHWRAP_IMPORT_WORK") or None))
        logger = logging.getLogger(f"benchwrap.importers.{imp.id}")
        tool = imp.tool
        if tool == "*":  # an importer for any tool (the project archive): the puppet's
            try:
                tool = self.host.tool().tool
            except Exception:  # noqa: BLE001
                tool = "*"
        ctx = ImportContext(work_dir=work, log=logger, tool=tool, user=job.user, upload=upload,
                            upload_name=upload_name, _cancel=job.cancel, _taken=self._taken)
        self._send(job)
        try:
            if callable(getattr(imp, "prepare", None)):
                produced = self._prepare(job, imp, params, ctx)
            else:
                log.warning("importer %s is not sandboxed: its run() reads the input in the backend's process", imp.id)
                produced = self._drive(job, imp.run(params, ctx), "run")
            if job.cancel.is_set():
                raise Cancelled("cancelled")
            if not produced:
                raise ImportFailed("the importer produced no project")
            job.state = "opening"
            job.meta = _clean_meta(ctx.meta)
            model, dest, container = self._install(job, Path(produced))
            ctx.model, ctx.project_dir = model, dest
            post = getattr(imp, "apply", None) if callable(getattr(imp, "prepare", None)) else None
            post = post if callable(post) else getattr(imp, "post_open", None)
            if callable(post):
                job.state = "post"
                ctx.puppet = PuppetClient(self.host.http, model, self.host.tool().handle_params, job.user,
                                          f"importer-{job.id}", job.cancel.is_set)
                self._send(job)
                self._drive(job, post(ctx), "post")
                try:
                    self.host.save()
                except Exception as ex:  # noqa: BLE001 - the model is open; saving is the historian's job too
                    print("importers: save after post_open:", ex)
            job.state = "done"
        except Cancelled:
            job.state, job.error = "cancelled", "cancelled"
        except ImportFailed as e:
            job.state, job.error = "failed", str(e)
        except Exception as e:  # noqa: BLE001 - a plugin's bug is the job's failure, not the backend's
            traceback.print_exc()
            job.state, job.error = "failed", f"{type(e).__name__}: {e}" if not self.host.public else str(e)[:500]
        finally:
            job.finished = time.time()
            for ev in job.events:  # a stage left running when the job ended
                if ev["status"] == "running":
                    ev["status"] = "failed" if job.state in ("failed", "cancelled") else "done"
            self._send(job)
            if not _flag("BENCHWRAP_IMPORT_KEEP_WORK"):
                shutil.rmtree(work, ignore_errors=True)
            if upload:
                try:
                    upload.unlink()
                except OSError:
                    pass

    def _prepare(self, job: Job, imp: Any, params: dict, ctx: ImportContext) -> Path | None:
        """prepare() in the sandbox (an import-prepare job): its events emitted as they come, a cancel stops it, its
        output validated here (it is untrusted)."""
        from benchwrap_jobs.runner import JobLimits, JobSpec, get_runner

        limits = self.host.limits or JobLimits(memory_mb=6144, cpu_s=1800, wall_s=1830, output_mb=4096, files=20000)
        out = Path(ctx.work_dir) / "out"
        context = {"tool": ctx.tool, "taken": sorted(self._taken()), "user": ctx.user,
                   "spec": getattr(imp, "_benchwrap_spec", None) or f"{type(imp).__module__}:{type(imp).__qualname__}"}
        spec = JobSpec("import-prepare", imp.id, {**params, "_context": context},
                       [str(ctx.upload)] if ctx.upload else [], limits)

        def on_event(e):
            ev = _clean_event(e, "run")
            self._emit(job, ev)
            if ev["status"] == "failed":
                raise ImportFailed(f"{ev['stage']}: {ev.get('message') or 'failed'}")

        runner = self.host.runner or get_runner(sys_path=[p for p in sys.path if p], cancelled=job.cancel.is_set)
        if getattr(runner, "cancelled", None) is None:
            runner.cancelled = job.cancel.is_set
        r = runner.run(spec, out, on_event)
        if r.cancelled:
            raise Cancelled("cancelled")
        if not r.ok:
            raise ImportFailed(r.reason or "the importer's prepare phase failed")
        name = r.data.get("project")
        if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9_.-](?:[A-Za-z0-9_. -]{0,78}[A-Za-z0-9_.-])?", name) \
                or name in (".", ".."):
            raise ImportFailed("the importer's prepare phase named no usable project folder")
        project = out / name
        if not project.is_dir() or project.is_symlink():
            raise ImportFailed("the importer's prepare phase wrote no project folder")
        if isinstance(r.data.get("meta"), dict):
            ctx.meta.update({k: v for k, v in r.data["meta"].items() if isinstance(k, str) and isinstance(v, str)})
        ctx.out_dir = out
        plan = out / "plan.json"
        if plan.is_file() and not plan.is_symlink() and plan.stat().st_size <= 64 * 1024 * 1024:
            try:
                ctx.plan = json.loads(plan.read_text(encoding="utf-8"))
            except ValueError:
                raise ImportFailed("the importer's plan.json is not JSON") from None
        return project

    def _install(self, job: Job, produced: Path) -> tuple[str, Path, str]:
        """Copy the produced project to the import directory (and to the puppet's host), import it, open it, switch
        the session to it."""
        h = self.host
        what = "Open in the modelling tool"
        self._core(job, what, "running", "copying the project")
        if not (produced / ".project").is_file():
            raise ImportFailed(f"the importer's project has no .project file ({produced.name})")
        name = _project_name(produced) or produced.name
        if not re.fullmatch(r"[A-Za-z0-9_.-](?:[A-Za-z0-9_. -]{0,78}[A-Za-z0-9_.-])?", name):
            raise ImportFailed(f"project name {name!r}: letters, digits, '_', '.', '-' and inner spaces only")
        for q in [produced, *produced.rglob("*")]:  # files and directories only: a link could point anywhere
            if q.is_symlink() or not (q.is_file() or q.is_dir()):
                raise ImportFailed(f"the importer's project has a link or a special file ({q.relative_to(produced)})")
        if name.lower() in {t.lower() for t in self._taken()}:
            raise ImportFailed(f"a project {name!r} is already in the workspace (use ctx.free_project_name)")
        dest = h.import_host / name
        h.import_host.mkdir(parents=True, exist_ok=True)
        shutil.copytree(produced, dest, symlinks=False)
        files = sum(1 for p in dest.rglob("*") if p.is_file())
        if h.sync:
            self._core(job, what, "running", "sending the project to the modelling tool's host")
            r = subprocess.run([h.rsync, "-a", f"{dest}", f"{h.sync.rstrip('/')}/"], capture_output=True, text=True,
                               timeout=600)
            if r.returncode != 0:
                raise ImportFailed(f"copying the project to {h.sync}: {r.stderr.strip()[:300]}")
        elif h.history:
            _git_init(dest, job.user, f"Import {job.importer.label}")
        container = f"{h.import_container.rstrip('/')}/{name}"
        self._core(job, what, "running", "importing the project")
        r = h.http.post("/import", params={"path": container}, timeout=300)
        if r.status_code >= 400:
            raise ImportFailed(f"the modelling tool refused the project: {r.text[:300]}")
        d = r.json()
        models = d.get("models") or d.get("airds") or []
        if not models:
            raise ImportFailed("the imported project has no model the tool can open")
        model = next((m for m in models if Path(m).stem == name), models[0])
        self._core(job, what, "running", f"opening {Path(model).name}")
        h.switch_to(model, None if h.sync else dest, container, {**job.meta, "importer": job.importer.label})
        job.model, job.project = model, name
        self._core(job, what, "done", f"{Path(model).name} is open for everyone in this session",
                   {"files": files, "project": name})
        return model, dest, container

    # -------------------------------------------------------------- download support

    def pull(self, dest: Path) -> None:
        """A synced import's files back from the puppet's host (they are saved there)."""
        h = self.host
        if not h.sync:
            return
        r = subprocess.run([h.rsync, "-a", "--delete", f"{h.sync.rstrip('/')}/{dest.name}/", f"{dest}/"],
                           capture_output=True, text=True, timeout=600)
        if r.returncode != 0:
            raise RuntimeError(f"fetching the project from {h.sync}: {r.stderr.strip()[:300]}")


def _clean_meta(meta: Any) -> dict:
    """ctx.meta as plain short strings (title, source)."""
    if not isinstance(meta, dict):
        return {}
    return {k: " ".join(str(meta[k]).split())[:limit] for k, limit in (("title", 120), ("source", 240))
            if meta.get(k) and str(meta[k]).strip()}


def _project_name(d: Path) -> str | None:
    m = re.search(r"<name>\s*([^<]+?)\s*</name>", (d / ".project").read_text(encoding="utf-8", errors="replace"))
    return m.group(1) if m else None


def _git_init(d: Path, user: str | None, message: str) -> None:
    """A git working tree for the historian (as the lobby does for a model copy without one)."""
    author = user or "Import"
    from .historian import slug

    env = {**os.environ, "GIT_AUTHOR_NAME": author, "GIT_AUTHOR_EMAIL": f"{slug(author)}@puppet.local",
           "GIT_COMMITTER_NAME": "BenchWrap", "GIT_COMMITTER_EMAIL": "benchwrap@benchwrap.local"}
    (d / ".gitattributes").write_text("".join(f"*.{e} text eol=lf\n" for e in (
        "capella", "capellafragment", "aird", "afm", "uml", "notation", "di")))
    for step in (["init", "-q", "-b", "main"], ["add", "-A"], ["commit", "-qm", message]):
        r = subprocess.run(["git", "-C", str(d), *step], capture_output=True, text=True, env=env)
        if r.returncode != 0:
            print(f"importers: git {step[0]} in {d}: {r.stderr.strip()}")
            return


# ---------------------------------------------------------------------------------------------------- isolated child

# ---------------------------------------------------------------------------------------------------- built in

class ProjectArchive:
    """An Eclipse modelling project as a zip (Capella or Papyrus, whatever the puppet is): checked (archive.inspect),
    unpacked as it is (archive.extract), opened; then its diagrams are counted. The lobby's "New model" hands its
    uploads to it."""
    id = "project-archive"
    label = "Eclipse modelling project (.zip)"
    tool = "*"
    description = ("A Capella or Papyrus project, zipped (in the tool: File > Export > General > Archive File): "
                   "checked, unpacked and opened as it is.")
    params = [{"id": "archive", "type": "file", "label": "Project archive (.zip)", "required": True,
               "accept": ".zip,application/zip"}]

    @staticmethod
    def prepare(params: dict, inputs: list, out_dir: Path, emit) -> dict:
        """In the sandbox (benchwrap_jobs.worker maps "project-archive" to the same function)."""
        from benchwrap_jobs.archive import prepare_project

        return prepare_project(params, inputs, out_dir, emit)

    def apply(self, ctx: Any):
        yield from self.post_open(ctx)

    def post_open(self, ctx: Any):
        yield {"stage": "Diagrams", "status": "running", "message": "the model's diagrams and tables"}
        try:
            items = ctx.puppet.call("/diagrams")
        except Exception as e:  # noqa: BLE001 - the model is open all the same
            yield {"stage": "Diagrams", "status": "warning", "message": f"not listed: {e}"}
            return
        items = items if isinstance(items, list) else (items or {}).get("diagrams") or []
        diagrams = sum(1 for d in items if isinstance(d, dict) and d.get("diagram", True))
        yield {"stage": "Diagrams", "status": "done", "counts": {"diagrams": diagrams, "tables": len(items) - diagrams}}


if __name__ == "__main__":  # python -m benchwrap.importers: the installed importers, as JSON (the lobby asks)
    _out, sys.stdout = sys.stdout, sys.stderr  # a plugin's prints while loading go to stderr
    try:
        _items = [describe(x) for x in discover().values()]
    finally:
        sys.stdout = _out
    print(json.dumps({"importers": _items, "errors": _errors}))
