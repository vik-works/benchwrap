# SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
#
# SPDX-License-Identifier: Apache-2.0

"""The sandbox's side of a job (runner.py has the contract): ``python -m benchwrap_jobs.worker``.

Reads the spec (JSON on stdin, else /job/spec.json), writes only into the out directory (BENCHWRAP_JOB_OUT, default
/job/out), prints JSON lines on stdout: {"type": "event", ...} per progress event and exactly one {"type": "result",
"ok", "reason", "data"}. A job's own prints go to stderr. Errors become reasons a person can read ("limit reached:
memory", the archive's refusal, the importer's message); a stack trace goes to stderr only.

Kinds: inspect-archive (archive.inspect of input 0; params: limits, rules), extract-archive (inspect, then extract
the project into out/; params: limits, rules, name), import-prepare (the importer's prepare(params, inputs, out_dir,
emit) -> dict with at least "project": the folder it wrote in out/; "project-archive" is built in:
archive.prepare_project; others come from the benchwrap.importers entry points).
"""

from __future__ import annotations

import importlib
import inspect
import json
import logging
import os
from pathlib import Path
import sys
import traceback

BUILTINS = {"project-archive": "benchwrap_jobs.archive:prepare_project"}


class Refused(Exception):
    """A job's refusal: reason for the person, data for the caller."""

    def __init__(self, reason: str, data: dict | None = None):
        super().__init__(reason)
        self.reason, self.data = reason, data or {}


def _load(spec: str):
    mod, _, attr = spec.partition(":")
    obj = importlib.import_module(mod)
    for part in attr.split("."):
        obj = getattr(obj, part)
    return obj


def importer_prepare(importer_id: str, spec: str | None = None):
    """The prepare function of an importer: built in, or an entry point of the group benchwrap.importers (a class is
    instantiated without arguments)."""
    if importer_id in BUILTINS:
        return _load(BUILTINS[importer_id])
    from importlib.metadata import entry_points

    for ep in entry_points(group="benchwrap.importers"):
        if ep.name == importer_id:
            obj = ep.load()
            if inspect.isclass(obj) or (callable(obj) and not hasattr(obj, "run") and not hasattr(obj, "prepare")):
                obj = obj()
            if not callable(getattr(obj, "prepare", None)):
                raise Refused(f"the importer {importer_id!r} has no prepare phase")
            return obj.prepare
    if spec and ":" in spec:  # the backend's own record of where the importer lives (it found it there)
        obj = _load(spec)
        if inspect.isclass(obj):
            obj = obj()
        if callable(getattr(obj, "prepare", None)):
            return obj.prepare
    raise Refused(f"no importer {importer_id!r} is installed")


def run_job(spec: dict, out_dir: Path, emit) -> dict:
    from . import archive

    kind = spec.get("kind")
    params = spec.get("params") or {}
    inputs = [Path(p) for p in spec.get("inputs") or []]
    if kind in ("inspect-archive", "extract-archive"):
        if not inputs:
            raise Refused("no archive was given")
        limits = archive.Limits(**(params.get("limits") or {}))
        try:
            p = archive.inspect(inputs[0], limits, params.get("rules") or None)
            if kind == "inspect-archive":
                return p.to_job_data()
            dest = archive.extract(inputs[0], p, out_dir, name=params.get("name") or None, limits=limits)
            return {**p.to_job_data(), "project": dest.name}
        except archive.Rejected as e:
            raise Refused(e.message, {"kind": e.kind, "detected": e.detected}) from None
    if kind == "import-prepare":
        prepare = importer_prepare(str(spec.get("importer") or ""), (params.get("_context") or {}).get("spec"))
        try:
            out = prepare(params, inputs, out_dir, emit)
        except archive.Rejected as e:
            raise Refused(e.message, {"kind": e.kind, "detected": e.detected}) from None
        if not isinstance(out, dict) or not isinstance(out.get("project"), str):
            raise Refused("the importer's prepare phase returned no project")
        return out
    raise Refused(f"unknown job kind {kind!r}")


def main() -> None:
    proto = os.fdopen(os.dup(1), "w", buffering=1, encoding="utf-8")
    os.dup2(2, 1)
    sys.stdout = sys.stderr
    logging.basicConfig(stream=sys.stderr, level=logging.INFO, format="%(name)s: %(message)s")

    def send(d: dict) -> None:
        proto.write(json.dumps(d, default=str) + "\n")

    def emit(e) -> None:
        if isinstance(e, dict):
            send({**{k: v for k, v in e.items() if k != "type"}, "type": "event"})

    try:
        line = sys.stdin.readline()
        if not line.strip() and Path("/job/spec.json").is_file():
            line = Path("/job/spec.json").read_text(encoding="utf-8")
        spec = json.loads(line or "{}")
        out_dir = Path(os.environ.get("BENCHWRAP_JOB_OUT") or "/job/out")
        data = run_job(spec, out_dir, emit)
        send({"type": "result", "ok": True, "reason": None, "data": data})
    except Refused as e:
        send({"type": "result", "ok": False, "reason": e.reason, "data": e.data})
    except MemoryError:
        send({"type": "result", "ok": False, "reason": "limit reached: memory", "data": {"limit": "memory"}})
    except OSError as e:
        if e.errno == 27:  # EFBIG: the file size limit
            send({"type": "result", "ok": False, "reason": "limit reached: output size", "data": {"limit": "output"}})
        elif e.errno == 24:  # EMFILE
            send({"type": "result", "ok": False, "reason": "limit reached: open files", "data": {"limit": "files"}})
        else:
            traceback.print_exc()
            send({"type": "result", "ok": False, "reason": "the job failed (an I/O error)", "data": {}})
    except Exception as e:  # noqa: BLE001 - the trace to the log; an importer's own failure text to the person
        traceback.print_exc()
        msg = str(e) if type(e).__name__ in ("ImportFailed",) else "the job failed (an internal error; see the server log)"
        send({"type": "result", "ok": False, "reason": msg[:2000], "data": {}})


if __name__ == "__main__":
    main()
