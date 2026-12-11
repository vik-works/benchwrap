# SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
#
# SPDX-License-Identifier: Apache-2.0

"""An importer's job split in two (core/docs/importers.md, "Sandboxed importers"): prepare() in the job sandbox,
apply() in the backend.

When the importer has both ``prepare(params, inputs, out_dir, emit) -> dict`` and ``apply(ctx)``, importers.Runner
calls this module instead of run() and post_open(). BENCHWRAP_JOB_RUNNER picks the sandbox: subprocess (the default)
or container (benchwrap_jobs.runner.get_runner); "none" runs a split importer's run() in the backend instead, if it has
one (development only).

- ``prepare_in_sandbox``: one extra first stage, "Sandbox: checking in an isolated container" (or "… process"), with
  its duration; an import-prepare JobSpec (the importer's parameters plus the reserved ``_upload_name`` (the browser's
  file name), ``_taken`` (project names in use), ``_tool``, ``_user`` and ``_spec`` (where the backend found the
  importer, module:attribute), the upload as the only input, the limits below) run by the runner into <work>/out; the importer's events as they come; then
  the trusted side's checks: validate_output (no links, no special files, nothing outside, size and file caps), the
  answer's shape (``project``: one folder of out/ with a .project; ``meta``: short strings). A refusal or a limit is
  the job's error, worded for the person ("limit reached: memory (4096 MB)").
- the core installs and opens out/<project> as it does a run()'s project;
- ``apply``: ``apply(ctx)`` with ctx.out_dir, ctx.plan (out/plan.json parsed, or None), ctx.puppet, ctx.model,
  ctx.project_dir, ctx.emit / ctx.check / ctx.cancelled, ctx.log, ctx.meta; a generator's events are taken as well.

Limits (environment): BENCHWRAP_IMPORT_JOB_MEMORY_MB (4096), BENCHWRAP_IMPORT_JOB_CPU_S (1200),
BENCHWRAP_IMPORT_JOB_WALL_S (1500, at most the job's own timeout), BENCHWRAP_IMPORT_JOB_OUTPUT_MB (1024),
BENCHWRAP_IMPORT_JOB_FILES (20000).
"""

from __future__ import annotations

import inspect
import json
import logging
import os
from pathlib import Path
import re
import sys
import time
from dataclasses import dataclass, field
from typing import Any, Callable

log = logging.getLogger("benchwrap.import_sandbox")

PLAN_MAX = 64 * 1024 * 1024


def _jobs():
    """benchwrap_jobs (core/jobs), importable from the backend."""
    root = str(Path(__file__).resolve().parents[3] / "jobs")
    if root not in sys.path and Path(root).is_dir():
        sys.path.append(root)
    from benchwrap_jobs import runner

    return runner


def runner_kind() -> str | None:
    """subprocess (the default) | container; None for "none" / "off" (development: a split importer's run())."""
    v = (os.environ.get("BENCHWRAP_JOB_RUNNER") or "subprocess").strip().lower()
    return None if v in ("none", "off", "0", "no") else v


def wanted(importer: Any) -> bool:
    """The importer is split into prepare and apply (and the sandbox is not switched off for one that also has run())."""
    split = callable(getattr(importer, "prepare", None)) and callable(getattr(importer, "apply", None))
    return split and (bool(runner_kind()) or not callable(getattr(importer, "run", None)))


def stage_name(runner: Any = None) -> str:
    container = type(runner).__name__ == "ContainerRunner" if runner is not None else runner_kind() == "container"
    return "Sandbox: checking in an isolated container" if container else "Sandbox: checking in an isolated process"


def make_runner(job: Any) -> Any:
    """The runner BENCHWRAP_JOB_RUNNER names (the worker of a subprocess finds plugins on the backend's sys.path)."""
    return _jobs().get_runner(sys_path=[p for p in sys.path if p], cancelled=job.cancel.is_set)


def limits(timeout: float | None):
    r = _jobs()
    e = os.environ.get
    wall = float(e("BENCHWRAP_IMPORT_JOB_WALL_S") or 1500)
    if timeout:
        wall = min(wall, float(timeout))
    return r.JobLimits(memory_mb=int(e("BENCHWRAP_IMPORT_JOB_MEMORY_MB") or 4096),
                       cpu_s=int(e("BENCHWRAP_IMPORT_JOB_CPU_S") or 1200), wall_s=wall,
                       output_mb=int(e("BENCHWRAP_IMPORT_JOB_OUTPUT_MB") or 1024),
                       files=int(e("BENCHWRAP_IMPORT_JOB_FILES") or 20000))


def _str_dict(d: Any, keys: dict[str, int]) -> dict:
    if not isinstance(d, dict):
        return {}
    return {k: str(d[k])[:n] for k, n in keys.items() if isinstance(d.get(k), str) and d[k].strip()}


