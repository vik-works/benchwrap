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
    models_max: int = 20  # "New model": at most this many created models are stored (until deleted)
    rl_create: Rate = field(default_factory=lambda: Rate.parse("4/3600"))  # "New model": per client id and per IP
    archive_max: int = 200 * 1024 * 1024  # a project archive's uncompressed size
    archive_files: int = 5000  # a project archive's entries
    archive_ratio: float = 100.0  # a member's uncompressed : compressed (zip bomb)
    importers_cmd: list[str] = field(default_factory=list)  # lists the backend's installed importers (JSON), for "+"
    rl_create_global: Rate = field(default_factory=lambda: Rate.parse("20/3600"))  # "New model": all visitors together
    models_disk_max: int = 20 * 1024 ** 3  # "New model": bytes all made models (work + held uploads) may take
    worker_memory: int = 1024 ** 3  # the isolated archive check: address space
    worker_cpu: int = 60  # its CPU seconds
    worker_wall: float = 90.0  # its wall clock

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
        # "New model" (the lobby's "+" card): created models are kept until deleted; how many, how often per visitor
        models_max=int(_env("BENCHWRAP_MODELS_MAX", "20")),
        rl_create=Rate.parse(_env("BENCHWRAP_RL_CREATE", "4/3600")),
        archive_max=int(_env("BENCHWRAP_ARCHIVE_MAX", str(200 * 1024 * 1024))),
        archive_files=int(_env("BENCHWRAP_ARCHIVE_FILES", "5000")),
        archive_ratio=float(_env("BENCHWRAP_ARCHIVE_RATIO", "100")),
        # the importers installed in the backend's environment (their labels and choices for the "+" dialog): run once
        # at startup in BENCHWRAP_BACKEND_CWD; prints {"importers": [...]} (benchwrap.importers' __main__)
        importers_cmd=shlex.split(_env("BENCHWRAP_IMPORTERS_CMD", "uv run --frozen python -m benchwrap.importers")),
        rl_create_global=Rate.parse(_env("BENCHWRAP_RL_CREATE_GLOBAL", "20/3600")),
        models_disk_max=int(_env("BENCHWRAP_MODELS_DISK_MAX", str(20 * 1024 ** 3))),
        worker_memory=int(_env("BENCHWRAP_WORKER_MEMORY", str(1024 ** 3))),
        worker_cpu=int(_env("BENCHWRAP_WORKER_CPU", "60")),
        worker_wall=float(_env("BENCHWRAP_WORKER_WALL", "90")),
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
    dynamic: bool = False  # made with the lobby's "New model" (state/models.json), not a catalog entry


#: the keys a [[model]] entry may have (others are reported in the log: a typo must not go unnoticed)
MODEL_KEYS = ("id", "title", "tool", "tool_version", "description", "image", "source", "project", "model", "mode",
              "memory", "cpus", "history", "env", "podman_args", "download", "importers", "importer_labels", "empty",
              "share", "listed")


#: the catalog's [legal] keys (all optional; the web UI's Legal section shows only what is set)
LEGAL_KEYS = ("operator", "contact", "imprint", "privacy", "terms", "source", "log_retention", "assistant_host")


#: the keys of a [[tool]] entry: a tool image that "New model" may start a project in
TOOL_KEYS = ("id", "tool", "label", "tool_version", "versions", "profiles", "addons", "migrates", "image", "memory",
             "cpus", "mode", "env", "podman_args", "default")
#: the keys of a [[template]] entry: one way into "New model"
TEMPLATE_KEYS = ("id", "kind", "label", "description", "importer", "tool", "accept", "file_param", "phrase", "choices")
TOOLS = ("capella", "papyrus")


