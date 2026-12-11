# SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
#
# SPDX-License-Identifier: Apache-2.0

"""Instance lifecycle: one puppet container + one backend process per catalog model.

start: the kept work of the last stop (resume) or a fresh copy of the pristine source -> podman run (bw-<id>,
labelled) -> /health -> /import + /open -> backend subprocess -> /api/status ok. stop: save -> backend process group
(the one we started) -> podman rm -f bw-<id> -> archive the copy's change log -> keep the work directory (model copy
with its git history, backend-state/) for ``retain`` seconds, so that the next join resumes it; a fresh start, the
copy's max age, the retention or the cap on kept copies wipe it. Nothing is ever killed by pattern: only PIDs this
lobby started (recorded under state/run/ so a lobby that died can clean up after itself) and containers by their exact
name.

Activity (the idle reaper): every proxied request except the background ones (BACKGROUND: heartbeats, polls, the event
stream, presence heartbeats: an open tab nobody touches is not activity). The app shows a warning ``idle_warn`` seconds before an idle stop
(``idleStopIn`` in the model's description) with "I'm still here" (POST .../keepalive).
"""

from __future__ import annotations

import asyncio
import ctypes
from dataclasses import dataclass, field
from datetime import datetime, timezone
import json
import logging
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import signal
import socket
import subprocess
import tempfile
import time
from typing import IO

import httpx

from .config import PROTECTED_CONTAINERS, Catalog, Model, Settings, load_catalog
from benchwrap_jobs.intake import Quarantine
from .newmodels import NewModels, model_of

log = logging.getLogger("benchwrap.lobby")

LABEL = "benchwrap.lobby=1"
META = "lobby.json"  # in an instance's work directory: {"created", "stopped" (null while running), "archived"}
SESSION = "session.json"  # in an instance's backend-state/: the backend's session record (imported models, "share")
FRESH, RESUMED = "fresh", "resumed"
#: proxied backend routes that are not activity: what an open tab does by itself (heartbeats, polls, the event stream).
BACKGROUND = ("/api/presence", "/api/lock", "/api/agent", "/api/status", "/api/events")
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
    created_at: float | None = None  # when this model copy was made (wall clock; a resume keeps it)
    copy: str | None = None  # FRESH | RESUMED: how the running copy came about
    fresh_next: bool = False  # the next start wipes the kept work (an explicit "start from a fresh copy")
    names: dict[str, str] = field(default_factory=dict)  # client id -> display name (X-User), for sessions.json
    log_task: asyncio.Task | None = None
    prefix: str = "bw-"  # Settings.container_prefix

    @property
    def name(self) -> str:
        return f"{self.prefix}{self.model.id}"

    def users(self, window: float) -> int:
        now = time.monotonic()
        for c in [c for c, t in self.clients.items() if now - t > window]:
            del self.clients[c]
        return len(set(self.clients) | {c for c, n in self.streams.items() if n > 0})

    def has_user(self, client: str | None, window: float) -> bool:
        self.users(window)
        return bool(client) and (client in self.clients or self.streams.get(client, 0) > 0)

    def touch(self, client: str | None = None) -> None:
        """Activity: resets the idle clock (and marks the client present)."""
        self.last_activity = time.monotonic()
        if client:
            self.clients[client[:128]] = self.last_activity

    def seen(self, client: str | None) -> None:
        """Presence without activity (a heartbeat from a hidden tab, a poll): counts the user, not the idle clock."""
        if client:
            self.clients[client[:128]] = time.monotonic()

    def idle_stop_in(self, idle: float) -> float:
        return idle - (time.monotonic() - self.last_activity)


def _set_pdeathsig() -> None:
    """In the backend child: get SIGTERM when the lobby dies (Linux), so it cannot outlive us by accident."""
    try:
        ctypes.CDLL("libc.so.6", use_errno=True).prctl(1, signal.SIGTERM)  # PR_SET_PDEATHSIG
    except Exception:
        pass


def _iso(t: float | None) -> str | None:
    return datetime.fromtimestamp(t, timezone.utc).isoformat(timespec="seconds") if t else None


def _text(v, limit: int) -> str | None:
    """Plain one-line text of at most limit characters (what a card may show), or None."""
    if not isinstance(v, str):
        return None
    v = " ".join("".join(c for c in v if c.isprintable()).split())
    return (v[:limit - 1] + "…" if len(v) > limit else v) or None