def prepare_in_sandbox(r: Any, job: Any, imp: Any, params: dict, ctx: Any, timeout: float | None = None,
                       runner: Any = None) -> tuple[Path, Path, dict]:
    """The prepare phase through the runner (r: importers.Runner, for its events). Returns (project dir, out dir,
    the answer's data). Raises importers.ImportFailed / Cancelled."""
    from .importers import Cancelled, ImportFailed, _clean_event

    jobs = _jobs()
    preset = runner or getattr(r.host, "runner", None)
    run = preset or make_runner(job)
    stage = stage_name(preset)
    t0 = time.monotonic()
    r._emit(job, _clean_event({"stage": stage, "status": "running"}, "run"))
    out = Path(ctx.work_dir) / "out"
    lim = getattr(r.host, "limits", None) or limits(timeout)
    where = getattr(imp, "_benchwrap_spec", None) or f"{type(imp).__module__}:{type(imp).__qualname__}"
    spec = jobs.JobSpec(kind="import-prepare", importer=imp.id,
                        params={**params, "_upload_name": ctx.upload_name or None, "_taken": sorted(r._taken()),
                                "_tool": ctx.tool, "_user": ctx.user, "_spec": where},
                        inputs=[str(ctx.upload)] if ctx.upload else [], limits=lim)

    def on_event(e: Any) -> None:
        ev = _clean_event(e, "run")
        r._emit(job, ev)
        if ev["status"] == "failed":
            raise ImportFailed(f"{ev['stage']}: {ev.get('message') or 'failed'}")

    def done(status: str, message: str | None = None) -> None:
        r._emit(job, _clean_event({"stage": stage, "status": status, "message": message,
                                   "counts": {"s": round(time.monotonic() - t0, 1)}}, "run"))

    if getattr(run, "cancelled", None) is None:
        run.cancelled = job.cancel.is_set
    try:
        res = run.run(spec, out, on_event)
    except ImportFailed as e:
        done("failed", str(e))
        raise
    if res.cancelled or job.cancel.is_set():
        done("failed", "cancelled")
        raise Cancelled("cancelled")
    if not res.ok:
        reason = (res.reason or "the import stopped")[:2000]
        done("failed", reason)
        raise ImportFailed(reason)
    try:  # once more here: whatever the runner did, out/ is checked on the trusted side
        jobs.validate_output(out, lim)
    except jobs.OutputRejected as e:
        done("failed", str(e))
        raise ImportFailed(str(e)) from None
    data = res.data if isinstance(res.data, dict) else {}
    name = data.get("project")
    if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9_.-](?:[A-Za-z0-9_. -]{0,78}[A-Za-z0-9_.-])?", name) \
            or name in (".", ".."):
        done("failed", "the importer answered something malformed")
        raise ImportFailed("the importer's prepare phase answered something malformed (project)")
    project = out / name
    if not project.is_dir() or project.is_symlink() or not (project / ".project").is_file():
        done("failed", f"no project {name!r} in its output")
        raise ImportFailed(f"the importer's output has no project {name!r}")
    ctx.meta.update(_str_dict(data.get("meta"), {"title": 400, "source": 800}))
    done("done", "no network, no access to the session")
    log.info("job %s: prepare of %s in %.1f s, project %s", job.id, imp.id, time.monotonic() - t0, name)
    return project, out, data


@dataclass
class ApplyContext:
    """What apply(ctx) gets."""
    out_dir: Path
    plan: Any
    puppet: Any
    model: str
    project_dir: Path
    emit: Callable[[dict], None]
    check: Callable[[], None]
    cancelled: Callable[[], bool]
    log: logging.Logger
    tool: str
    user: str | None = None
    data: dict = field(default_factory=dict)
    meta: dict = field(default_factory=dict)
    state: dict = field(default_factory=dict)


def apply(r: Any, job: Any, imp: Any, ctx: Any, out: Path, data: dict) -> None:
    """apply(ctx) in the backend; ctx (the job's ImportContext) has puppet, model and project_dir set."""
    from .importers import ImportFailed, _clean_event

    plan = None
    p = out / "plan.json"
    if p.is_file() and not p.is_symlink() and p.stat().st_size <= PLAN_MAX:
        try:
            plan = json.loads(p.read_text(encoding="utf-8"))
        except ValueError:
            plan = None

    def emit(e: Any) -> None:
        ev = _clean_event(e, "post")
        r._emit(job, ev)
        if ev["status"] == "failed":
            raise ImportFailed(f"{ev['stage']}: {ev.get('message') or 'failed'}")

    actx = ApplyContext(out_dir=out, plan=plan, puppet=ctx.puppet, model=ctx.model, project_dir=ctx.project_dir,
                        emit=emit, check=ctx.check, cancelled=ctx.cancelled, log=ctx.log, tool=ctx.tool, user=ctx.user,
                        data=data, meta=ctx.meta, state=ctx.state)
    res = imp.apply(actx)
    if inspect.isgenerator(res):
        r._drive(job, res, "post")
