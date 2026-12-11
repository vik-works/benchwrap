# SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
#
# SPDX-License-Identifier: Apache-2.0

"""Settings (environment) and the model catalog (TOML)."""

from __future__ import annotations

from dataclasses import dataclass, field
import ipaddress
import logging
import os
from pathlib import Path
import re
import shlex
import tomllib

CORE = Path(__file__).resolve().parents[2]  # core/
LOBBY = CORE / "lobby"

# never ours, whatever the configured ranges say: the live and test stacks on a dev rig
PROTECTED_PORTS = {8642, 8643, 8650, 8651, 8710, 8711, 8712, 5173, 5174, 5198, 5199}
PROTECTED_CONTAINERS = {"pm-app", "pm-test", "pm-papyrus", "pm-papyrus-dev"}


def _duration(value: str) -> float:
    """Seconds from "900", "90s", "15m", "2h", "14d"."""
    m = re.fullmatch(r"\s*([0-9.]+)\s*([smhd]?)\s*", value)
    if not m:
        raise ValueError(f"not a duration: {value!r}")
    return float(m[1]) * {"": 1, "s": 1, "m": 60, "h": 3600, "d": 86400}[m[2]]


def _ports(value: str) -> list[int]:
    """Ports from "8800-8849" or "8800-8810,8900"; protected ports dropped."""
    out: list[int] = []
    for part in value.split(","):
        part = part.strip()
        if not part:
            continue
        lo, _, hi = part.partition("-")
        out.extend(range(int(lo), int(hi or lo) + 1))
    return [p for p in out if p not in PROTECTED_PORTS]


@dataclass(frozen=True)
class Rate:
    """A token bucket: ``rate`` tokens per second, at most ``burst``. Written "<count>/<seconds>[:<burst>]" (burst
    defaults to count), e.g. "30/1:120" or "4/60"."""
    rate: float
    burst: float

    @classmethod
    def parse(cls, value: str) -> "Rate":
        m = re.fullmatch(r"\s*([0-9.]+)\s*/\s*([0-9.]+[smh]?)\s*(?::\s*([0-9.]+))?\s*", value)
        if not m:
            raise ValueError(f"not a rate (count/seconds[:burst]): {value!r}")
        count = float(m[1])
        return cls(count / _duration(m[2]), float(m[3]) if m[3] else count)


def _env(name: str, default: str) -> str:
    v = os.environ.get(name)
    return v if v not in (None, "") else default


@dataclass
class Settings:
    catalog: Path
    state: Path
    dist: Path
    host: str
    port: int
    puppet_ports: list[int]
    backend_ports: list[int]
    idle: float
    idle_warn: float  # the app warns this long before an idle stop ("I'm still here")
    max_age: float  # a model copy's lifetime (resumed or not): after it, the next start is a fresh copy
    retain: float  # a stopped instance's work (model copy, its history, backend state) is kept this long for a resume
    retain_max: int  # at most this many kept copies (the oldest goes first)
    log_retain: float  # backend logs, request logs (assistant prompts), change-log archives: deleted after this
    log_max: int  # bytes per backend log file before it rotates
    log_keep: int  # rotated backend log files kept (besides the current one)
    max_instances: int
    max_users: int
    user_window: float
    start_timeout: float
    backend_cmd: list[str]
    backend_cwd: Path
    podman: str
    harden: bool  # the puppet containers' confinement (instances.hardening_args); off only for debugging
    trusted: list
    rl_general: Rate
    rl_write: Rate
    rl_agent: Rate
    rl_spawn_ip: Rate
    rl_spawn_global: Rate
    sse_per_ip: int
    body_limit: int
    upload_limit: int  # an importer's file upload (POST /m/<id>/api/importers/<importer>/jobs) instead of body_limit
    container_prefix: str  # instance containers are <prefix><model id>; leftovers are only those with this prefix
    download_max: int  # a shared model's download from the lobby card: its project's size cap (bytes, uncompressed)

    @property
    def enabled_file(self) -> Path:
        return self.state / "enabled"

    def is_trusted(self, addr: str | None) -> bool:
        if not addr:
            return False
        try:
            ip = ipaddress.ip_address(addr)
        except ValueError:
            return False
        return any(ip in net for net in self.trusted)


def default_state() -> Path:
    return Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state") / "benchwrap-lobby"


