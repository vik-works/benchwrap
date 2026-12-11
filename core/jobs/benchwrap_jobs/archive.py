# SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
#
# SPDX-License-Identifier: Apache-2.0

"""An Eclipse modelling project in a zip: the safety checks, which tool (and version) made it, and its unpacking. The
lobby's "New model" runs inspect() in an inspect-archive job (runner.py) to pick a tool image; the backend's built-in
project-archive importer runs prepare_project() in an import-prepare job. Both run in the sandbox, never in the
server's own process.

Refused (Rejected, with a message meant for the person who uploaded it): what is not a zip, encrypted members,
unknown compression, absolute paths, drive letters, backslashes or ".." in a name, symbolic links, device files, pipes,
duplicate names, more than ``max_files`` members or ``max_bytes`` uncompressed, a member compressed better than
``max_ratio`` to 1 or the whole archive better than ``max_total_ratio`` to 1 (a zip bomb), archives inside the archive
(a nested zip bomb, or files that would escape these checks), no Eclipse project or several, a project without a model
file this code knows, and model XML with a DTD (no entity expansion, no external entities: neither XXE nor "billion
laughs" can happen, because only the first elements are parsed, by expat, and a DOCTYPE or ENTITY declaration refuses
the archive).

inspect() only reads the zip's directory and the first bytes of a few members; extract() runs only after a clean
inspect, into a new directory, files only, never overwriting, every path checked again.

Detected (Project): Capella (an .aird with a .capella or .melodymodeller), its version from the .afm's viewpoint
reference, else the "Capella_Version" comment of the .capella file, else the .aird's Sirius level, else the metamodel's
namespace URI (http://www.polarsys.org/capella/core/modeller/7.0.0), and the add-on viewpoints the .afm names; Papyrus (a .di, or a .uml with a .notation), its UML2 metamodel
version from the namespace URI (http://www.eclipse.org/uml2/5.0.0/UML) mapped to the Papyrus releases that write it,
and the SysML profile it applies (SysML 1.6, 1.4, 1.1). Other tools' files (Cameo, Enterprise Architect, Rhapsody, …)
are named in the refusal.

Never unpacked: version control (.git*: an uploaded repository's hooks would run at the first commit), the puppet's
journal (.puppet), BenchWrap's state (.benchwrap*), Eclipse's workspace metadata (.metadata), macOS's __MACOSX and
.DS_Store.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import os
from pathlib import Path, PurePosixPath
import re
import stat
import zipfile

#: path components never unpacked (and not counted as the project's files); matched as prefixes, like download.py's
SKIP_PREFIXES = (".git", ".puppet", ".benchwrap", ".metadata", ".DS_Store", "__MACOSX", "Thumbs.db")
#: Eclipse makes this project in every workspace by itself: not a model
SKIP_PROJECTS = ("RemoteSystemsTempFiles",)
#: compression methods a zip may use here: stored, deflated, bzip2, lzma
METHODS = (0, 8, 12, 14)
#: a project name as the backend imports it (Eclipse allows more; these are safe as a directory name everywhere)
NAME_RE = re.compile(r"[A-Za-z0-9_.-](?:[A-Za-z0-9_. -]{0,78}[A-Za-z0-9_.-])?")

#: other tools' model files: named in the refusal, so that the person knows why
OTHER_TOOLS = {
    ".mdzip": "Cameo / MagicDraw", ".mdxml": "Cameo / MagicDraw", ".eap": "Enterprise Architect",
    ".eapx": "Enterprise Architect", ".qea": "Enterprise Architect", ".qeax": "Enterprise Architect",
    ".rpy": "Rhapsody", ".rpyx": "Rhapsody", ".sbs": "Rhapsody", ".emx": "Rational Software Architect",
    ".efx": "Rational Software Architect", ".slx": "Simulink", ".mdl": "Simulink", ".sysml": "SysML v2 (textual)",
    ".kerml": "SysML v2 (textual)", ".exml": "Modelio", ".ecore": "an EMF metamodel (Ecore)",
}

#: UML2 metamodel version (namespace URI) -> the Papyrus releases that write it
PAPYRUS_RELEASES = {
    "5.0.0": "Papyrus 1.0 or later (Eclipse Luna, 2014, onwards)",
    "4.0.0": "Papyrus 0.9 or 0.10 (Eclipse Juno or Kepler)",
    "3.0.0": "Papyrus 0.7 or 0.8 (Eclipse Helios or Indigo)",
    "2.1.0": "an early Papyrus or another UML2 tool (UML2 2.x, Eclipse Galileo or older)",
}

VERSION_RE = re.compile(r"[0-9]+(?:\.[0-9]+){1,3}")
#: What the namespace URIs of a model's root element say: data, so that a catalog adds or corrects entries ([[namespace]]
#: in the lobby's catalog, put before these). Per rule: tool (capella | papyrus), kind (metamodel: the version of the
#: tool's metamodel; profile: an applied profile, e.g. SysML), uri (exact) or pattern (a regular expression the whole URI
#: matches; its first group is the version), version (fixed instead of the group), label ("SysML {0}"), note (a caveat
#: shown with the version). Kind sirius: the .aird's DAnalysis version (the Sirius level) -> the Capella release.
#:
#: Capella (checked against the 6.0.0 and 7.0.1 products): the .afm's viewpoint reference
#: (vpId org.polarsys.capella.core.viewpoint, version x.y.z) is the release and comes first; Capella opens only its own
#: major.minor ("Wrong model version detected"). Without an .afm: the namespaces' suffix (6.0 and 6.1 share /6.0.0),
#: told apart by the .aird's Sirius level (15.0.0.* = 6.0, 15.1.0.* = 6.1, 15.4.* = 7.0). There is no Capella 6.0.1.
DEFAULT_RULES = [
    {"tool": "capella", "kind": "sirius", "pattern": r"15\.0\.0(\..*)?", "version": "6.0"},
    {"tool": "capella", "kind": "sirius", "pattern": r"15\.1\.0(\..*)?", "version": "6.1"},
    {"tool": "capella", "kind": "sirius", "pattern": r"15\.4(\..*)?", "version": "7.0"},
    {"tool": "capella", "kind": "metamodel", "uri": "http://www.polarsys.org/capella/core/modeller/6.0.0",
     "version": "6.0.0", "note": "Capella 6.0 or 6.1: the project has no .afm to tell them apart"},
    {"tool": "capella", "kind": "metamodel",
     "pattern": r"http://www\.polarsys\.org/capella/core/modeller/([0-9]+\.[0-9]+\.[0-9]+)"},
    {"tool": "papyrus", "kind": "metamodel", "pattern": r"http://www\.eclipse\.org/uml2/([0-9]+\.[0-9]+\.[0-9]+)/UML"},
    {"tool": "papyrus", "kind": "profile", "pattern": r"http://www\.eclipse\.org/papyrus/sysml/([0-9]+\.[0-9]+)/.*",
     "label": "SysML {0}"},
    {"tool": "papyrus", "kind": "profile", "uri": "http://www.eclipse.org/papyrus/0.7.0/SysML", "label": "SysML 1.1"},
]


def match_rules(rules: list[dict], tool: str, kind: str, uris) -> list[tuple[str | None, str | None]]:
    """(version, label) for every URI a rule of that tool and kind recognises (the first rule that matches a URI)."""
    out = []
    for u in uris:
        for r in rules:
            if r.get("tool") != tool or r.get("kind") != kind:
                continue
            m = None
            if r.get("uri"):
                ok = u == r["uri"]
            else:
                m = re.fullmatch(r.get("pattern") or "(?!)", u)
                ok = bool(m)
            if ok:
                v = r.get("version") or (m.group(1) if m and m.groups() else None)
                out.append((v, (r.get("label") or r.get("note") or "").format(v) or None))
                break
    return out
HEAD = 256 * 1024  # bytes of a model file read for its namespaces (the root element declares them all)
#: archives inside the archive: refused (by name and by their first bytes)
NESTED_EXT = (".zip", ".jar", ".war", ".ear", ".7z", ".rar", ".gz", ".tgz", ".bz2", ".xz", ".zst", ".tar", ".cab",
              ".iso", ".dmg", ".lz", ".lzma", ".z")
NESTED_MAGIC = (b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08", b"\x1f\x8b", b"7z\xbc\xaf", b"Rar!", b"BZh",
                b"\xfd7zXZ", b"\x28\xb5\x2f\xfd")


class Rejected(Exception):
    """The archive is refused. ``kind``: broken | unsafe | too-large | projects | unsupported | no-model; ``message``
    is meant for the person who uploaded it; ``detected``: what was recognised all the same (a tool), or None."""

    def __init__(self, kind: str, message: str, detected: dict | None = None):
        super().__init__(message)
        self.kind, self.message, self.detected = kind, message, detected


@dataclass
class Limits:
    max_bytes: int = 200 * 1024 * 1024  # uncompressed, all members
    max_files: int = 5000
    max_ratio: float = 100.0  # uncompressed : compressed, per member (members under 1 MB are not checked)
    max_member: int = 100 * 1024 * 1024
    max_total_ratio: float = 50.0  # uncompressed : compressed, the whole archive (when it unpacks to over 10 MB)

    @classmethod
    def from_env(cls, env=os.environ) -> "Limits":
        d = cls()
        return cls(max_bytes=int(env.get("BENCHWRAP_ARCHIVE_MAX") or d.max_bytes),
                   max_files=int(env.get("BENCHWRAP_ARCHIVE_FILES") or d.max_files),
                   max_ratio=float(env.get("BENCHWRAP_ARCHIVE_RATIO") or d.max_ratio),
                   max_member=int(env.get("BENCHWRAP_ARCHIVE_MAX") or d.max_member),
                   max_total_ratio=float(env.get("BENCHWRAP_ARCHIVE_RATIO") or d.max_ratio) / 2)

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class Project:
    tool: str  # capella | papyrus
    version: str | None  # Capella: the release (7.0.1) or the metamodel's (7.0.0); Papyrus: the UML2 metamodel's (5.0.0)
    label: str  # "Capella 7.0.1", "Papyrus (UML2 5.0.0, SysML 1.6)"
    name: str  # the Eclipse project name (its .project, else the folder's)
    root: str  # the project's folder in the zip ("" = the zip's top level)
    model: str  # the model file, relative to the project (the .aird or .di)
    files: int
    bytes: int
    metamodel: str | None = None  # the metamodel version from the namespace URI
    release: str | None = None  # Papyrus: the releases that write this UML2 version
    profiles: list[str] = field(default_factory=list)  # Papyrus: "SysML 1.6"
    has_project_file: bool = True  # False: the folder had no .project (one is written when it is unpacked)
    addons: list[dict] = field(default_factory=list)  # Capella: the .afm's other viewpoints [{id, version}]
    sirius: str | None = None  # Capella: the .aird's DAnalysis version (the Sirius level)
    note: str | None = None  # a caveat about the version ("Capella 6.0 or 6.1: …")

    def to_dict(self) -> dict:
        return asdict(self)

    def to_job_data(self) -> dict:
        """The inspect-archive job's data (runner.py's contract: tool, version, model_file, project, files, bytes, and
        the rest of what was detected)."""
        d = self.to_dict()
        d["project"], d["model_file"] = d.pop("name"), d.pop("model")
        return d


def _skipped(parts: tuple[str, ...]) -> bool:
    return any(p.startswith(SKIP_PREFIXES) for p in parts)


def _clean_name(raw: str) -> tuple[str, ...]:
    """A member's path as components; raises Rejected for what could land outside the target directory."""
    if "\x00" in raw or any(ord(c) < 32 for c in raw):
        raise Rejected("unsafe", "The archive has a file name with control characters.")
    name = raw.replace("\\", "/")
    if name.startswith("/") or re.match(r"^[A-Za-z]:", name):
        raise Rejected("unsafe", f"The archive has an absolute path ({raw[:80]}).")
    parts = tuple(p for p in name.split("/") if p not in ("", "."))
    if ".." in parts:
        raise Rejected("unsafe", f"The archive has a path that leads out of its folder ({raw[:80]}).")
    if len(parts) > 40 or any(len(p.encode()) > 255 for p in parts):
        raise Rejected("unsafe", "The archive has a path that is too long or too deep.")
    return parts


