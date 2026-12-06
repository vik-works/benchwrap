# SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
#
# SPDX-License-Identifier: Apache-2.0

"""A project as a zip: the same rules as the backend's "Download model" (core/app/backend/benchwrap/download.py, kept
identical by tests/test_download.py), for the lobby card's download of a shared model, which works while the instance
is stopped as well.

Everything in the project directory goes in (Papyrus: .project, .di, .uml, .notation, style sheets; Capella: .aird,
.capella, .afm, images/ …; and files an importer wrote, such as NOTICE or CREDITS), under one top folder named after
the project, except what is not the model: the git history and other version-control files (.git*), the puppet's
journal (.puppet), BenchWrap's own state (.benchwrap*), Eclipse's per-workspace metadata (.metadata), and symbolic
links (they could point anywhere on the server).
"""

from __future__ import annotations

import os
import zipfile
from pathlib import Path

#: top-level names never put into a download (matched on every path component)
SKIP_PREFIXES = (".git", ".puppet", ".benchwrap", ".metadata", ".DS_Store")


class TooLarge(Exception):
    pass


def files(project: Path) -> list[Path]:
    """The project's files that go into the download, sorted (paths relative to the project)."""
    out = []
    for root, dirs, names in os.walk(project, followlinks=False):
        r = Path(root)
        dirs[:] = sorted(d for d in dirs if not d.startswith(SKIP_PREFIXES) and not (r / d).is_symlink())
        for n in sorted(names):
            p = r / n
            if n.startswith(SKIP_PREFIXES) or p.is_symlink() or not p.is_file():
                continue
            out.append(p.relative_to(project))
    return out


def write_zip(project: Path, target: Path, top: str, max_bytes: int) -> dict:
    """Zip the project into target under top/; raises TooLarge past max_bytes (uncompressed, before writing)."""
    rel = files(project)
    total = sum((project / p).stat().st_size for p in rel)
    if total > max_bytes:
        raise TooLarge(f"the project is {total // (1024 * 1024)} MB, more than the {max_bytes // (1024 * 1024)} MB a "
                       f"download may have")
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for p in rel:
            z.write(project / p, f"{top}/{p.as_posix()}")
    return {"files": len(rel), "bytes": total}