def load_settings() -> Settings:
    return Settings(
        catalog=Path(_env("BENCHWRAP_CATALOG", str(LOBBY / "catalog.toml"))),
        state=Path(_env("BENCHWRAP_STATE", str(default_state()))),
        dist=Path(_env("BENCHWRAP_DIST", str(CORE / "app/frontend/dist"))),
        host=_env("BENCHWRAP_LOBBY_HOST", "127.0.0.1"),
        port=int(_env("BENCHWRAP_LOBBY_PORT", "8790")),
        puppet_ports=_ports(_env("BENCHWRAP_PUPPET_PORTS", "8800-8849")),
        backend_ports=_ports(_env("BENCHWRAP_BACKEND_PORTS", "8850-8899")),
        idle=_duration(_env("BENCHWRAP_IDLE", "30m")),
        idle_warn=_duration(_env("BENCHWRAP_IDLE_WARN", "2m")),
        max_age=_duration(_env("BENCHWRAP_MAX_AGE", "0")),
        retain=_duration(_env("BENCHWRAP_RETAIN", "6h")),
        retain_max=int(_env("BENCHWRAP_RETAIN_MAX", "5")),
        log_retain=_duration(_env("BENCHWRAP_LOG_RETAIN", "14d")),
        log_max=int(_env("BENCHWRAP_LOG_MAX", str(5 * 1024 * 1024))),
        log_keep=int(_env("BENCHWRAP_LOG_KEEP", "3")),
        max_instances=int(_env("BENCHWRAP_MAX_INSTANCES", "5")),
        max_users=int(_env("BENCHWRAP_MAX_USERS", "12")),
        user_window=_duration(_env("BENCHWRAP_USER_WINDOW", "40")),
        start_timeout=_duration(_env("BENCHWRAP_START_TIMEOUT", "5m")),
        backend_cmd=shlex.split(_env("BENCHWRAP_BACKEND_CMD",
                                     "uv run --frozen uvicorn benchwrap.main:app --host 127.0.0.1 --port {port}")),
        backend_cwd=Path(_env("BENCHWRAP_BACKEND_CWD", str(CORE / "app/backend"))),
        podman=_env("BENCHWRAP_PODMAN", "podman"),
        harden=_env("BENCHWRAP_PODMAN_HARDEN", "1").strip().lower() not in ("0", "false", "no", "off"),
        trusted=[ipaddress.ip_network(x.strip(), strict=False)
                 for x in _env("BENCHWRAP_TRUSTED_PROXIES", "127.0.0.1,::1").split(",") if x.strip()],
        rl_general=Rate.parse(_env("BENCHWRAP_RL_GENERAL", "30/1:120")),
        rl_write=Rate.parse(_env("BENCHWRAP_RL_WRITE", "5/1:30")),
        # the assistant (a language model on a shared GPU): plan/apply/verify calls per IP, ~4 per question
        rl_agent=Rate.parse(_env("BENCHWRAP_RL_AGENT", "30/600:10")),
        rl_spawn_ip=Rate.parse(_env("BENCHWRAP_RL_SPAWN_IP", "4/60")),
        rl_spawn_global=Rate.parse(_env("BENCHWRAP_RL_SPAWN_GLOBAL", "12/60")),
        sse_per_ip=int(_env("BENCHWRAP_SSE_PER_IP", "6")),
        body_limit=int(_env("BENCHWRAP_BODY_LIMIT", str(2 * 1024 * 1024))),
        # a specification PDF is bigger than any JSON body: only the importer upload route gets this (the backend
        # caps it once more with BENCHWRAP_IMPORT_MAX_UPLOAD)
        upload_limit=int(_env("BENCHWRAP_UPLOAD_LIMIT", str(25 * 1024 * 1024))),
        container_prefix=_env("BENCHWRAP_CONTAINER_PREFIX", "bw-"),
        # the card's "Download (zip)" of a shared model (the backend's own download has BENCHWRAP_DOWNLOAD_MAX in its
        # environment, which the catalog sets; this is the lobby's)
        download_max=int(_env("BENCHWRAP_DOWNLOAD_MAX", str(200 * 1024 * 1024))),
    )


# ---------------------------------------------------------------- catalog

ID_RE = re.compile(r"[a-z0-9][a-z0-9-]{0,39}")


@dataclass
class Model:
    id: str
    title: str
    tool: str  # capella | papyrus
    tool_version: str | None  # shown on the lobby card, e.g. "7.0.1" (the image's tool version)
    description: str
    image: str
    source: Path | None  # pristine project directory on the host (copied fresh for every start); None when empty
    model: str  # puppet model handle: workspace path of the .aird / .di ("" when empty)
    project: str  # directory name under /models in the container (= the copy's name)
    mode: str | None  # PUPPET_MODE (Capella: workbench | nowindow); None = the image's default
    memory: str
    cpus: str | None
    history: bool  # git-init the copy if the source has no repository (the backend's historian needs one)
    env: dict[str, str] = field(default_factory=dict)  # extra backend environment
    podman_args: list[str] = field(default_factory=list)
    download: bool = False  # "Download model" in the workbench (the backend's BENCHWRAP_DOWNLOAD)
    importers: list[str] = field(default_factory=list)  # importer ids offered (BENCHWRAP_IMPORTERS); "all" = every one
    # the card's action per importer id: "New model from <phrase>…" (e.g. "a EULYNX specification"); without one the
    # card names the importer by the label its backend reported (the lobby has no plugin installed)
    importer_labels: dict[str, str] = field(default_factory=dict)
    empty: bool = False  # start without a model (BENCHWRAP_EMPTY): visitors make one with an importer
    share: bool = False  # "Share in the lobby": the card may show the model the session made (default: with importers)
    listed: bool = True  # on the lobby page; an unlisted entry is reached by its link only (?show=<id>, m/<id>/)