def _members(z: zipfile.ZipFile, limits: Limits) -> list[tuple[tuple[str, ...], zipfile.ZipInfo]]:
    """Every member that is a file, checked; directories and skipped names left out."""
    infos = z.infolist()
    if len(infos) > limits.max_files:
        raise Rejected("too-large", f"The archive has {len(infos)} entries, more than the {limits.max_files} allowed.")
    out, seen, total, packed = [], set(), 0, 0
    for i in infos:
        parts = _clean_name(i.filename)
        if i.flag_bits & 0x1:
            raise Rejected("unsafe", "The archive is encrypted (password-protected): upload it without a password.")
        if i.compress_type not in METHODS:
            raise Rejected("broken", f"The archive uses a compression method this sandbox does not read ({i.compress_type}).")
        if i.create_system == 3:  # Unix: the file type is in the high bits
            mode = i.external_attr >> 16
            if stat.S_ISLNK(mode):
                raise Rejected("unsafe", f"The archive has a symbolic link ({i.filename[:80]}): zip the files themselves.")
            if stat.S_ISCHR(mode) or stat.S_ISBLK(mode) or stat.S_ISFIFO(mode) or stat.S_ISSOCK(mode):
                raise Rejected("unsafe", f"The archive has a device file or pipe ({i.filename[:80]}).")
        if i.is_dir() or not parts:
            continue
        key = "/".join(parts).casefold()
        if key in seen:
            raise Rejected("unsafe", f"The archive has the same file twice ({i.filename[:80]}).")
        seen.add(key)
        if _skipped(parts):
            continue
        if i.file_size > limits.max_member:
            raise Rejected("too-large", f"{parts[-1]} is {i.file_size // 1048576} MB unpacked, more than the "
                                        f"{limits.max_member // 1048576} MB a file may have.")
        if i.file_size > 1024 * 1024 and i.file_size > limits.max_ratio * max(1, i.compress_size):
            raise Rejected("unsafe", f"{parts[-1]} is compressed more than {limits.max_ratio:.0f} to 1: refused as a "
                                     f"possible zip bomb.")
        total += i.file_size
        packed += i.compress_size
        if total > limits.max_bytes:
            raise Rejected("too-large", f"The archive unpacks to more than {limits.max_bytes // 1048576} MB.")
        out.append((parts, i))
    if total > 10 * 1024 * 1024 and total > limits.max_total_ratio * max(1, packed):
        raise Rejected("unsafe", f"The archive is compressed more than {limits.max_total_ratio:.0f} to 1 as a whole: "
                                 f"refused as a possible zip bomb.")
    return out


