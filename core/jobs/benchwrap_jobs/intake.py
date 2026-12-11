# SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
#
# SPDX-License-Identifier: Apache-2.0

"""Uploads, the same way on every path that takes a file (the lobby's "New model", the backend's importer jobs): the
intake. core/docs/security-uploads.md has the threat model; runner.py runs what parses the file.

Intake: the body is streamed to a quarantine directory (outside every work directory, mode 0700) under a random name
(mode 0600), with a size cap counted on the bytes received (not on Content-Length) and a sha256 for the audit log. Its
type is sniffed from its first bytes (``sniff``): never from the file name or the Content-Type. The caller deletes the
file on every outcome (or moves it to where it is held); ``Quarantine.sweep`` empties the directory at start.

"""

from __future__ import annotations

from dataclasses import asdict, dataclass
import hashlib
import os
from pathlib import Path
import re
import secrets

#: file types by their first bytes
MAGIC = {"zip": (b"PK\x03\x04", b"PK\x05\x06"), "pdf": (b"%PDF-",)}
#: what an <input accept> entry means as a sniffed type
ACCEPT_TYPES = {".zip": "zip", "application/zip": "zip", "application/x-zip-compressed": "zip", ".pdf": "pdf",
                "application/pdf": "pdf"}
#: environment names never handed to a child that parses untrusted input (inherit=True filters by these)
SECRET_RE = re.compile(r"(KEY|TOKEN|SECRET|PASSW|CREDENTIAL|AUTH|COOKIE|SESSION|PRIVATE|^AGENT_|^OPENAI|^ANTHROPIC|"
                       r"^AWS_|^GH_|^GITHUB_|^SSH_|^GPG_|^BENCHWRAP_REPORT)", re.I)


class TooLarge(Exception):
    pass


def sniff(head: bytes) -> str | None:
    """"zip", "pdf", or None: from the file's first bytes only."""
    for kind, magics in MAGIC.items():
        if head.startswith(magics):
            return kind
    if head[:1024].lstrip().startswith(b"%PDF-"):  # some PDF writers put a few bytes before the header
        return "pdf"
    return None


def accepted_types(accept) -> set[str]:
    """The sniffed types an accept string (".pdf,application/pdf") or list allows; empty = not restricted."""
    items = accept.split(",") if isinstance(accept, str) else list(accept or [])
    return {ACCEPT_TYPES[a.strip().lower()] for a in items if a.strip().lower() in ACCEPT_TYPES}


@dataclass
class Received:
    path: Path
    size: int
    sha256: str
    kind: str | None  # sniffed

    def to_dict(self) -> dict:
        return {**asdict(self), "path": str(self.path)}


class Quarantine:
    """Where uploads land before they are checked: random names, private modes, emptied at start."""

    def __init__(self, root: Path):
        self.root = Path(root)

    def ensure(self) -> Path:
        self.root.mkdir(parents=True, exist_ok=True)
        os.chmod(self.root, 0o700)
        return self.root

    def new_path(self) -> Path:
        return self.ensure() / secrets.token_hex(16)

    def sweep(self) -> int:
        n = 0
        if self.root.is_dir():
            for f in self.root.iterdir():
                try:
                    if f.is_dir() and not f.is_symlink():
                        import shutil
                        shutil.rmtree(f, True)
                    else:
                        f.unlink()
                    n += 1
                except OSError:
                    pass
        return n

    async def receive(self, chunks, limit: int) -> Received:
        """Stream an async iterator of bytes into a new quarantine file; TooLarge past ``limit`` bytes (the file is
        removed then, and on any other error)."""
        path = self.new_path()
        h = hashlib.sha256()
        size, head = 0, b""
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            with os.fdopen(fd, "wb") as f:
                async for chunk in chunks:
                    if not chunk:
                        continue
                    size += len(chunk)
                    if size > limit:
                        raise TooLarge(f"the file is larger than {limit // 1048576} MB")
                    if len(head) < 2048:
                        head += chunk[:2048 - len(head)]
                    h.update(chunk)
                    f.write(chunk)
        except BaseException:
            path.unlink(missing_ok=True)
            raise
        return Received(path, size, h.hexdigest(), sniff(head))


def child_env(home: Path, inherit: bool = False, extra: dict | None = None) -> dict:
    """A sandboxed child's environment: only PATH, LANG and its own HOME (inherit: the parent's, without anything that
    looks like a secret, for a plugin that needs its settings), plus ``extra``."""
    if inherit:
        env = {k: v for k, v in os.environ.items() if not SECRET_RE.search(k)}
    else:
        env = {k: os.environ[k] for k in ("PATH", "LANG", "LC_ALL", "TZ") if k in os.environ}
    env.update({"HOME": str(home), "TMPDIR": str(home), "PYTHONDONTWRITEBYTECODE": "1"})
    env.update(extra or {})
    return env