#: the keys a [[model]] entry may have (others are reported in the log: a typo must not go unnoticed)
MODEL_KEYS = ("id", "title", "tool", "tool_version", "description", "image", "source", "project", "model", "mode",
              "memory", "cpus", "history", "env", "podman_args", "download", "importers", "importer_labels", "empty",
              "share", "listed")


#: the catalog's [legal] keys (all optional; the web UI's Legal section shows only what is set)
LEGAL_KEYS = ("operator", "contact", "imprint", "privacy", "terms", "source", "log_retention", "assistant_host")


@dataclass
class Catalog:
    models: dict[str, Model]
    backend_env: dict[str, str]
    mtime: float
    legal: dict[str, str] = field(default_factory=dict)  # [legal]: who runs this deployment, its notices


def load_catalog(path: Path) -> Catalog:
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    base = path.parent
    backend_env = {k: str(v) for k, v in (data.get("backend", {}).get("env") or {}).items()}
    models: dict[str, Model] = {}
    for m in data.get("model", []):
        mid = m["id"]
        if not ID_RE.fullmatch(mid):
            raise ValueError(f"catalog: bad model id {mid!r} (lowercase letters, digits, '-')")
        if mid in models:
            raise ValueError(f"catalog: duplicate model id {mid!r}")
        unknown = sorted(set(m) - set(MODEL_KEYS))
        if unknown:  # reported, not refused (a catalog written for a newer lobby still loads)
            logging.getLogger("benchwrap.lobby").warning("catalog: model %r: unknown key(s) %s (known: %s)", mid,
                                                         ", ".join(unknown), ", ".join(MODEL_KEYS))
        tool = m.get("tool", "capella")
        empty = bool(m.get("empty", False))
        importers = m.get("importers", [])
        if isinstance(importers, str):
            importers = [importers]
        if not isinstance(importers, list) or not all(isinstance(x, str) and x for x in importers):
            raise ValueError(f"catalog: model {mid!r}: importers is a list of importer ids")
        labels = m.get("importer_labels") or {}
        if not isinstance(labels, dict) or not all(isinstance(v, str) for v in labels.values()):
            raise ValueError(f"catalog: model {mid!r}: importer_labels is a table of importer id = \"phrase\"")
        if empty and not importers:
            raise ValueError(f"catalog: model {mid!r}: an empty session needs importers (else visitors get nothing)")
        if empty and ("source" in m or "model" in m):
            raise ValueError(f"catalog: model {mid!r}: an empty session has no source or model")
        source = None
        if not empty:
            source = Path(m["source"]).expanduser()
            if not source.is_absolute():
                source = (base / source).resolve()
        models[mid] = Model(
            id=mid, title=m.get("title", mid), tool=tool, tool_version=str(m["tool_version"]) if m.get("tool_version") else None,
            description=m.get("description", ""),
            image=m.get("image", f"{tool}-puppet:latest"), source=source, model="" if empty else m["model"],
            project=m.get("project") or (source.name if source else "model"), mode=m.get("mode") or None,
            memory=str(m.get("memory", "2g")),
            cpus=str(m["cpus"]) if m.get("cpus") else None, history=bool(m.get("history", True)),
            env={k: str(v) for k, v in (m.get("env") or {}).items()},
            podman_args=[str(a) for a in m.get("podman_args", [])],
            download=bool(m.get("download", False)), importers=list(importers),
            importer_labels={str(k): " ".join(v.split())[:80] for k, v in labels.items() if v.strip()}, empty=empty,
            share=bool(m.get("share", bool(importers))), listed=bool(m.get("listed", True)),
        )
    legal_in = data.get("legal") or {}
    unknown = sorted(set(legal_in) - set(LEGAL_KEYS))
    if unknown:
        raise ValueError(f"catalog: unknown [legal] key(s) {', '.join(unknown)} (known: {', '.join(LEGAL_KEYS)})")
    legal = {k: str(v).strip() for k, v in legal_in.items() if str(v).strip()}
    return Catalog(models, backend_env, path.stat().st_mtime, legal)