def _nested(z: zipfile.ZipFile, members) -> list[str]:
    """Members that are archives themselves (by name or by their first bytes)."""
    out = []
    for parts, i in members:
        if _ext(parts) in OTHER_TOOLS:
            continue  # another tool's file (some are zips): named in its own refusal
        if _ext(parts) in NESTED_EXT or (i.file_size >= 4 and _read_head(z, i, 8).startswith(NESTED_MAGIC)):
            out.append("/".join(parts))
    return out


def _ext(parts: tuple[str, ...]) -> str:
    return PurePosixPath(parts[-1]).suffix.lower()


def _read_head(z: zipfile.ZipFile, info: zipfile.ZipInfo, n: int = HEAD) -> bytes:
    with z.open(info) as f:
        return f.read(n)


class _Stop(Exception):
    pass


def xml_head(data: bytes, elements: int = 1, text_of: str | None = None) -> tuple[list[tuple[str, dict]], list[str], str | None]:
    """The first ``elements`` start tags (name, attributes) and the comments before them, from at most the given bytes,
    parsed by expat with no DTD at all: a DOCTYPE or an ENTITY declaration raises Rejected (unsafe), so neither
    external entities (XXE) nor entity expansion ("billion laughs") can happen. ``text_of``: also the text of the first
    element of that name (the .project's <name>)."""
    from xml.parsers import expat

    if b"<!DOCTYPE" in data or b"<!ENTITY" in data:
        raise Rejected("unsafe", "A model file declares a DTD or entities (<!DOCTYPE, <!ENTITY): refused.")
    p = expat.ParserCreate()
    p.SetParamEntityParsing(expat.XML_PARAM_ENTITY_PARSING_NEVER)
    tags: list[tuple[str, dict]] = []
    comments: list[str] = []
    text: list[str] = []
    state = {"in": False, "done": False}

    def refuse(*_a):
        raise Rejected("unsafe", "A model file declares a DTD or entities: refused.")

    def start(name, attrs):
        if len(tags) < elements:
            tags.append((name, attrs))
        if text_of and name == text_of and not state["done"]:
            state["in"] = True
        if len(tags) >= elements and (not text_of or state["done"]):
            raise _Stop

    def end(name):
        if state["in"] and name == text_of:
            state["in"], state["done"] = False, True
            if len(tags) >= elements:
                raise _Stop

    def chars(c):
        if state["in"] and sum(map(len, text)) < 1000:
            text.append(c)

    p.StartDoctypeDeclHandler = refuse
    p.EntityDeclHandler = refuse
    p.ExternalEntityRefHandler = refuse
    p.CommentHandler = lambda c: len(comments) < 20 and comments.append(c[:200])
    p.StartElementHandler = start
    p.EndElementHandler = end
    p.CharacterDataHandler = chars
    try:
        p.Parse(data, False)
    except _Stop:
        pass
    except expat.ExpatError as e:
        if not tags:
            raise Rejected("broken", f"A model file is not readable XML ({e}).") from None
    return tags, comments, ("".join(text).strip() or None) if text_of else None