@dataclass
class Tool:
    """A tool image for created models ("New model"): which projects it opens (``versions`` of the detected version:
    Capella: the Capella release; Papyrus: the UML2 metamodel version; ``profiles``: the SysML versions it has), which
    it can migrate (``migrates``, offered in the refusal as a way out), and how its container runs."""
    id: str
    tool: str
    label: str
    tool_version: str | None
    versions: list[str]
    image: str
    memory: str = "2g"
    cpus: str | None = None
    mode: str | None = None
    profiles: list[str] | None = None  # None: not checked
    migrates: list[str] = field(default_factory=list)
    env: dict[str, str] = field(default_factory=dict)
    podman_args: list[str] = field(default_factory=list)
    default: bool = False  # the one an importer template of this tool runs on (else the first of the tool)
    addons: dict[str, str] | None = None  # Capella: add-on viewpoint (id or its last parts) -> versions; None: unchecked


@dataclass
class Template:
    """One way into "New model": ``kind`` project (a project archive, .zip: the tool image is picked from [[tool]]) or
    importer (an importer plugin of the backend, e.g. eulynx: a PDF or a published document, on ``tool``)."""
    id: str
    kind: str  # project | importer
    label: str
    description: str
    importer: str  # the backend importer: "project-archive" (built in) for kind project
    tool: str | None  # importer templates: a [[tool]] id or a tool name (capella | papyrus)
    accept: list[str]  # file name endings the drop area routes here (".zip", ".pdf")
    file_param: str | None = None  # the importer's file parameter (default: its only one)
    phrase: str | None = None  # "New model from <phrase>…"
    choices: bool = True  # offer the importer's choice parameters (e.g. published documents); false: files only


def version_key(v: str) -> tuple[int, ...]:
    return tuple(int(x) for x in re.findall(r"\d+", v))


def version_matches(version: str | None, pattern: str) -> bool:
    """"7.0.1" (also matches 7.0.1.x), "7.0" (7.0 and 7.0.x), "7.0.*", "*", or a range ">=6.0, <6.1"."""
    pattern = pattern.strip()
    if pattern == "*":
        return True
    if not version:
        return False
    if re.match(r"^[<>=!]", pattern):
        v = version_key(version)
        for clause in pattern.split(","):
            m = re.fullmatch(r"\s*(>=|<=|==|!=|>|<|=)\s*([0-9.]+)\s*", clause)
            if not m:
                raise ValueError(f"not a version range: {pattern!r}")
            w = version_key(m[2])
            n = max(len(v), len(w))
            a, b = v + (0,) * (n - len(v)), w + (0,) * (n - len(w))
            ok = {">=": a >= b, "<=": a <= b, "==": a == b, "=": a == b, "!=": a != b, ">": a > b, "<": a < b}[m[1]]
            if not ok:
                return False
        return True
    base = pattern[:-2] if pattern.endswith(".*") else pattern
    return version == base or version.startswith(base + ".")


