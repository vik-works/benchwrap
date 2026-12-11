# SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
#
# SPDX-License-Identifier: Apache-2.0

"""Jobs on untrusted input, behind one seam: a Runner runs a JobSpec in a sandbox and returns a JobResult. Callers
(the lobby's archive check, the backend's importer prepare phase) use get_runner() and never know which sandbox.

The contract (core/docs/security-uploads.md, "The runner seam"):

- JobSpec: kind (inspect-archive | extract-archive | import-prepare), importer (id or None), params (JSON), inputs
  (host file paths, read-only for the job), limits (memory_mb, cpu_s, wall_s, output_mb, files).
- run(spec, out_dir, on_event) -> JobResult. out_dir is empty; the job writes only there. on_event gets each progress
  event (an importer stage dict: untrusted) and may raise to stop the job.
- In the sandbox: ``python -m benchwrap_jobs.worker`` reads the spec as JSON on stdin (a container: /job/spec.json),
  finds the inputs as /job/in/<n>-<basename> (here: <job dir>/in/, read-only copies), writes into /job/out (here:
  BENCHWRAP_JOB_OUT), and prints JSON lines: {"type": "event", ...} and finally exactly one {"type": "result", "ok",
  "reason", "data"}.
- JobResult: ok, reason (user-facing: "limit reached: memory" / "time" / "output size", or the job's own refusal;
  never a stack trace), data, events, files (out_dir's validated file list). Everything from the sandbox is
  untrusted: validate_output() checks out_dir (no links or special files, inside it, size and file caps) on the
  trusted side, and the caller checks data's schema.

SubprocessRunner (here): a child process without secrets, in a new session, with resource limits and a wall clock.
ContainerRunner (benchwrap_jobs.container): a rootless container per job. BENCHWRAP_JOB_RUNNER picks one
(subprocess by default).
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import json
import os
from pathlib import Path
import queue
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from typing import Callable, Protocol

from .intake import child_env

KINDS = ("inspect-archive", "extract-archive", "import-prepare")
JOBS_ROOT = str(Path(__file__).resolve().parents[1])  # core/jobs: what the worker imports benchwrap_jobs from


@dataclass
class JobLimits:
    memory_mb: int = 1024
    cpu_s: int = 60
    wall_s: float = 90.0
    output_mb: int = 0  # what out_dir may hold in all (0: nothing may be written)
    files: int = 0  # files out_dir may hold (0: none)

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class JobSpec:
    kind: str
    importer: str | None
    params: dict
    inputs: list[str]
    limits: JobLimits = field(default_factory=JobLimits)

    def to_dict(self) -> dict:
        return {"kind": self.kind, "importer": self.importer, "params": self.params,
                "inputs": [str(p) for p in self.inputs], "limits": self.limits.to_dict()}


@dataclass
class JobResult:
    ok: bool
    reason: str | None = None
    data: dict = field(default_factory=dict)
    events: list = field(default_factory=list)
    files: list = field(default_factory=list)  # out_dir's files (relative paths), validated
    limit: str | None = None  # memory | cpu | time | output | files, when a limit ended it
    cancelled: bool = False


class Runner(Protocol):
    def run(self, spec: JobSpec, out_dir: Path, on_event: Callable[[dict], None] | None = None) -> JobResult: ...


class OutputRejected(Exception):
    pass


def validate_output(out_dir: Path, limits: JobLimits) -> list[str]:
    """The job's output, checked on the trusted side: regular files and directories only (no links, devices, pipes),
    every one inside out_dir (by its real path), at most limits.files files and limits.output_mb MB. Returns the files
    (relative, sorted); raises OutputRejected with a user-facing reason."""
    root = Path(out_dir).resolve()
    files, total = [], 0
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        for name in dirnames + filenames:
            p = Path(dirpath) / name
            st = os.lstat(p)
            import stat as _stat
            if _stat.S_ISLNK(st.st_mode):
                raise OutputRejected(f"the job's output has a link ({p.relative_to(root)})")
            if not (_stat.S_ISREG(st.st_mode) or _stat.S_ISDIR(st.st_mode)):
                raise OutputRejected(f"the job's output has a special file ({p.relative_to(root)})")
            if not p.resolve().is_relative_to(root):
                raise OutputRejected("the job's output points outside its directory")
            if _stat.S_ISREG(st.st_mode):
                files.append(p.relative_to(root).as_posix())
                total += st.st_size
    if len(files) > limits.files:
        raise OutputRejected(f"limit reached: files ({len(files)} written, at most {limits.files})")
    if total > limits.output_mb * 1024 * 1024:
        raise OutputRejected(f"limit reached: output size ({limits.output_mb} MB)")
    return sorted(files)


def _limiter(limits: JobLimits):
    def apply():
        import resource

        mb = 1024 * 1024
        for name, value in (("RLIMIT_AS", limits.memory_mb * mb), ("RLIMIT_CPU", int(limits.cpu_s)),
                            ("RLIMIT_FSIZE", limits.output_mb * mb), ("RLIMIT_NOFILE", 256), ("RLIMIT_CORE", 0)):
            res = getattr(resource, name, None)
            if res is None:
                continue
            try:
                resource.setrlimit(res, (value, value))
            except (ValueError, OSError):  # macOS refuses RLIMIT_AS, for one: best effort
                pass
    return apply


def _kill(p: subprocess.Popen) -> None:
    try:
        os.killpg(p.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass
    try:
        p.kill()
    except ProcessLookupError:
        pass


class SubprocessRunner:
    """A child process (``python -I``, the worker): no secrets in its environment (an import-prepare job gets the
    parent's environment minus anything that looks like a secret, for a plugin's settings; the others almost nothing),
    a job directory of its own (in/: read-only copies of the inputs; home/), out_dir as its working directory, a new
    session, resource limits (address space, CPU seconds, file size = output_mb, 256 open files, no core dumps), a wall
    clock that kills the process group, a cancel that does the same."""

    def __init__(self, sys_path: list[str] | None = None, cancelled: Callable[[], bool] | None = None):
        self.sys_path = sys_path  # where the worker finds plugins (the backend's sys.path), besides benchwrap_jobs
        self.cancelled = cancelled

    def run(self, spec: JobSpec, out_dir: Path, on_event: Callable[[dict], None] | None = None) -> JobResult:
        if spec.kind not in KINDS:
            raise ValueError(f"unknown job kind {spec.kind!r}")
        out_dir = Path(out_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        if any(out_dir.iterdir()):
            raise ValueError("the out directory is not empty")
        job = Path(tempfile.mkdtemp(prefix="benchwrap-job-", dir=out_dir.parent))
        try:
            ins = job / "in"
            ins.mkdir()
            inputs = []
            for n, src in enumerate(spec.inputs):
                dst = ins / f"{n}-{Path(src).name}"
                shutil.copyfile(src, dst)
                os.chmod(dst, 0o444)
                inputs.append(str(dst))
            os.chmod(ins, 0o555)
            (job / "home").mkdir()
            worker_spec = {**spec.to_dict(), "inputs": inputs}
            path = [JOBS_ROOT, *(self.sys_path or [])]
            boot = (f"import sys; sys.path[:0] = {path!r}; from benchwrap_jobs.worker import main; main()")
            env = child_env(job / "home", inherit=spec.kind == "import-prepare",
                            extra={"BENCHWRAP_JOB_OUT": str(out_dir.resolve())})
            return self._run(spec, worker_spec, boot, env, out_dir, on_event)
        finally:
            for d in (job / "in", job):
                try:
                    os.chmod(d, 0o755)
                except OSError:
                    pass
            shutil.rmtree(job, True)

    def _run(self, spec, worker_spec, boot, env, out_dir: Path, on_event) -> JobResult:
        lim = spec.limits
        p = subprocess.Popen([sys.executable, "-I", "-c", boot], cwd=out_dir, env=env, stdin=subprocess.PIPE,
                             stdout=subprocess.PIPE, stderr=None, start_new_session=True, preexec_fn=_limiter(lim),
                             close_fds=True)
        lines: queue.Queue = queue.Queue()

        def read():
            for line in p.stdout:
                lines.put(line)
            lines.put(None)

        reader = threading.Thread(target=read, daemon=True)
        reader.start()
        events, final = [], None
        t0 = time.monotonic()
        timed_out = cancelled = False
        try:
            p.stdin.write((json.dumps(worker_spec) + "\n").encode())
            p.stdin.close()
            while True:
                try:
                    line = lines.get(timeout=0.25)
                except queue.Empty:
                    line = ""
                if self.cancelled and self.cancelled():
                    cancelled = True
                    break
                if time.monotonic() - t0 > lim.wall_s:
                    timed_out = True
                    break
                if line is None:
                    break
                if not line:
                    continue
                try:
                    msg = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(msg, dict):
                    continue
                if msg.get("type") == "event":
                    ev = {k: v for k, v in msg.items() if k != "type"}
                    events.append(ev)
                    if on_event:
                        on_event(ev)  # may raise: the job is stopped (finally)
                elif msg.get("type") == "result" and final is None:
                    final = msg
            if cancelled or timed_out:
                _kill(p)
            try:
                p.wait(timeout=10)
            except subprocess.TimeoutExpired:
                pass
        finally:
            if p.poll() is None:
                _kill(p)
                p.wait()
            reader.join(5)
            p.stdout.close()
        rc = p.returncode
        if cancelled:
            return JobResult(False, "cancelled", events=events, cancelled=True)
        if timed_out:
            return JobResult(False, f"limit reached: time ({lim.wall_s:.0f} s)", events=events, limit="time")
        try:
            files = validate_output(out_dir, lim)
        except OutputRejected as e:
            return JobResult(False, str(e), events=events,
                             limit="output" if "output size" in str(e) else "files" if "files" in str(e) else None)
        if final is not None:
            data = final.get("data") if isinstance(final.get("data"), dict) else {}
            reason = final.get("reason") if isinstance(final.get("reason"), str) else None
            if final.get("ok") is True:
                return JobResult(True, None, data, events, files)
            limit = data.get("limit") if data.get("limit") in ("memory", "output", "files") else None
            return JobResult(False, (reason or "the job failed")[:2000], data, events, files, limit=limit)
        if rc is not None and rc < 0:
            sig = -rc
            if sig == getattr(signal, "SIGXCPU", 24):
                return JobResult(False, f"limit reached: CPU time ({lim.cpu_s} s)", events=events, limit="cpu")
            if sig == getattr(signal, "SIGXFSZ", 25):
                return JobResult(False, "limit reached: output size", events=events, limit="output")
            if sig == signal.SIGKILL:
                return JobResult(False, "limit reached: memory or CPU time (the job was killed)", events=events,
                                 limit="memory")
        return JobResult(False, f"the job stopped without a result (exit {rc})", events=events)


def get_runner(sys_path: list[str] | None = None, cancelled: Callable[[], bool] | None = None) -> Runner:
    """The runner BENCHWRAP_JOB_RUNNER names: subprocess (default) or container (benchwrap_jobs.container)."""
    which = (os.environ.get("BENCHWRAP_JOB_RUNNER") or "subprocess").strip().lower()
    if which == "container":
        from .container import ContainerRunner  # type: ignore[import-not-found]

        return ContainerRunner(cancelled=cancelled)
    if which != "subprocess":
        raise ValueError(f"BENCHWRAP_JOB_RUNNER: subprocess or container, not {which!r}")
    return SubprocessRunner(sys_path=sys_path, cancelled=cancelled)


# ---------------------------------------------------------------------------------------------- inspect-archive

class JobFailed(Exception):
    """The job did not give a usable answer (a limit, a crash, a malformed answer). ``timeout``: the wall clock."""

    def __init__(self, message: str, timeout: bool = False):
        super().__init__(message)
        self.timeout = timeout


PROJECT_KEYS = {"tool": str, "version": (str, type(None)), "label": str, "project": str, "model_file": str,
                "files": int, "bytes": int}


def inspect_archive(path: Path, archive_limits, out_dir: Path, limits: JobLimits | None = None,
                    rules: list[dict] | None = None, runner: Runner | None = None) -> dict:
    """An inspect-archive job, its answer validated (it is untrusted): {"ok": true, "project": data} or {"ok":
    false, "kind", "message", "detected"}; JobFailed when there is no usable answer."""
    spec = JobSpec("inspect-archive", None, {"limits": archive_limits.to_dict(), "rules": rules or []}, [str(path)],
                   limits or JobLimits())
    r = (runner or get_runner()).run(spec, out_dir)
    if r.ok:
        d = r.data
        if any(not isinstance(d.get(k), t) for k, t in PROJECT_KEYS.items()) or d["tool"] not in ("capella", "papyrus"):
            raise JobFailed("the archive check answered something malformed")
        for k in ("label", "project", "model_file", "root"):
            if isinstance(d.get(k), str):
                d[k] = d[k][:400]
        return {"ok": True, "project": d}
    kind = r.data.get("kind") if isinstance(r.data.get("kind"), str) else None
    if kind and r.reason:  # the archive's own refusal
        det = r.data.get("detected")
        return {"ok": False, "kind": kind[:40], "message": r.reason[:600], "detected": det if isinstance(det, dict) else None}
    raise JobFailed(f"the archive check stopped: {r.reason}", timeout=r.limit == "time")