def _project_name(data: bytes) -> str | None:
    _, _, name = xml_head(data, 1, "name")
    return name


def _version_key(v: str) -> tuple[int, ...]:
    return tuple(int(x) for x in re.findall(r"\d+", v))


def inspect(path: Path, limits: Limits | None = None, rules: list[dict] | None = None) -> Project:
    """What the zip holds; raises Rejected (see the module's docstring). rules: namespace rules before DEFAULT_RULES."""
    limits = limits or Limits()
    rules = [*(rules or []), *DEFAULT_RULES]
    try:
        z = zipfile.ZipFile(path)
    except (zipfile.BadZipFile, OSError, ValueError, NotImplementedError) as e:
        raise Rejected("broken", "This is not a zip archive, or it is damaged." + (f" ({e})" if str(e) else "")) from None
    with z:
        try:
            members = _members(z, limits)
            return _detect(z, members, path, rules)
        except Rejected:
            raise
        except (zipfile.BadZipFile, OSError, ValueError, NotImplementedError, EOFError, RuntimeError) as e:
            raise Rejected("broken", f"The archive is damaged ({str(e)[:120]}).") from None


def _detect(z: zipfile.ZipFile, members: list, path: Path, rules: list[dict]) -> Project:
    if not members:
        raise Rejected("no-model", "The archive is empty.")
    projects = sorted({parts[:-1] for parts, _ in members if parts[-1] == ".project"
                       and not (parts[:-1] and parts[-2] in SKIP_PROJECTS)})
    has_file = True
    if len(projects) > 1:
        names = ", ".join("/".join(p) or "(top level)" for p in projects[:6])
        raise Rejected("projects", f"The archive holds {len(projects)} Eclipse projects ({names}{', …' if len(projects) > 6 else ''}): "
                                   f"upload one project per model.")
    if projects:
        root = projects[0]
    else:
        # no .project: the folder that holds the model files (all in one), else refused
        modelish = [parts for parts, _ in members if _ext(parts) in (".aird", ".capella", ".melodymodeller", ".di", ".uml",
                                                                      ".notation")]
        if not modelish:
            _refuse_other(members)
            raise Rejected("projects", "The archive holds no Eclipse project (no .project file) and no model file. Zip the "
                                       "project's folder (in Capella or Papyrus: File > Export > General > Archive File).")
        tops = {p[:1] if len(p) > 1 else () for p in modelish}
        if len(tops) != 1:
            raise Rejected("projects", "The archive has model files in several folders and no .project file: upload one "
                                       "project per model.")
        root, has_file = tops.pop(), False
    n = len(root)
    inside = [(parts[n:], i) for parts, i in members if parts[:n] == root and len(parts) > n]
    exts = {}
    for parts, i in inside:
        exts.setdefault(_ext(parts), []).append((parts, i))
    files, size = len(inside), sum(i.file_size for _, i in inside)
    name = None
    if has_file:
        name = _project_name(_read_head(z, next(i for parts, i in inside if parts == (".project",)), 64 * 1024))
    if not name or not NAME_RE.fullmatch(name) or name in (".", ".."):
        fallback = root[-1] if root else Path(path).stem
        name = re.sub(r"[^A-Za-z0-9_. -]+", "", fallback).strip(" ") or "Model"
        name = name[:80].strip(" ") or "Model"
    folder = "/".join(root)

    capella_models = exts.get(".capella", []) + exts.get(".melodymodeller", [])
    airds = exts.get(".aird", [])
    dis = exts.get(".di", [])
    umls = exts.get(".uml", [])
    notations = exts.get(".notation", [])
    is_capella = bool(airds and capella_models)
    is_papyrus = bool(dis or (umls and notations))
    if is_capella and is_papyrus:
        raise Rejected("unsupported", "The project has both Capella and Papyrus model files: upload one tool's project.")
    if not is_capella and not is_papyrus:
        _refuse_other(inside)
    nested = _nested(z, inside)
    if nested:
        raise Rejected("unsafe", f"The archive holds {len(nested)} archive(s) inside ({', '.join(nested[:3])}"
                                 f"{', …' if len(nested) > 3 else ''}): unpack them, or leave them out.")

    def pick(cands, stem_first):
        by_stem = [c for c in cands if PurePosixPath(c[0][-1]).stem == stem_first]
        top = sorted(cands, key=lambda c: (len(c[0]), c[0]))
        return (by_stem or top)[0]

    if is_capella:
        aird = pick(airds, name)
        stem = PurePosixPath(aird[0][-1]).stem
        cap = pick(capella_models, stem)
        tags, comments, _ = xml_head(_read_head(z, cap[1]))
        found = match_rules(rules, "capella", "metamodel", tags[0][1].values() if tags else ())
        metamodel = next((v for v, _ in found if v), None)
        note = next((n for _, n in found if n), None)
        # 1. the .afm's viewpoint references: the release, and the add-ons' viewpoints
        version, addons = None, []
        afm = [c for c in exts.get(".afm", []) if PurePosixPath(c[0][-1]).stem == stem] or exts.get(".afm", [])
        if afm:
            for tag, attrs in xml_head(_read_head(z, afm[0][1], 64 * 1024), 40)[0]:
                if not tag.endswith("viewpointReferences") or not VERSION_RE.fullmatch(attrs.get("version") or ""):
                    continue
                if attrs.get("vpId") == "org.polarsys.capella.core.viewpoint":
                    version = attrs["version"]
                elif isinstance(attrs.get("vpId"), str) and len(addons) < 20:
                    addons.append({"id": attrs["vpId"][:120], "version": attrs["version"]})
        # 2. the .capella's "Capella_Version" comment
        if not version:
            version = next((m.group(1) for c in comments if (m := re.fullmatch(r"\s*Capella_Version_(\S+)\s*", c))
                            and VERSION_RE.fullmatch(m.group(1))), None)
        # 3. the .aird's Sirius level, 4. the namespaces
        sirius = None
        for tag, attrs in xml_head(_read_head(z, aird[1]), 3)[0]:
            if tag.endswith("DAnalysis") and VERSION_RE.fullmatch(attrs.get("version") or ""):
                sirius = attrs["version"]
        if version:
            note = None
        else:
            by_sirius = next((v for v, _ in match_rules(rules, "capella", "sirius", [sirius] if sirius else []) if v), None)
            if by_sirius:
                version, note = by_sirius, None
            else:
                version = metamodel
        label = f"Capella {version}" if version else "Capella (version unknown)"
        return Project("capella", version, label, name, folder, "/".join(aird[0]), files, size, metamodel=metamodel,
                       has_project_file=has_file, addons=addons, sirius=sirius, note=note)
    if is_papyrus:
        di = pick(dis, name) if dis else None
        stem = PurePosixPath(di[0][-1]).stem if di else name
        uml = pick(umls, stem) if umls else None
        tags = xml_head(_read_head(z, uml[1]))[0] if uml else []
        uris = list(tags[0][1].values()) if tags else []
        version = next((v for v, _ in match_rules(rules, "papyrus", "metamodel", uris) if v), None)
        profiles = sorted({lbl or f"profile {v}" for v, lbl in match_rules(rules, "papyrus", "profile", uris)},
                          key=_version_key)
        # (the .notation's GMF namespace has been the same for every Papyrus release: it tells nothing)
        bits = [f"UML2 {version}" if version else "UML2 version unknown", *profiles]
        model = di or pick(notations, stem)
        return Project("papyrus", version, f"Papyrus ({', '.join(bits)})", name, folder, "/".join(model[0]), files,
                       size, metamodel=version, release=PAPYRUS_RELEASES.get(version or ""), profiles=profiles,
                       has_project_file=has_file)
    if airds:
        raise Rejected("unsupported", "The project has Sirius representations (.aird) but no Capella model (.capella): "
                                      "this sandbox opens Capella and Papyrus projects.")
    if umls:
        raise Rejected("unsupported", "The project has a UML model (.uml) without Papyrus' files (.di, .notation): open it "
                                      "in Papyrus once and save, then upload the project.")
    _refuse_other(inside)
    raise Rejected("no-model", "The project has no model file this sandbox knows: Capella (.aird with .capella) or "
                               "Papyrus (.di, .uml, .notation).")