def _stamp(t: float) -> str:
    return datetime.fromtimestamp(t, timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def read_meta(work: Path) -> dict | None:
    try:
        d = json.loads((work / META).read_text())
        return d if isinstance(d, dict) else None
    except (OSError, ValueError):
        return None


def write_meta(work: Path, **kw) -> None:
    d = {**(read_meta(work) or {}), **kw}
    tmp = work / (META + ".tmp")
    tmp.write_text(json.dumps(d))
    tmp.replace(work / META)


def hardening_args(network: str, memory: str) -> list[str]:
    """The puppet container's confinement (BENCHWRAP_PODMAN_HARDEN; core/docs/lobby.md, "Container hardening"): no
    capabilities, no privilege gain, a read-only root with size-capped tmpfs where Eclipse writes, the host user
    instead of uid 0, no swap, caps on processes and open files, and an internal network of its own (no DNS, no route
    out, no other container). Tested with Capella 7.0.1 and Papyrus 7.1.0; a catalog entry's podman_args come later and
    win where podman takes the last value (--memory-swap, --pids-limit, --ulimit)."""
    return ["--cap-drop=ALL", "--security-opt=no-new-privileges",
            "--read-only", "--read-only-tmpfs=false",
            "--tmpfs=/tmp:rw,noexec,nosuid,nodev,size=256m,mode=1777",  # Xvfb socket and lock, JVM perf data
            "--tmpfs=/workspace:rw,noexec,nosuid,nodev,size=512m,mode=1777",  # Eclipse's -data (metadata, history)
            # HOME: the OSGi configuration area (the install's is read-only), fontconfig and Java font caches; SWT
            # loads its native libraries from there, so exec stays allowed
            "--tmpfs=/root:rw,exec,nosuid,nodev,size=64m,mode=1777",
            "--tmpfs=/var/lib/xkb:rw,noexec,nosuid,nodev,size=16m,mode=1777",  # Xvfb's compiled keymap
            "--userns=keep-id", "--passwd-entry=$USERNAME:*:$UID:$GID:$NAME:/root:/bin/sh",
            "--memory-swap", memory, "--pids-limit=512", "--ulimit=nofile=4096:4096",
            "--network", network]


class RotatingLog:
    """An append-only log file, rotated by size (<name>.1 .. <name>.<keep>); the lobby writes a backend's output here
    line by line, so a restart never truncates the evidence of the last session."""

    def __init__(self, path: Path, max_bytes: int, keep: int):
        self.path, self.max_bytes, self.keep = path, max_bytes, keep
        self.f: IO[bytes] | None = None

    def write(self, data: bytes) -> None:
        if self.f is None:
            self.f = open(self.path, "ab")
        if self.max_bytes and self.f.tell() + len(data) > self.max_bytes and self.f.tell() > 0:
            self.f.close()
            for i in range(self.keep - 1, 0, -1):
                src = self.path.with_name(f"{self.path.name}.{i}")
                if src.exists():
                    src.replace(self.path.with_name(f"{self.path.name}.{i + 1}"))
            if self.keep > 0:
                self.path.replace(self.path.with_name(f"{self.path.name}.1"))
            else:
                self.path.unlink(missing_ok=True)
            self.f = open(self.path, "ab")
        self.f.write(data)
        self.f.flush()

    def close(self) -> None:
        if self.f:
            self.f.close()
            self.f = None


class Manager(NewModels):
    def __init__(self, settings: Settings):
        self.s = settings
        self.catalog: Catalog = load_catalog(settings.catalog)
        self.instances: dict[str, Instance] = {m.id: self._instance(m) for m in self.catalog.models.values()}
        # "New model" (newmodels.py): the models visitors made, each its own instance, kept until deleted
        self.records: dict[str, dict] = self._load_records()
        for mid, rec in self.records.items():
            if mid in self.instances:
                log.warning("made model %s has a catalog entry's id: the catalog entry is left out", mid)
            self.instances[mid] = self._instance(model_of(rec, settings))
        self.uploads_dir = settings.state / "uploads"  # an accepted upload, held until the backend's importer has it
        self.requests_dir = settings.state / "requests"  # the operator's requests (benchwrap-demo delete <id>)
        self.quarantine = Quarantine(settings.state / "quarantine")  # uploads before they are checked
        self._creating: dict[str, asyncio.Task] = {}
        self.http = httpx.AsyncClient(timeout=httpx.Timeout(10, read=300))
        self.instances_dir = settings.state / "instances"
        self.run_dir = settings.state / "run"
        self.log_dir = settings.state / "logs"
        self._reaper: asyncio.Task | None = None
        self._shared_cache: dict[str, tuple[float, dict | None]] = {}
        self.importers_dir = settings.state / "importers"
        self._importers_cache: dict[str, tuple[float, list]] = {}

    def _instance(self, m: Model) -> Instance:
        return Instance(m, prefix=self.s.container_prefix)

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
            if m.id in self.records:
                continue  # a made model's id: it keeps it
            inst = self.instances.get(m.id)
            if inst is None:
                self.instances[m.id] = self._instance(m)
            elif inst.state in (STOPPED, ERROR):
                inst.model = m
        log.info("catalog reloaded: %s", ", ".join(cat.models))

    def visible(self) -> list[Instance]:
        """Catalog models, plus any instance still running for a model removed from the catalog."""
        return [i for mid, i in self.instances.items()
                if mid in self.catalog.models or mid in self.records or i.state in ACTIVE]

    def listed(self, show: set[str] | frozenset[str] = frozenset()) -> list[Instance]:
        """What the lobby page lists: the visible instances, an unlisted catalog entry (listed = false) only when the
        page asks for it by id (?show=<id>). Its link and join work regardless."""
        return [i for i in self.visible() if i.model.listed or i.model.id in show]

    def enabled(self) -> bool:
        return self.s.enabled_file.exists()

    def running_count(self) -> int:
        return sum(1 for i in self.instances.values() if i.state in ACTIVE)

    def describe(self, inst: Instance, client: str | None = None) -> dict:
        m = inst.model
        d = {"id": m.id, "title": m.title, "tool": m.tool, **({"toolVersion": m.tool_version} if m.tool_version else {}),
             "description": m.description, "state": inst.state,
             "users": inst.users(self.s.user_window) if inst.state == RUNNING else 0}
        if inst.started_at and inst.state in ACTIVE:
            d["startedAt"] = _iso(inst.started_at)
        if inst.error and inst.state == ERROR:
            d["error"] = inst.error
        if inst.state == RUNNING:
            d["copy"] = inst.copy
            left = inst.idle_stop_in(self.s.idle)
            if self.s.idle and left <= self.s.idle_warn:
                d["idleStopIn"] = max(0, round(left))  # "stopping in N s unless someone is active"
        kept = self.kept(inst)
        if kept:
            d["kept"] = {"stoppedAt": _iso(kept["stopped"]), "until": _iso(kept["until"])}  # until: null = until deleted
        if m.share and (inst.state in ACTIVE or kept):
            shared = self.shared(inst)
            if shared:
                d["shared"] = shared
                # the card's "Download (zip)": the shared model's project, from the work directory (download())
                if m.download and (inst.state == RUNNING or kept):
                    d["download"] = True
        if m.dynamic:
            self.describe_made(inst, d, client)
            if m.download and (inst.state == RUNNING or kept) and self.shared_project(inst):
                d["download"] = True
        elif m.importers:
            d["importers"] = self.importers(inst)
        return d

    # ------------------------------------------------------------ the card's "New model from …"

    def importers(self, inst: Instance) -> list[dict]:
        """The card's import actions: per importer id of the catalog entry {id, phrase? (the catalog's
        importer_labels: "New model from <phrase>…"), label?, params? (choice parameters, so that the card can
        preselect one)}. The label and the parameters are what the entry's backend reported the last time it ran
        (learn_importers): the lobby has no plugin installed. "all" lists what the backend reported."""
        m = inst.model
        known = {x["id"]: x for x in self._learned(m.id)}
        ids = list(known) if "all" in m.importers else [i for i in m.importers if i != "all"]
        out = []
        for i in ids:
            d = {"id": i, **{k: v for k, v in known.get(i, {}).items() if k in ("label", "params")}}
            if m.importer_labels.get(i):
                d["phrase"] = m.importer_labels[i]
            out.append(d)
        return out

    def _learned(self, mid: str) -> list[dict]:
        p = self.importers_dir / f"{mid}.json"
        try:
            mtime = p.stat().st_mtime
        except OSError:
            return []
        hit = self._importers_cache.get(mid)
        if hit and hit[0] == mtime:
            return hit[1]
        try:
            out = json.loads(p.read_text(encoding="utf-8"))
            out = out if isinstance(out, list) else []
        except (OSError, ValueError):
            out = []
        self._importers_cache[mid] = (mtime, out)
        return out

    def _remember_importers(self, items: list, mid: str = "_all") -> list:
        """Importer descriptions (as GET /api/importers lists them) as plain short text into importers/<mid>.json;
        everything learned also goes into importers/_all.json (the "+" dialog's choices)."""
        out = []
        for it in items[:20]:
            if not isinstance(it, dict) or not isinstance(it.get("id"), str) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,80}", it["id"]):
                continue
            params = []
            for p in it.get("params") or []:
                if not isinstance(p, dict) or p.get("type") != "choice" or not isinstance(p.get("id"), str):
                    continue
                choices = [{"value": c["value"][:120], "label": _text(c.get("label"), 120) or c["value"][:120]}
                           for c in (p.get("choices") or [])[:200]
                           if isinstance(c, dict) and isinstance(c.get("value"), str) and c["value"]]
                if choices:
                    params.append({"id": p["id"][:80], "label": _text(p.get("label"), 80) or p["id"][:80],
                                   "required": bool(p.get("required")), "choices": choices,
                                   **({"default": p["default"][:120]} if isinstance(p.get("default"), str) else {})})
            out.append({"id": it["id"], **({"label": _text(it.get("label"), 80)} if _text(it.get("label"), 80) else {}),
                        **({"params": params} if params else {})})
        merged = {x["id"]: x for x in self._learned("_all") if isinstance(x, dict) and "id" in x}
        merged.update({x["id"]: x for x in out})
        try:
            self.importers_dir.mkdir(parents=True, exist_ok=True)
            for name, data in ((mid, out), ("_all", list(merged.values()))) if mid != "_all" else (("_all", list(merged.values())),):
                tmp = self.importers_dir / f"{name}.json.tmp"
                tmp.write_text(json.dumps(data), encoding="utf-8")
                tmp.replace(self.importers_dir / f"{name}.json")
        except OSError as e:
            log.warning("importers %s not recorded: %s", mid, e)
        return out

    async def learn_importers(self, inst: Instance) -> None:
        """Remember what the running backend offers (GET /api/importers): each importer's label and its choice
        parameters (id, label, the choices' values and labels), as plain short text, for the card."""
        m = inst.model
        try:
            r = await self.http.get(f"http://127.0.0.1:{inst.backend_port}/api/importers", timeout=20)
            items = r.json().get("importers") if r.status_code == 200 else None
        except (httpx.HTTPError, ValueError, AttributeError):
            items = None
        if not isinstance(items, list):
            return
        self._remember_importers(items, m.id)

    # ------------------------------------------------------------ the card's "Download (zip)"

    def shared_project(self, inst: Instance) -> tuple[Path, str, str | None] | None:
        """The shared model's project directory in the work directory, the zip's top folder (the Eclipse project, as
        the backend's download names it) and the model handle; None unless the card shows a shared model whose files
        are where they must be: an imported project directly under <work>/import, or (a session with a model of its
        own) the copy <work>/<project>. Never anything else of the work directory (backend-state, the lobby's
        records), and no symbolic link on the way."""
        m = inst.model
        if not m.dynamic and (not m.share or not self.shared(inst)):
            return None
        work = self.work_dir(inst)
        try:
            rec = json.loads((work / "backend-state" / SESSION).read_text(encoding="utf-8"))
            share = rec.get("share") or {}
            handle = share.get("model") if isinstance(share.get("model"), str) else None
            if m.dynamic:  # a made model: the model its import made (the session's open one)
                handle = rec.get("current") if isinstance(rec.get("current"), str) else None
            imported = rec.get("imported") or {}
            entry = imported.get(handle) if handle and isinstance(imported, dict) else None
        except (OSError, ValueError, AttributeError):
            return None
        root = work.resolve()
        if isinstance(entry, dict):
            if entry.get("synced") or not isinstance(entry.get("dir"), str):
                return None
            d, parent = Path(entry["dir"]), root / "import"
            if not d.is_absolute():
                return None
        elif not m.empty and (not handle or handle == m.model):
            d, parent = work / m.project, root
        else:
            return None
        try:
            if d.is_symlink() or (work / "import").is_symlink():
                return None
            r = d.resolve(strict=True)
        except (OSError, RuntimeError):
            return None
        if r.parent != parent or not r.is_dir() or r.name in ("backend-state", "import"):
            return None
        parts = PurePosixPath(handle.lstrip("/")).parts if handle else ()
        top = parts[0] if parts else r.name
        return r, top, handle

    async def save_for_download(self, inst: Instance, handle: str | None) -> None:
        """A running instance writes the model to disk first (best effort: a model that is not open is on disk)."""
        if inst.state != RUNNING or not inst.puppet_port:
            return
        try:
            await self.http.post(f"http://127.0.0.1:{inst.puppet_port}/save",
                                 params={"model": handle or inst.model.model}, timeout=30)
        except httpx.HTTPError as e:
            log.warning("save before download id=%s: %s", inst.model.id, e)

    # ------------------------------------------------------------ "Share in the lobby"

    def shared(self, inst: Instance) -> dict | None:
        """What the session chose to show on its card: the model it made (an importer's), as its backend records it in
        <work>/backend-state/session.json ({"share": {"shared": true, "title", "source", "importer", "at"}}). Only
        these fields, as plain short text; nothing while sharing is off. The file goes with the work directory (a
        fresh copy, the retention), so a card never outlives its model; it survives a lobby restart with the work."""
        p = self.work_dir(inst) / "backend-state" / SESSION
        try:
            mtime = p.stat().st_mtime
        except OSError:
            return None
        hit = self._shared_cache.get(inst.model.id)
        if hit and hit[0] == mtime:
            return hit[1]
        out = None
        try:
            share = json.loads(p.read_text(encoding="utf-8")).get("share") or {}
            if isinstance(share, dict) and share.get("shared") is True and _text(share.get("title"), 120):
                out = {k: v for k, v in (("title", _text(share.get("title"), 120)),
                                         ("source", _text(share.get("source"), 240)),
                                         ("importer", _text(share.get("importer"), 80)),
                                         ("at", _text(share.get("at"), 40))) if v}
        except (OSError, ValueError, AttributeError):
            out = None
        self._shared_cache[inst.model.id] = (mtime, out)
        return out

    # ------------------------------------------------------------ kept work (resume)

    def work_dir(self, inst_or_id) -> Path:
        mid = inst_or_id if isinstance(inst_or_id, str) else inst_or_id.model.id
        return self.instances_dir / mid

    def kept(self, inst: Instance, now: float | None = None) -> dict | None:
        """The stopped instance's work that the next join resumes ({stopped, until, created}), or None (fresh)."""
        if inst.state not in (STOPPED, ERROR) or inst.fresh_next or (self.s.retain <= 0 and not inst.model.dynamic):
            return None
        return self._resumable(self.work_dir(inst), inst.model, now)

    def _resumable(self, work: Path, m: Model, now: float | None = None) -> dict | None:
        now = time.time() if now is None else now
        meta = read_meta(work)
        if not meta or not meta.get("stopped") or not self._has_model(work, m):
            return None
        stopped, created = float(meta["stopped"]), float(meta.get("created") or meta["stopped"])
        if m.dynamic:  # a made model's work is kept until it is deleted
            return {"stopped": stopped, "until": None, "created": created}
        until = stopped + self.s.retain
        if self.s.max_age:
            until = min(until, created + self.s.max_age)  # a copy lives max_age at most, resumed or not
        if now >= until:
            return None
        return {"stopped": stopped, "until": until, "created": created}

    @staticmethod
    def _has_model(work: Path, m: Model) -> bool:
        """The work has a model to resume: the copy, or (an empty session) a project an importer made."""
        if m.empty:
            imp = work / "import"
            return imp.is_dir() and any((d / ".project").is_file() for d in imp.iterdir() if d.is_dir())
        return (work / m.project).is_dir()

    # ------------------------------------------------------------ lifecycle

    async def startup(self) -> None:
        for d in (self.instances_dir, self.run_dir, self.log_dir):
            d.mkdir(parents=True, exist_ok=True)
        swept = self.quarantine.sweep()  # what an interrupted upload left
        if swept:
            log.info("quarantine: %s leftover file(s) removed", swept)
        await self.cleanup_leftovers()
        await self.resume_making()
        await self.operator_requests()
        self._reaper = asyncio.create_task(self._reap_loop())
        self._discovery = asyncio.create_task(self.discover_importers())

    async def shutdown(self) -> None:
        if self._reaper:
            self._reaper.cancel()
        for t in list(self._creating.values()) + [getattr(self, "_discovery", None)]:
            if t and not t.done():
                t.cancel()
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
                if name.startswith(self.s.container_prefix) and name not in PROTECTED_CONTAINERS:
                    log.info("leftover container %s: removing", name)
                    await self._podman("rm", "-f", "-t", "5", name)
                    await self._podman("network", "rm", name)
        # work directories: a copy that was running when the lobby died counts as stopped now (kept for a resume); the
        # rest of the rules (retention, max age, cap) are the reaper's
        for d in self.instances_dir.iterdir():
            if d.is_dir() and read_meta(d) is not None and not read_meta(d).get("stopped"):
                write_meta(d, stopped=time.time())
        await self.prune()

    def join(self, inst: Instance, fresh: bool = False) -> str:
        """Start (or keep starting) the instance; returns its state. Capacity and rate limits are the caller's. fresh:
        the start wipes the kept work of the last stop (else a join within the retention resumes it)."""
        if fresh:
            inst.fresh_next = True
        if inst.state in (STOPPED, ERROR):
            inst.state, inst.error, inst.started_at = STARTING, None, time.time()
            inst.touch()
            inst.task = asyncio.create_task(self._start(inst))
        elif inst.state == STOPPING:
            inst.start_after_stop = True
        return STARTING if inst.state == STOPPING else inst.state

    async def stop(self, inst: Instance, reason: str, keep: bool = True) -> None:
        """keep: the work stays for a resume (unless retention is off or the copy is past its max age)."""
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
        # a start that is cut short keeps the work it would have resumed (with its old stop time), not a new copy
        keep = keep and (self.s.retain > 0 or inst.model.dynamic) and not inst.fresh_next \
            and not (was == STARTING and inst.copy == FRESH)
        await self._cleanup(inst, keep=keep, stopped=was != STARTING)
        log.info("stopped id=%s (work %s)", inst.model.id, "kept" if keep else "wiped")
        inst.state = STOPPED
        inst.started_at = None
        inst.copy = None
        inst.clients.clear()
        inst.names.clear()
        await self.prune()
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
            # a resumed copy that failed to start stays kept (its stop time unchanged): "fresh copy" is the way out
            await self._cleanup(inst, keep=inst.copy == RESUMED, stopped=False)
            inst.state, inst.error, inst.started_at, inst.copy = ERROR, msg[:500], None, None
            return
        write_meta(self.work_dir(inst), created=inst.created_at, stopped=None)
        inst.state = RUNNING
        inst.touch()
        if m.importers:
            asyncio.create_task(self.learn_importers(inst))
        log.info("running id=%s puppet=:%s backend=:%s copy=%s in %.0fs", m.id, inst.puppet_port, inst.backend_port,
                 inst.copy, time.monotonic() - t0)

    async def _bring_up(self, inst: Instance) -> None:
        m = inst.model
        if not m.empty and not m.source.is_dir():
            raise StartError(f"model source missing: {m.source}")
        work = self.work_dir(inst)
        copy = work / m.project
        # an empty session (no model until a visitor makes one) resumes what an importer made in it (its backend opens
        # that model again, backend-state/session.json); without that it starts empty
        kept = None if inst.fresh_next else self._resumable(work, m)
        inst.fresh_next = False
        if m.empty and not kept:
            if work.exists():
                await self.archive(inst, "wipe")
            inst.copy, inst.created_at = FRESH, time.time()
            await asyncio.to_thread(self._empty_work, work)
            write_meta(work, created=inst.created_at, stopped=None)
        elif kept:
            # as it was, .puppet/journal.jsonl included: the historian's exact record, committed with the history
            inst.copy, inst.created_at = RESUMED, kept["created"]
        else:
            if work.exists():
                await self.archive(inst, "wipe")
            inst.copy, inst.created_at = FRESH, time.time()
            await asyncio.to_thread(self._fresh_copy, m, work, copy)
            write_meta(work, created=inst.created_at, stopped=None)
        log.info("copy id=%s %s (made %s)", m.id, inst.copy, _iso(inst.created_at))
        inst.puppet_port = self._free_port(self.s.puppet_ports, "puppet")
        inst.backend_port = self._free_port(self.s.backend_ports, "backend")

        # --- puppet container
        await self._podman("rm", "-f", "-t", "5", inst.name)
        models = f"{work}:/models" + (":rw,noexec,nosuid,nodev" if self.s.harden else "")
        args = ["run", "-d", "--name", inst.name, "--label", LABEL, "--label", f"benchwrap.lobby.model={m.id}",
                "--memory", m.memory, "-p", f"127.0.0.1:{inst.puppet_port}:8642", "-v", models]
        if m.cpus:
            args += ["--cpus", m.cpus]
        if m.mode:
            args += ["-e", f"PUPPET_MODE={m.mode}"]
        if self.s.harden:
            # one network per instance (named like its container, removed at stop): published ports work on an
            # internal network, which has no route out, and no other session's puppet is on it
            rc, out, err = await self._podman("network", "create", "--internal", "--disable-dns", "--ignore",
                                              "--label", LABEL, inst.name)
            if rc != 0:
                raise StartError(f"podman network create failed: {err.strip() or out.strip()}")
            args += hardening_args(inst.name, m.memory)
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
        if not m.empty:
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
               "BENCHWRAP_STATE_DIR": str(work / "backend-state"),
               # the compact request log (mutations, the assistant): one file per day, deleted after log_retain
               "BENCHWRAP_REQUEST_LOG_DIR": str(self.log_dir / m.id),
               # a backend with the assistant pre-warms the language model as it starts (agent.prewarm): at most once
               # per 10 min across all instances, through this shared stamp
               "BENCHWRAP_PREWARM_STAMP": str(self.s.state / "llm-prewarm")}
        # the catalog's switches: "Download model", importers (whose projects go to <work>/import = /models/import),
        # and a session that starts without a model
        if m.download:
            env["BENCHWRAP_DOWNLOAD"] = "1"
        if m.importers:
            env["BENCHWRAP_IMPORTERS"] = ",".join(m.importers)
        if m.share:
            env["BENCHWRAP_LOBBY_SHARE"] = "1"  # the workbench offers "Share in the lobby" (shared(): the card)
        if m.empty:
            env["BENCHWRAP_EMPTY"] = "1"
            env.pop("PUPPET_MODEL", None)
            env.pop("PUPPET_PROJECT", None)
        env.pop("VIRTUAL_ENV", None)  # uv run in the backend's project, not the lobby's environment
        cmd = [a.format(port=inst.backend_port, id=m.id) for a in self.s.backend_cmd]
        # the backend's output, appended (a restart never truncates it) and rotated by size: _pump
        (self.log_dir / m.id).mkdir(parents=True, exist_ok=True)
        inst.proc = await asyncio.create_subprocess_exec(
            *cmd, cwd=self.s.backend_cwd, env=env, stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT, start_new_session=True, preexec_fn=_set_pdeathsig)
        inst.log_task = asyncio.create_task(self._pump(inst.proc, self.backend_log(m.id),
                                                       f"=== {_iso(time.time())} start copy={inst.copy}\n".encode()))
        (self.run_dir / f"{m.id}.json").write_text(json.dumps({"pid": inst.proc.pid, "port": inst.backend_port}))
        backend = f"http://127.0.0.1:{inst.backend_port}"
        while True:
            if inst.proc.returncode is not None:
                raise StartError(f"backend exited ({inst.proc.returncode}); see {self.backend_log(m.id)}")
            try:
                r = await self.http.get(f"{backend}/api/status", timeout=10)
                if r.status_code == 200 and r.json().get("ok"):
                    return
            except (httpx.HTTPError, ValueError):
                pass
            await asyncio.sleep(0.5)

    def backend_log(self, mid: str) -> Path:
        return self.log_dir / f"{mid}-backend.log"

    async def _pump(self, proc, path: Path, first: bytes) -> None:
        out = RotatingLog(path, self.s.log_max, self.s.log_keep)
        try:
            out.write(first)
            while True:
                line = await proc.stdout.readline()
                if not line:
                    break
                out.write(line)
        except Exception as e:  # noqa: BLE001 - the log must never take the instance down
            log.warning("backend log %s: %s", path.name, e)
        finally:
            out.close()

    def _empty_work(self, work: Path) -> None:
        if work.exists():
            shutil.rmtree(work)
        (work / "import").mkdir(parents=True)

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
                # as the servers bind (uvicorn sets SO_REUSEADDR): a port whose old connections linger in TIME_WAIT is free
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                try:
                    sock.bind(("127.0.0.1", p))
                except OSError:
                    continue
            return p
        raise StartError(f"no free {what} port")

    async def _cleanup(self, inst: Instance, keep: bool = False, stopped: bool = True) -> None:
        """End the instance's processes; then keep its work directory (stopped: with the stop time now) or wipe it.
        The change log is archived either way."""
        m = inst.model
        work = self.work_dir(inst)
        if keep and inst.puppet_port and inst.proc and inst.proc.returncode is None:
            try:  # what the historian has not saved yet (its quiet period) goes to disk before the container goes
                await self.http.post(f"http://127.0.0.1:{inst.puppet_port}/save", params={"model": m.model}, timeout=15)
            except Exception as e:  # noqa: BLE001
                log.warning("save before stop id=%s: %s", m.id, e)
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
        if inst.log_task:
            try:
                await asyncio.wait_for(inst.log_task, 5)
            except BaseException:  # noqa: BLE001
                inst.log_task.cancel()
            inst.log_task = None
        (self.run_dir / f"{m.id}.json").unlink(missing_ok=True)
        await self._podman("rm", "-f", "-t", "5", inst.name)
        await self._podman("network", "rm", inst.name)  # its hardened network, if it has one
        if work.exists():
            await self.archive(inst, "stop" if keep else "wipe")
            if keep:
                if stopped:
                    write_meta(work, stopped=time.time())
            else:
                await asyncio.to_thread(shutil.rmtree, work, True)
        inst.puppet_port = inst.backend_port = None
        inst.streams.clear()

    # ------------------------------------------------------------ change-log archive, retention

    async def archive(self, inst_or_id, why: str) -> Path | None:
        """The model copy's history (git log --stat, plus what is not committed) into logs/<id>/changes-<time>.txt;
        skipped when the history did not change since the last archive."""
        mid = inst_or_id if isinstance(inst_or_id, str) else inst_or_id.model.id
        m = self.instances[mid].model if mid in self.instances else None
        work = self.work_dir(mid)
        meta = read_meta(work) or {}
        copy = work / (m.project if m else "")
        if not m or not (copy / ".git").exists():
            return None

        def run() -> Path | None:
            git = ["git", "-C", str(copy), "-c", "safe.directory=*"]
            head = subprocess.run(git + ["rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
            status = subprocess.run(git + ["status", "--short"], capture_output=True, text=True).stdout
            sig = f"{head}:{len(status)}"
            if meta.get("archived") == sig:
                return None
            logs = subprocess.run(git + ["log", "--stat", "--date=iso-strict"], capture_output=True, text=True).stdout
            d = self.log_dir / mid
            d.mkdir(parents=True, exist_ok=True)
            out = d / f"changes-{_stamp(time.time())}-{why}.txt"
            out.write_text(f"# {mid}: change log at {why} ({_iso(time.time())}), copy made {_iso(meta.get('created'))}\n"
                           f"# not committed:\n{status or '(nothing)'}\n\n{logs}", encoding="utf-8")
            write_meta(work, archived=sig)
            return out

        try:
            return await asyncio.to_thread(run)
        except Exception as e:  # noqa: BLE001
            log.warning("archive id=%s: %s", mid, e)
            return None

    async def prune(self, now: float | None = None) -> None:
        """Kept work past its retention or max age, kept copies beyond retain_max (oldest first), logs past
        log_retain: archived (copies) and deleted."""
        now = time.time() if now is None else now
        kept: list[tuple[float, str]] = []
        for d in list(self.instances_dir.iterdir()) if self.instances_dir.is_dir() else []:
            if not d.is_dir():
                continue
            inst = self.instances.get(d.name)
            if inst and (inst.state in ACTIVE or inst.state == STOPPING):
                continue
            if inst and inst.model.dynamic and d.name in self.records:
                continue  # a made model's work stays until it is deleted
            res = self._resumable(d, inst.model, now) if inst and self.s.retain > 0 else None
            if res:
                kept.append((res["stopped"], d.name))
            else:
                log.info("kept work id=%s: wiped (retention, max age or no longer in the catalog)", d.name)
                await self.archive(d.name, "wipe")
                await asyncio.to_thread(shutil.rmtree, d, True)
        for _, mid in sorted(kept)[:max(0, len(kept) - self.s.retain_max)]:
            log.info("kept work id=%s: wiped (more than %s kept copies)", mid, self.s.retain_max)
            await self.archive(mid, "wipe")
            await asyncio.to_thread(shutil.rmtree, self.work_dir(mid), True)
        if self.s.log_retain > 0 and self.log_dir.is_dir():
            def old_logs():
                for f in [*self.log_dir.glob("*-backend.log*"), *self.log_dir.glob("*/*")]:
                    try:
                        if f.is_file() and now - f.stat().st_mtime > self.s.log_retain:
                            f.unlink()
                    except OSError:
                        pass
            await asyncio.to_thread(old_logs)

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
        last_prune = 0.0
        while True:
            try:
                await asyncio.sleep(2)
                await self.reap()
                await self.operator_requests()
                await self.expire_failed()
                self.write_sessions()
                if time.monotonic() - last_prune > 60:
                    last_prune = time.monotonic()
                    await self.prune()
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
            elif self.s.max_age and not inst.model.dynamic and inst.created_at and time.time() - inst.created_at > self.s.max_age:
                asyncio.create_task(self.stop(inst, "max age", keep=False))
            elif inst.proc is None or inst.proc.returncode is not None:
                await self._fail(inst, f"backend exited ({inst.proc.returncode if inst.proc else '?'})")
            elif now - inst.last_container_check > 30:
                inst.last_container_check = now
                rc, state, _ = await self._podman("inspect", "-f", "{{.State.Status}}", inst.name)
                if rc != 0 or state.strip() != "running":
                    await self._fail(inst, f"puppet container {state.strip() or 'gone'}")

    def sessions(self) -> dict:
        """Who is connected now (for deploy.sh): running instances with their users' display names. Private: written
        to state/sessions.json (the service account's home), never served."""
        out = []
        for inst in self.instances.values():
            if inst.state not in ACTIVE:
                continue
            n = inst.users(self.s.user_window)
            present = set(inst.clients) | {c for c, k in inst.streams.items() if k > 0}
            out.append({"id": inst.model.id, "state": inst.state, "users": n,
                        "names": sorted({inst.names.get(c, "anonymous") for c in present}),
                        "idleSeconds": round(time.monotonic() - inst.last_activity)})
        return {"at": _iso(time.time()), "instances": out}

    def write_sessions(self) -> None:
        try:
            tmp = self.s.state / "sessions.json.tmp"
            tmp.write_text(json.dumps(self.sessions()))
            tmp.replace(self.s.state / "sessions.json")
        except OSError as e:
            log.warning("sessions.json: %s", e)

    async def _fail(self, inst: Instance, msg: str) -> None:
        log.error("failed id=%s: %s", inst.model.id, msg)
        await self.stop(inst, "failure")
        inst.state, inst.error = ERROR, msg
