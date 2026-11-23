# SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
#
# SPDX-License-Identifier: Apache-2.0

"""Instance lifecycle: one puppet container + one backend process per catalog model.

start: fresh copy of the pristine source -> podman run (bw-<id>, labelled) -> /health -> /import + /open -> backend
subprocess -> /api/status ok. stop: backend process group (the one we started) -> podman rm -f bw-<id> -> delete the
copy. Nothing is ever killed by pattern: only PIDs this lobby started (recorded under state/run/ so a lobby that died
can clean up after itself) and containers by their exact name.
"""

from __future__ import annotations

import asyncio
import ctypes
from dataclasses import dataclass, field
from datetime import datetime, timezone
import json
import logging
import os
from pathlib import Path
import shutil
import signal
import socket
import subprocess
import tempfile
import time

import httpx

from .config import PROTECTED_CONTAINERS, Catalog, Model, Settings, load_catalog

log = logging.getLogger("benchwrap.lobby")

LABEL = "benchwrap.lobby=1"
STOPPED, STARTING, RUNNING, STOPPING, ERROR = "stopped", "starting", "running", "stopping", "error"
ACTIVE = (STARTING, RUNNING, STOPPING)


class StartError(Exception):
    pass


@dataclass
class Instance:
    model: Model
    state: str = STOPPED
    error: str | None = None
    started_at: float | None = None
    last_activity: float = 0.0
    puppet_port: int | None = None
    backend_port: int | None = None
    proc: asyncio.subprocess.Process | None = None
    task: asyncio.Task | None = None
    start_after_stop: bool = False
    clients: dict[str, float] = field(default_factory=dict)  # client id -> last seen (monotonic)
    streams: dict[str, int] = field(default_factory=dict)  # client id -> open SSE streams
    last_container_check: float = 0.0
    upstreams: set = field(default_factory=set)  # open proxied event streams (httpx responses)

    @property
    def name(self) -> str:
        return f"bw-{self.model.id}"

    def users(self, window: float) -> int:
        now = time.monotonic()
        for c in [c for c, t in self.clients.items() if now - t > window]:
            del self.clients[c]
        return len(set(self.clients) | {c for c, n in self.streams.items() if n > 0})

    def has_user(self, client: str | None, window: float) -> bool:
        self.users(window)
        return bool(client) and (client in self.clients or self.streams.get(client, 0) > 0)

    def touch(self, client: str | None = None) -> None:
        self.last_activity = time.monotonic()
        if client:
            self.clients[client[:128]] = self.last_activity


def _set_pdeathsig() -> None:
    """In the backend child: get SIGTERM when the lobby dies (Linux), so it cannot outlive us by accident."""
    try:
        ctypes.CDLL("libc.so.6", use_errno=True).prctl(1, signal.SIGTERM)  # PR_SET_PDEATHSIG
    except Exception:
        pass


def _iso(t: float | None) -> str | None:
    return datetime.fromtimestamp(t, timezone.utc).isoformat(timespec="seconds") if t else None


