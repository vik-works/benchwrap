# SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
#
# SPDX-License-Identifier: Apache-2.0

"""ContainerRunner: a job (runner.py has the contract) in a rootless podman container of its own, one per job.

The container (``command()`` builds the command line):

- ``--rm --network=none --read-only --cap-drop=ALL --security-opt=no-new-privileges``: no network at all (not even
  loopback to the host), an immutable root filesystem, no capabilities, no setuid escalation; removed when it exits;
- ``--userns=keep-id:uid=U,gid=U --user U:U``: the image's unprivileged user is the backend's own user on the host
  (rootless: an unprivileged subordinate of it), so what the job writes to /job/out belongs to the backend and the
  job cannot touch anything else of it;
- ``--memory M --memory-swap M`` (no swap on top), ``--cpus``, ``--pids-limit``, ``--ulimit`` cpu (limits.cpu_s, the
  hard limit a few seconds later), nofile 256, fsize (one file at most limits.output_mb), core 0;
- ``/tmp`` a tmpfs of BENCHWRAP_JOB_TMP_MB (noexec, nosuid, nodev); ``/job/in`` the inputs, read-only copies in a
  directory of the job's own; ``/job/out`` the out directory, the only writable mount; nothing else of the host
  except the read-only data directories BENCHWRAP_JOB_MOUNTS names;
- the spec on stdin (its inputs as /job/in/<n>-<basename>), no environment from the host: only HOME, the worker's
  BENCHWRAP_JOB_OUT and what BENCHWRAP_JOB_ENV names.

A wall clock (limits.wall_s) and a cancel are enforced from outside: ``podman kill`` and ``podman rm -f`` of the
container. Its stdout is read line by line: JSON lines {"type": "event"} go to on_event, a malformed line is dropped
(logged), stdout is capped (BENCHWRAP_JOB_STDOUT_MB; past it the job is stopped) and stderr is kept up to 64 KB for the
log. Exit 137 that is not our kill is the kernel's OOM killer (the cgroup's memory limit) or the CPU hard limit:
"limit reached: memory"; SIGXCPU (152) "limit reached: CPU time"; SIGXFSZ (153) "limit reached: output size". The
out directory is checked with validate_output() before a result counts.

Settings (environment): BENCHWRAP_JOB_IMAGE (default localhost/benchwrap-intake:latest), BENCHWRAP_PODMAN (default
podman), BENCHWRAP_JOB_PREFIX (container names, default bwjob-), BENCHWRAP_JOB_UID (the image's user, 10001),
BENCHWRAP_JOB_CPUS (2), BENCHWRAP_JOB_PIDS (128), BENCHWRAP_JOB_TMP_MB (256), BENCHWRAP_JOB_MOUNTS
(``host-dir:container-dir`` pairs, comma-separated, mounted read-only), BENCHWRAP_JOB_ENV (``NAME=value`` pairs,
comma-separated, set in the container).
"""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path
import queue
import re
import shutil
import subprocess
import tempfile
import threading
import time
import uuid
from typing import Callable

from .runner import KINDS, JobResult, JobSpec, OutputRejected, validate_output

log = logging.getLogger("benchwrap_jobs.container")

STDERR_KEEP = 64 * 1024
LINE_MAX = 1024 * 1024  # one JSON line (an event, the result)
SAFE_PATH = re.compile(r"[^,:\n\r]+")  # what a --mount source or target may not contain: ',' and ':' split it


def _env_pairs(v: str) -> dict[str, str]:
    out = {}
    for item in (v or "").split(","):
        k, sep, val = item.strip().partition("=")
        if sep and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", k):
            out[k] = val
    return out


def _mount_pairs(v: str) -> list[tuple[str, str]]:
    out = []
    for item in (v or "").split(","):
        src, sep, dst = item.strip().rpartition(":")
        if sep and src and dst.startswith("/"):
            out.append((src, dst))
    return out