def _refuse_other(members) -> None:
    tools = sorted({OTHER_TOOLS[_ext(p)] for p, _ in members if _ext(p) in OTHER_TOOLS})
    if tools:
        raise Rejected("unsupported", f"This looks like a model from {' and '.join(tools)}. This sandbox opens Eclipse "
                                      f"Capella and Papyrus projects only.", {"tool": tools[0]})


def extract(path: Path, project: Project, dest: Path, name: str | None = None, limits: Limits | None = None) -> Path:
    """Unpack the project's files (as inspect found them, the skipped names left out) to dest/<name>, a new directory;
    every byte counted against the limits again (a member's header may lie). Writes a .project when the archive had
    none, and sets the .project's name when ``name`` differs from the project's. Returns the directory."""
    limits = limits or Limits()
    name = name or project.name
    if not NAME_RE.fullmatch(name):
        raise Rejected("unsafe", f"Not a usable project name: {name!r}")
    target = (dest / name)
    target.mkdir(parents=False, exist_ok=False)
    root = tuple(p for p in project.root.split("/") if p)
    total = 0
    with zipfile.ZipFile(path) as z:
        for parts, info in _members(z, limits):
            if parts[:len(root)] != root or len(parts) <= len(root):
                continue
            rel = parts[len(root):]
            out = target.joinpath(*rel)
            if not out.resolve().is_relative_to(target.resolve()):
                raise Rejected("unsafe", f"The archive has a path that leads out of its folder ({info.filename[:80]}).")
            out.parent.mkdir(parents=True, exist_ok=True)
            written = 0
            with z.open(info) as src, open(out, "xb") as dst:
                while chunk := src.read(1024 * 1024):
                    written += len(chunk)
                    total += len(chunk)
                    if written > info.file_size or written > limits.max_member or total > limits.max_bytes:
                        raise Rejected("unsafe", f"{rel[-1]} unpacks to more than its archive entry says: refused.")
                    dst.write(chunk)
    pf = target / ".project"
    if not pf.is_file():
        pf.write_text(PROJECT_FILE.format(name=_xml(name)), encoding="utf-8")
    elif name != project.name:
        text = pf.read_text(encoding="utf-8", errors="replace")
        pf.write_text(re.sub(r"<name>\s*[^<]*?\s*</name>", f"<name>{_xml(name)}</name>", text, count=1), encoding="utf-8")
    return target