@dataclass
class Catalog:
    models: dict[str, Model]
    backend_env: dict[str, str]
    mtime: float
    legal: dict[str, str] = field(default_factory=dict)  # [legal]: who runs this deployment, its notices
    tools: list[Tool] = field(default_factory=list)  # [[tool]]: images for "New model"
    templates: list[Template] = field(default_factory=list)  # [[template]]: the ways into "New model"
    namespaces: list[dict] = field(default_factory=list)  # [[namespace]]: detection rules before archive.DEFAULT_RULES

    def tool_for(self, tool: str, version: str | None, profiles: list[str] | None = None) -> Tool | None:
        """The first [[tool]] entry of that tool whose versions match (and that has the profiles), or None."""
        for t in self.tools:
            if t.tool != tool or not any(version_matches(version, p) for p in t.versions):
                continue
            if t.profiles is not None and any(p not in t.profiles for p in profiles or []):
                continue
            return t
        return None

    def match_tool(self, p: dict) -> tuple[Tool | None, str | None]:
        """The [[tool]] for a detected project (archive.Project's job data), or (None, the add-on that no entry of the
        right version has: "the add-on org.polarsys.capella.filtering 1.6", when that was the reason)."""
        problem = None
        for t in self.tools:
            if t.tool != p.get("tool") or not any(version_matches(p.get("version"), v) for v in t.versions):
                continue
            if t.profiles is not None and any(x not in t.profiles for x in p.get("profiles") or []):
                continue
            bad = _addon_mismatch(t, p.get("addons") or [])
            if bad:
                problem = problem or bad
                continue
            return t, None
        return None, problem

    def migrator_for(self, tool: str, version: str | None) -> Tool | None:
        return next((t for t in self.tools if t.tool == tool and any(version_matches(version, p) for p in t.migrates)),
                    None)

    def tool_named(self, name: str | None) -> Tool | None:
        """A [[tool]] by id, or the default (else first) entry of a tool name."""
        if not name:
            return None
        by_id = next((t for t in self.tools if t.id == name), None)
        if by_id:
            return by_id
        of_tool = [t for t in self.tools if t.tool == name]
        return next((t for t in of_tool if t.default), of_tool[0] if of_tool else None)

    def template(self, tid: str) -> Template | None:
        return next((t for t in self.templates if t.id == tid), None)


def _addon_mismatch(t: Tool, addons: list[dict]) -> str | None:
    """The first add-on viewpoint of the project whose version the tool's add-ons do not match ("the add-on X 1.6,
    this image has 1.7"); None when all match or the tool's add-ons are not listed."""
    if t.addons is None:
        return None
    for a in addons:
        vid, ver = str(a.get("id") or ""), str(a.get("version") or "")
        key = next((k for k in t.addons if vid == k or vid.endswith("." + k)), None)
        if key is None:
            return f"the add-on {vid} {ver}, which {t.label} does not have"
        if not version_matches(ver, t.addons[key]):
            return f"the add-on {vid} {ver}, while {t.label} has {t.addons[key]}"
    return None


def _strings(v, what: str) -> list[str]:
    if isinstance(v, str):
        v = [v]
    if not isinstance(v, list) or not all(isinstance(x, str) and x.strip() for x in v):
        raise ValueError(f"catalog: {what} is a list of strings")
    return [x.strip() for x in v]


def _load_tools(data: dict) -> list[Tool]:
    out: list[Tool] = []
    for t in data.get("tool", []):
        tool = t.get("tool")
        if tool not in TOOLS:
            raise ValueError(f"catalog: [[tool]] tool must be one of {', '.join(TOOLS)} (got {tool!r})")
        unknown = sorted(set(t) - set(TOOL_KEYS))
        if unknown:
            logging.getLogger("benchwrap.lobby").warning("catalog: [[tool]] %r: unknown key(s) %s (known: %s)",
                                                         t.get("id") or tool, ", ".join(unknown), ", ".join(TOOL_KEYS))
        versions = _strings(t.get("versions") or t.get("tool_version") or "*", f"[[tool]] {tool}: versions")
        migrates = _strings(t["migrates"], f"[[tool]] {tool}: migrates") if t.get("migrates") else []
        for p in versions + migrates:
            version_matches("1.0", p)  # raises on a malformed range
        tv = str(t["tool_version"]) if t.get("tool_version") else None
        tid = t.get("id") or f"{tool}-{tv or len(out) + 1}"
        if not ID_RE.fullmatch(tid.replace(".", "-")):
            raise ValueError(f"catalog: bad [[tool]] id {tid!r}")
        if any(x.id == tid for x in out):
            raise ValueError(f"catalog: duplicate [[tool]] id {tid!r}")
        if not t.get("image"):
            raise ValueError(f"catalog: [[tool]] {tid!r} needs an image")
        out.append(Tool(
            id=tid, tool=tool, label=str(t.get("label") or f"{tool.capitalize()} {tv or ''}".strip()), tool_version=tv,
            versions=versions, image=str(t["image"]), memory=str(t.get("memory", "2g")),
            cpus=str(t["cpus"]) if t.get("cpus") else None, mode=t.get("mode") or None,
            profiles=_strings(t["profiles"], f"[[tool]] {tid}: profiles") if "profiles" in t else None,
            migrates=migrates,
            env={k: str(v) for k, v in (t.get("env") or {}).items()},
            podman_args=[str(a) for a in t.get("podman_args", [])], default=bool(t.get("default", False)),
            addons={str(k): str(v) for k, v in t["addons"].items()} if isinstance(t.get("addons"), dict) else None))
    return out