class Manager:
    def __init__(self, settings: Settings):
        self.s = settings
        self.catalog: Catalog = load_catalog(settings.catalog)
        self.instances: dict[str, Instance] = {m.id: Instance(m) for m in self.catalog.models.values()}
        self.http = httpx.AsyncClient(timeout=httpx.Timeout(10, read=300))
        self.instances_dir = settings.state / "instances"
        self.run_dir = settings.state / "run"
        self.log_dir = settings.state / "logs"
        self._reaper: asyncio.Task | None = None

    # ------------------------------------------------------------ catalog / switch

    def refresh_catalog(self) -> None:
        """Pick up catalog edits (cheap stat). A running instance keeps the definition it was started with."""
        try:
            mtime = self.s.catalog.stat().st_mtime
            if mtime == self.catalog.mtime:
                return
            cat = load_catalog(self.s.catalog)
        except Exception as e:
            log.warning("catalog reload failed: %s", e)
            return
        self.catalog = cat
        for m in cat.models.values():
            inst = self.instances.get(m.id)
            if inst is None:
                self.instances[m.id] = Instance(m)
            elif inst.state in (STOPPED, ERROR):
                inst.model = m
        log.info("catalog reloaded: %s", ", ".join(cat.models))

    def visible(self) -> list[Instance]:
        """Catalog models, plus any instance still running for a model removed from the catalog."""
        return [i for mid, i in self.instances.items() if mid in self.catalog.models or i.state in ACTIVE]

    def enabled(self) -> bool:
        return self.s.enabled_file.exists()

    def running_count(self) -> int:
        return sum(1 for i in self.instances.values() if i.state in ACTIVE)

    def describe(self, inst: Instance) -> dict:
        m = inst.model
        d = {"id": m.id, "title": m.title, "tool": m.tool, **({"toolVersion": m.tool_version} if m.tool_version else {}),
             "description": m.description, "state": inst.state,
             "users": inst.users(self.s.user_window) if inst.state == RUNNING else 0}
        if inst.started_at and inst.state in ACTIVE:
            d["startedAt"] = _iso(inst.started_at)
        if inst.error and inst.state == ERROR:
            d["error"] = inst.error
        return d

    # ------------------------------------------------------------ lifecycle

    async def startup(self) -> None:
        for d in (self.instances_dir, self.run_dir, self.log_dir):
            d.mkdir(parents=True, exist_ok=True)
        await self.cleanup_leftovers()
        self._reaper = asyncio.create_task(self._reap_loop())

    async def shutdown(self) -> None:
        if self._reaper:
            self._reaper.cancel()
        await asyncio.gather(*(self.stop(i, "lobby shutdown") for i in self.instances.values()
                               if i.state in ACTIVE or i.proc), return_exceptions=True)
        await self.http.aclose()

    async def cleanup_leftovers(self) -> None:
        """After a crash: our backends (recorded PIDs, verified), our containers (by label -> exact names), copies."""
        for f in self.run_dir.glob("*.json"):
            try:
                rec = json.loads(f.read_text())
                pid, port = int(rec["pid"]), int(rec["port"])
                cmd = Path(f"/proc/{pid}/cmdline").read_bytes().split(b"\0")
                if os.getpgid(pid) == pid and str(port).encode() in cmd:
                    log.info("leftover backend pid=%s port=%s: stopping", pid, port)
                    os.killpg(pid, signal.SIGTERM)
                    for _ in range(40):
                        await asyncio.sleep(0.25)
                        os.kill(pid, 0)
                    os.killpg(pid, signal.SIGKILL)
            except (ProcessLookupError, FileNotFoundError):
                pass
            except Exception as e:
                log.warning("leftover %s: %s", f.name, e)
            f.unlink(missing_ok=True)
        rc, out, _ = await self._podman("ps", "-a", "--filter", f"label={LABEL}", "--format", "{{.Names}}")
        if rc == 0:
            for name in out.split():
                if name.startswith("bw-") and name not in PROTECTED_CONTAINERS:
                    log.info("leftover container %s: removing", name)
                    await self._podman("rm", "-f", "-t", "5", name)
        for d in self.instances_dir.iterdir():
            if d.is_dir():
                await asyncio.to_thread(shutil.rmtree, d, True)

    def join(self, inst: Instance) -> str:
        """Start (or keep starting) the instance; returns its state. Capacity and rate limits are the caller's."""
        if inst.state in (STOPPED, ERROR):
            inst.state, inst.error, inst.started_at = STARTING, None, time.time()
            inst.touch()
            inst.task = asyncio.create_task(self._start(inst))
        elif inst.state == STOPPING:
            inst.start_after_stop = True
        return STARTING if inst.state == STOPPING else inst.state

    async def stop(self, inst: Instance, reason: str) -> None:
        if inst.state == STOPPING:
            while inst.state == STOPPING:
                await asyncio.sleep(0.2)
            return
        was = inst.state
        inst.state = STOPPING
        log.info("stop id=%s reason=%s (was %s)", inst.model.id, reason, was)
        task = inst.task
        if task and not task.done() and task is not asyncio.current_task():
            task.cancel()
            try:
                await task
            except BaseException:
                pass
        await self._cleanup(inst)
        log.info("stopped id=%s", inst.model.id)
        inst.state = STOPPED
        inst.started_at = None
        inst.clients.clear()
        if inst.start_after_stop and self.enabled():
            inst.start_after_stop = False
            self.join(inst)
        inst.start_after_stop = False

    async def _start(self, inst: Instance) -> None:
        m = inst.model
        t0 = time.monotonic()
        try:
            await asyncio.wait_for(self._bring_up(inst), self.s.start_timeout)
        except asyncio.CancelledError:
            raise
        except BaseException as e:
            msg = "start timed out" if isinstance(e, (asyncio.TimeoutError, TimeoutError)) else str(e) or repr(e)
            log.error("start failed id=%s: %s", m.id, msg)
            await self._cleanup(inst)
            inst.state, inst.error, inst.started_at = ERROR, msg[:500], None
            return
        inst.state = RUNNING
        inst.touch()
        log.info("running id=%s puppet=:%s backend=:%s in %.0fs", m.id, inst.puppet_port, inst.backend_port,
                 time.monotonic() - t0)

    async def _bring_up(self, inst: Instance) -> None:
        m = inst.model
        if not m.source.is_dir():
            raise StartError(f"model source missing: {m.source}")
        work = self.instances_dir / m.id
        copy = work / m.project
        await asyncio.to_thread(self._fresh_copy, m, work, copy)
        inst.puppet_port = self._free_port(self.s.puppet_ports, "puppet")
        inst.backend_port = self._free_port(self.s.backend_ports, "backend")

        # --- puppet container
        await self._podman("rm", "-f", "-t", "5", inst.name)
        args = ["run", "-d", "--name", inst.name, "--label", LABEL, "--label", f"benchwrap.lobby.model={m.id}",
                "--memory", m.memory, "-p", f"127.0.0.1:{inst.puppet_port}:8642", "-v", f"{work}:/models"]
        if m.cpus:
            args += ["--cpus", m.cpus]
        if m.mode:
            args += ["-e", f"PUPPET_MODE={m.mode}"]
        args += [*m.podman_args, m.image]
        rc, out, err = await self._podman(*args)
        if rc != 0:
            raise StartError(f"podman run failed: {err.strip() or out.strip()}")
        log.info("spawn id=%s container=%s port=%s image=%s", m.id, inst.name, inst.puppet_port, m.image)
        puppet = f"http://127.0.0.1:{inst.puppet_port}"
        while True:
            try:
                if (await self.http.get(f"{puppet}/health", timeout=3)).status_code == 200:
                    break
            except httpx.HTTPError:
                pass
            rc, state, _ = await self._podman("inspect", "-f", "{{.State.Status}}", inst.name)
            if rc != 0 or state.strip() not in ("running", "created", "configured", "initialized"):
                _, logs, _ = await self._podman("logs", "--tail", "20", inst.name)
                raise StartError(f"puppet container {state.strip() or 'gone'}: {logs.strip()[-300:]}")
            await asyncio.sleep(2)
        r = await self.http.post(f"{puppet}/import", params={"path": f"/models/{m.project}"})
        if r.status_code >= 400:
            raise StartError(f"puppet /import: {r.status_code} {r.text[:200]}")
        r = await self.http.post(f"{puppet}/open", params={"model": m.model})
        if r.status_code >= 400:
            raise StartError(f"puppet /open: {r.status_code} {r.text[:200]}")

        # --- backend
        # the lobby's own BENCHWRAP_* settings are not the backend's; the catalog's backend env (e.g.
        # BENCHWRAP_PUBLIC_AGENT) is, and BENCHWRAP_PUBLIC is always on
        base = {k: v for k, v in os.environ.items() if not k.startswith("BENCHWRAP_") or k == "BENCHWRAP_TOOL"}
        env = {**base, **self.catalog.backend_env, **m.env, "PUPPET_URL": puppet, "PUPPET_MODEL": m.model,
               "PUPPET_PROJECT": f"/models/{m.project}", "PUPPET_MODEL_DIR": str(copy), "BENCHWRAP_PUBLIC": "1",
               # the backend's workflows and undo groups (persist.py): in the instance's own work directory, which
               # the next fresh copy wipes with the model
               "BENCHWRAP_STATE_DIR": str(work / "backend-state")}
        env.pop("VIRTUAL_ENV", None)  # uv run in the backend's project, not the lobby's environment
        cmd = [a.format(port=inst.backend_port, id=m.id) for a in self.s.backend_cmd]
        # one start, one log: the previous instance's log goes with its copy (bounded, nothing kept across resets)
        logf = open(self.log_dir / f"{m.id}-backend.log", "wb")
        try:
            inst.proc = await asyncio.create_subprocess_exec(
                *cmd, cwd=self.s.backend_cwd, env=env, stdin=asyncio.subprocess.DEVNULL, stdout=logf,
                stderr=asyncio.subprocess.STDOUT, start_new_session=True, preexec_fn=_set_pdeathsig)
        finally:
            logf.close()
        (self.run_dir / f"{m.id}.json").write_text(json.dumps({"pid": inst.proc.pid, "port": inst.backend_port}))
        backend = f"http://127.0.0.1:{inst.backend_port}"
        while True:
            if inst.proc.returncode is not None:
                raise StartError(f"backend exited ({inst.proc.returncode}); see {self.log_dir / (m.id + '-backend.log')}")
            try:
                r = await self.http.get(f"{backend}/api/status", timeout=10)
                if r.status_code == 200 and r.json().get("ok"):
                    return
            except (httpx.HTTPError, ValueError):
                pass
            await asyncio.sleep(0.5)

    def _fresh_copy(self, m: Model, work: Path, copy: Path) -> None:
        if work.exists():
            shutil.rmtree(work)
        work.mkdir(parents=True)
        # .puppet = the puppet's runtime journal of a previous session: not part of the model
        shutil.copytree(m.source, copy, symlinks=True, ignore=shutil.ignore_patterns(".puppet"))
        if (copy / ".git").exists():
            # a copy must never push to wherever the pristine source came from
            remotes = subprocess.run(["git", "-C", str(copy), "remote"], capture_output=True, text=True).stdout.split()
            for r in remotes:
                subprocess.run(["git", "-C", str(copy), "remote", "remove", r], capture_output=True)
        elif m.history:
            git = ["git", "-C", str(copy), "-c", "user.name=Import", "-c", "user.email=import@puppet.local"]
            (copy / ".gitattributes").write_text("".join(f"*.{e} text eol=lf\n" for e in (
                "capella", "capellafragment", "aird", "afm", "uml", "notation", "di")))
            for step in (["init", "-q", "-b", "main"], ["add", "-A"], ["commit", "-qm", f"Import {m.title}"]):
                subprocess.run(git + step, capture_output=True, check=True)

    def _free_port(self, ports: list[int], what: str) -> int:
        taken = {p for i in self.instances.values() for p in (i.puppet_port, i.backend_port) if p}
        for p in ports:
            if p in taken:
                continue
            with socket.socket() as sock:
                try:
                    sock.bind(("127.0.0.1", p))
                except OSError:
                    continue
            return p
        raise StartError(f"no free {what} port")

    async def _cleanup(self, inst: Instance) -> None:
        m = inst.model
        for r in list(inst.upstreams):  # end the clients' event streams now, not when the backend's socket dies
            try:
                await r.aclose()
            except Exception:
                pass
        inst.upstreams.clear()
        proc, inst.proc = inst.proc, None
        if proc and proc.returncode is None:
            try:
                if os.getpgid(proc.pid) == proc.pid:
                    os.killpg(proc.pid, signal.SIGTERM)
                else:
                    proc.terminate()
                try:
                    await asyncio.wait_for(proc.wait(), 10)
                except asyncio.TimeoutError:
                    os.killpg(proc.pid, signal.SIGKILL)
                    await proc.wait()
            except ProcessLookupError:
                pass
        (self.run_dir / f"{m.id}.json").unlink(missing_ok=True)
        await self._podman("rm", "-f", "-t", "5", inst.name)
        await asyncio.to_thread(shutil.rmtree, self.instances_dir / m.id, True)
        inst.puppet_port = inst.backend_port = None
        inst.streams.clear()

    async def _podman(self, *args: str) -> tuple[int, str, str]:
        assert not (len(args) >= 2 and args[0] == "rm" and args[-1] in PROTECTED_CONTAINERS)
        # files, not pipes: `podman run -d` leaves conmon holding the child's stdout, so a pipe would never see EOF
        with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
            p = await asyncio.create_subprocess_exec(self.s.podman, *args, stdout=out, stderr=err,
                                                     stdin=asyncio.subprocess.DEVNULL)
            rc = await p.wait()
            out.seek(0)
            err.seek(0)
            return rc, out.read().decode(errors="replace"), err.read().decode(errors="replace")

    # ------------------------------------------------------------ reaper

    async def _reap_loop(self) -> None:
        while True:
            try:
                await asyncio.sleep(2)
                await self.reap()
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("reaper")

    async def reap(self) -> None:
        self.refresh_catalog()
        enabled = self.enabled()
        now = time.monotonic()
        for inst in list(self.instances.values()):
            if inst.state not in (STARTING, RUNNING):
                continue
            if not enabled:
                asyncio.create_task(self.stop(inst, "disabled"))
                continue
            if inst.state != RUNNING:
                continue
            if now - inst.last_activity > self.s.idle:
                asyncio.create_task(self.stop(inst, f"idle {now - inst.last_activity:.0f}s"))
            elif self.s.max_age and inst.started_at and time.time() - inst.started_at > self.s.max_age:
                asyncio.create_task(self.stop(inst, "max age"))
            elif inst.proc is None or inst.proc.returncode is not None:
                await self._fail(inst, f"backend exited ({inst.proc.returncode if inst.proc else '?'})")
            elif now - inst.last_container_check > 30:
                inst.last_container_check = now
                rc, state, _ = await self._podman("inspect", "-f", "{{.State.Status}}", inst.name)
                if rc != 0 or state.strip() != "running":
                    await self._fail(inst, f"puppet container {state.strip() or 'gone'}")

    async def _fail(self, inst: Instance, msg: str) -> None:
        log.error("failed id=%s: %s", inst.model.id, msg)
        await self.stop(inst, "failure")
        inst.state, inst.error = ERROR, msg