def _xml(s: str) -> str:
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


PROJECT_FILE = """<?xml version="1.0" encoding="UTF-8"?>
<projectDescription>
\t<name>{name}</name>
\t<comment></comment>
\t<projects>
\t</projects>
\t<buildSpec>
\t</buildSpec>
\t<natures>
\t</natures>
</projectDescription>
"""


def prepare_project(params: dict, inputs: list, out_dir: Path, emit) -> dict:
    """The built-in "project-archive" importer's prepare phase (in the sandbox): check the archive, unpack the project
    into out_dir. params: limits and rules (else BENCHWRAP_ARCHIVE_* and the defaults), _context: tool (the session's:
    a project of another tool is refused), taken (project names in use: the project gets "<name>-2" then)."""
    upload = Path(inputs[0]) if inputs else None
    emit({"stage": "Check the archive", "status": "running"})
    if upload is None:
        raise Rejected("broken", "No archive was uploaded.")
    with open(upload, "rb") as f:
        if not f.read(4).startswith((b"PK\x03\x04", b"PK\x05\x06")):
            raise Rejected("broken", "The file is not a zip archive.")
    limits = Limits(**params["limits"]) if params.get("limits") else Limits.from_env()
    context = params.get("_context") or {}
    p = inspect(upload, limits, params.get("rules") or None)
    emit({"stage": "Check the archive", "status": "done", "counts": {"files": p.files, "MB": round(p.bytes / 1048576, 1)}})
    emit({"stage": "Tool and version", "status": "running"})
    tool = context.get("tool")
    if tool and tool not in (p.tool, "*"):
        raise Rejected("unsupported", f"This is a {p.label} project; this session runs {tool}.")
    emit({"stage": "Tool and version", "status": "done",
          "message": p.label + (f" ({p.release})" if p.release else "") + (f" ({p.note})" if p.note else "")})
    emit({"stage": "Unpack", "status": "running", "message": p.name})
    taken = {str(t).lower() for t in context.get("taken") or ()}
    name, n = p.name, 1
    while name.lower() in taken:
        n += 1
        name = f"{p.name[:74]}-{n}"
    dest = extract(upload, p, Path(out_dir), name=name, limits=limits)
    files = sum(1 for q in dest.rglob("*") if q.is_file())
    emit({"stage": "Unpack", "status": "done", "message": name if name == p.name else f"{p.name} as {name}",
          "counts": {"files": files}})
    return {"project": dest.name, "meta": {"title": p.name}, "detected": p.label}