def _load_templates(data: dict, tools: list[Tool]) -> list[Template]:
    out: list[Template] = []
    for t in data.get("template", []):
        tid = t.get("id")
        if not isinstance(tid, str) or not ID_RE.fullmatch(tid):
            raise ValueError(f"catalog: bad [[template]] id {tid!r}")
        if any(x.id == tid for x in out):
            raise ValueError(f"catalog: duplicate [[template]] id {tid!r}")
        unknown = sorted(set(t) - set(TEMPLATE_KEYS))
        if unknown:
            logging.getLogger("benchwrap.lobby").warning("catalog: [[template]] %r: unknown key(s) %s (known: %s)",
                                                         tid, ", ".join(unknown), ", ".join(TEMPLATE_KEYS))
        kind = t.get("kind") or ("project" if not t.get("importer") else "importer")
        if kind not in ("project", "importer"):
            raise ValueError(f"catalog: [[template]] {tid!r}: kind is project or importer")
        if kind == "project" and not tools:
            raise ValueError(f"catalog: [[template]] {tid!r}: a project template needs [[tool]] entries")
        importer = str(t.get("importer") or ("project-archive" if kind == "project" else ""))
        if not re.fullmatch(r"[A-Za-z0-9_.-]{1,80}", importer):
            raise ValueError(f"catalog: [[template]] {tid!r}: importer is an importer id")
        tool = t.get("tool")
        if kind == "importer":
            if not tool or not any(x.id == tool or x.tool == tool for x in tools):
                raise ValueError(f"catalog: [[template]] {tid!r}: tool names a [[tool]] (id or capella | papyrus)")
        accept = [a.lower() if a.startswith(".") else "." + a.lower()
                  for a in _strings(t.get("accept") or ([".zip"] if kind == "project" else []), f"[[template]] {tid}: accept")]
        out.append(Template(
            id=tid, kind=kind, importer=importer, tool=tool if kind == "importer" else None, accept=accept,
            label=str(t.get("label") or ("An Eclipse modelling project (.zip)" if kind == "project" else importer)),
            description=str(t.get("description") or ""), file_param=t.get("file_param") or None,
            phrase=" ".join(str(t["phrase"]).split())[:80] if t.get("phrase") else None,
            choices=bool(t.get("choices", True))))
    return out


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
    tools = _load_tools(data)
    templates = _load_templates(data, tools)
    if tools and not templates:  # tool images without templates: "New model" takes project archives
        templates = _load_templates({"template": [{"id": "project", "kind": "project"}]}, tools)
    namespaces = []
    for r in data.get("namespace", []):
        if r.get("tool") not in TOOLS or r.get("kind", "metamodel") not in ("metamodel", "profile", "sirius") \
                or not (r.get("uri") or r.get("pattern")):
            raise ValueError("catalog: [[namespace]] needs tool (capella | papyrus), kind (metamodel | profile | sirius) and "
                             "uri or pattern")
        if r.get("pattern"):
            re.compile(r["pattern"])
        namespaces.append({k: str(r[k]) for k in ("tool", "kind", "uri", "pattern", "version", "label") if r.get(k)}
                          | {"kind": r.get("kind", "metamodel")})
    return Catalog(models, backend_env, path.stat().st_mtime, legal, tools, templates, namespaces)