class ContainerRunner:
    def __init__(self, image: str | None = None, podman: str | None = None, cancelled: Callable[[], bool] | None = None,
                 *, prefix: str | None = None, uid: int | None = None, cpus: float | None = None,
                 pids: int | None = None, tmp_mb: int | None = None, mounts: list[tuple[str, str]] | None = None,
                 env: dict[str, str] | None = None, stdout_mb: float | None = None, kill_grace: float = 5.0):
        e = os.environ.get
        self.image = image or e("BENCHWRAP_JOB_IMAGE") or "localhost/benchwrap-intake:latest"
        self.podman = podman or e("BENCHWRAP_PODMAN") or "podman"
        self.cancelled = cancelled
        self.prefix = prefix or e("BENCHWRAP_JOB_PREFIX") or "bwjob-"
        self.uid = int(uid if uid is not None else e("BENCHWRAP_JOB_UID") or 10001)
        self.cpus = float(cpus if cpus is not None else e("BENCHWRAP_JOB_CPUS") or 2)
        self.pids = int(pids if pids is not None else e("BENCHWRAP_JOB_PIDS") or 128)
        self.tmp_mb = int(tmp_mb if tmp_mb is not None else e("BENCHWRAP_JOB_TMP_MB") or 256)
        self.mounts = mounts if mounts is not None else _mount_pairs(e("BENCHWRAP_JOB_MOUNTS", ""))
        self.env = env if env is not None else _env_pairs(e("BENCHWRAP_JOB_ENV", ""))
        self.stdout_max = int(float(stdout_mb if stdout_mb is not None else e("BENCHWRAP_JOB_STDOUT_MB") or 16) * 1024 * 1024)
        self.kill_grace = kill_grace

    # ------------------------------------------------------------------ the command line

    def command(self, spec: JobSpec, name: str, in_dir: Path, out_dir: Path) -> list[str]:
        lim = spec.limits
        mem = max(int(lim.memory_mb), 16)
        cpu = max(int(lim.cpu_s), 1)
        fsize = max(int(lim.output_mb), 1) * 1024 * 1024
        u = self.uid
        for p in (in_dir, out_dir, *(s for s, _ in self.mounts), *(d for _, d in self.mounts)):
            if not SAFE_PATH.fullmatch(str(p)):
                raise ValueError(f"a path for the container must not contain ',' or ':': {p}")
        cmd = [
            self.podman, "run", "--rm", "-i", "--name", name,
            "--network=none", "--read-only", "--cap-drop=ALL", "--security-opt=no-new-privileges",
            f"--userns=keep-id:uid={u},gid={u}", "--user", f"{u}:{u}",
            "--pids-limit", str(self.pids),
            "--memory", f"{mem}m", "--memory-swap", f"{mem}m",
            "--cpus", f"{self.cpus:g}",
            "--ulimit", f"cpu={cpu}:{cpu + 5}", "--ulimit", "nofile=256:256",
            "--ulimit", f"fsize={fsize}:{fsize}", "--ulimit", "core=0:0",
            "--tmpfs", f"/tmp:rw,size={self.tmp_mb}m,mode=1777,noexec,nosuid,nodev",
            "--mount", f"type=bind,source={in_dir},target=/job/in,readonly=true",
            "--mount", f"type=bind,source={out_dir},target=/job/out",
        ]
        for src, dst in self.mounts:
            cmd += ["--mount", f"type=bind,source={src},target={dst},readonly=true"]
        env = {"HOME": "/tmp", "BENCHWRAP_JOB_OUT": "/job/out", "PYTHONDONTWRITEBYTECODE": "1", **self.env}
        for k, v in env.items():
            cmd += ["--env", f"{k}={v}"]
        cmd += ["--workdir", "/tmp", "--hostname", "job", "--log-driver=none", "--pull=never",
                self.image, "python", "-I", "-m", "benchwrap_jobs.worker"]
        return cmd

    # ------------------------------------------------------------------ a job

    def run(self, spec: JobSpec, out_dir: Path, on_event: Callable[[dict], None] | None = None) -> JobResult:
        if spec.kind not in KINDS:
            raise ValueError(f"unknown job kind {spec.kind!r}")
        out_dir = Path(out_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        if any(out_dir.iterdir()):
            raise ValueError("the out directory is not empty")
        out_dir = out_dir.resolve()
        job = Path(tempfile.mkdtemp(prefix="benchwrap-job-", dir=out_dir.parent))
        name = f"{self.prefix}{uuid.uuid4().hex[:12]}"
        try:
            ins = job / "in"
            ins.mkdir()
            inputs = []
            for n, src in enumerate(spec.inputs):
                base = Path(src).name
                dst = ins / f"{n}-{base}"
                shutil.copyfile(src, dst)
                os.chmod(dst, 0o444)
                inputs.append(f"/job/in/{n}-{base}")
            os.chmod(ins, 0o555)
            worker_spec = {**spec.to_dict(), "inputs": inputs}
            return self._run(spec, worker_spec, self.command(spec, name, ins, out_dir), name, out_dir, on_event)
        finally:
            try:
                os.chmod(job / "in", 0o755)
            except OSError:
                pass
            shutil.rmtree(job, True)

    def _remove(self, name: str) -> None:
        for args in (["kill", name], ["rm", "-f", "-t", "0", name]):
            try:
                subprocess.run([self.podman, *args], capture_output=True, timeout=30)
            except (OSError, subprocess.TimeoutExpired) as e:
                log.warning("podman %s %s: %s", args[0], name, e)

    def _run(self, spec: JobSpec, worker_spec: dict, cmd: list[str], name: str, out_dir: Path,
             on_event: Callable[[dict], None] | None) -> JobResult:
        lim = spec.limits
        log.info("job %s (%s%s): %s", name, spec.kind, f", {spec.importer}" if spec.importer else "", " ".join(cmd))
        t0 = time.monotonic()
        p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                             env={k: v for k, v in os.environ.items()
                                  if k in ("PATH", "HOME", "XDG_RUNTIME_DIR", "USER", "LOGNAME", "LANG",
                                           "CONTAINERS_CONF", "CONTAINERS_STORAGE_CONF", "DBUS_SESSION_BUS_ADDRESS")},
                             close_fds=True)
        lines: queue.Queue = queue.Queue()
        stderr = bytearray()
        over = {"stdout": False}

        def read_out():
            total = 0
            try:
                while True:
                    line = p.stdout.readline(LINE_MAX + 1)
                    if not line:
                        break
                    total += len(line)
                    if total > self.stdout_max:
                        over["stdout"] = True
                        break
                    if len(line) > LINE_MAX and not line.endswith(b"\n"):
                        log.warning("job %s: a line over %d bytes dropped", name, LINE_MAX)
                        while line and not line.endswith(b"\n"):  # the rest of it
                            line = p.stdout.readline(LINE_MAX)
                            total += len(line)
                        continue
                    lines.put(line)
            finally:
                lines.put(None)

        def read_err():
            while True:
                chunk = p.stderr.read(8192)
                if not chunk:
                    break
                if len(stderr) < STDERR_KEEP:
                    stderr.extend(chunk[:STDERR_KEEP - len(stderr)])

        threads = [threading.Thread(target=read_out, daemon=True), threading.Thread(target=read_err, daemon=True)]
        for t in threads:
            t.start()
        events: list = []
        final = None
        stopped = None  # why we stopped the container: time | cancel | stdout | event
        stop_error: BaseException | None = None
        try:
            try:
                p.stdin.write((json.dumps(worker_spec) + "\n").encode())
                p.stdin.close()
            except BrokenPipeError:
                pass
            while True:
                try:
                    line = lines.get(timeout=0.25)
                except queue.Empty:
                    line = b""
                if self.cancelled and self.cancelled():
                    stopped = "cancel"
                    break
                if time.monotonic() - t0 > lim.wall_s:
                    stopped = "time"
                    break
                if line is None:
                    if over["stdout"]:
                        stopped = "stdout"
                    break
                if not line:
                    continue
                try:
                    msg = json.loads(line)
                    if not isinstance(msg, dict):
                        raise ValueError("not an object")
                except ValueError:
                    log.warning("job %s: a malformed line dropped: %r", name, line[:200])
                    continue
                if msg.get("type") == "event":
                    ev = {k: v for k, v in msg.items() if k != "type"}
                    events.append(ev)
                    if on_event:
                        try:
                            on_event(ev)
                        except BaseException as e:  # the caller stops the job (a failed stage, its own cancel)
                            stopped, stop_error = "event", e
                            break
                elif msg.get("type") == "result" and final is None:
                    final = msg
                else:
                    log.warning("job %s: a line of unknown type dropped: %r", name, line[:200])
        finally:
            if stopped:
                self._remove(name)
            try:
                p.wait(timeout=self.kill_grace + 25)
            except subprocess.TimeoutExpired:
                self._remove(name)
                p.kill()
                p.wait()
            for t in threads:
                t.join(5)
            p.stdout.close()
            p.stderr.close()
        rc = p.returncode
        took = time.monotonic() - t0
        err = stderr.decode("utf-8", "replace").strip()
        if stop_error is not None:
            log.info("job %s: stopped by the caller after %.1f s (%s)", name, took, stop_error)
            raise stop_error
        res = self._result(spec, final, rc, stopped, events, out_dir, name, err)
        if res.ok:
            log.info("job %s: done in %.1f s", name, took)
        else:  # the job's stderr (a plugin's traceback) for the operator; the person sees res.reason
            log.warning("job %s: %s (exit %s, %.1f s)%s", name, res.reason, rc, took,
                        f"; stderr:\n{err[-4000:]}" if err else "")
        return res

    def _result(self, spec: JobSpec, final: dict | None, rc: int | None, stopped: str | None, events: list,
                out_dir: Path, name: str, err: str) -> JobResult:
        lim = spec.limits
        if stopped == "cancel":
            return JobResult(False, "cancelled", events=events, cancelled=True)
        if stopped == "time":
            return JobResult(False, f"limit reached: time ({lim.wall_s:.0f} s)", events=events, limit="time")
        if stopped == "stdout":
            return JobResult(False, "limit reached: output size (the job's messages)", events=events, limit="output")
        if rc in (125, 126, 127) and final is None:
            log.error("job %s: the container did not start (exit %s): %s", name, rc, err[-1000:])
            return JobResult(False, "the sandbox could not start (see the server log)", events=events)
        if rc == 137 and (final is None or final.get("ok") is not True):
            return JobResult(False, f"limit reached: memory ({lim.memory_mb} MB)", events=events, limit="memory")
        if rc == 152 and final is None:
            return JobResult(False, f"limit reached: CPU time ({lim.cpu_s} s)", events=events, limit="cpu")
        if rc == 153 and final is None:
            return JobResult(False, "limit reached: output size", events=events, limit="output")
        try:
            files = validate_output(out_dir, lim)
        except OutputRejected as e:
            return JobResult(False, str(e), events=events,
                             limit="output" if "output size" in str(e) else "files" if "files" in str(e) else None)
        if final is not None:
            data = final.get("data") if isinstance(final.get("data"), dict) else {}
            reason = final.get("reason") if isinstance(final.get("reason"), str) else None
            if final.get("ok") is True and rc == 0:
                return JobResult(True, None, data, events, files)
            limit = data.get("limit") if data.get("limit") in ("memory", "output", "files") else None
            return JobResult(False, (reason or f"the job failed (exit {rc})")[:2000], data, events, files, limit=limit)
        return JobResult(False, f"the job stopped without a result (exit {rc})", events=events)
