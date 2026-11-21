#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
#
# SPDX-License-Identifier: Apache-2.0

"""Pre-commit guard: keep third-party content out, or clearly marked as theirs.

1. Nothing that would redistribute someone else's software or models: Capella itself (vendor/), sample models
   (models/), build output, jars and archives, Capella/Sirius model files.
2. A newly added file that carries a foreign copyright or licence notice must not get our SPDX header: it has to be
   listed in REUSE.toml with its own holder and licence (precedence = "override"), so reuse lint and the release SBOM
   attribute it correctly.

Usage (pre-commit passes the staged file names): check_third_party.py FILE...
"""

import re
import subprocess
import sys
import tomllib
from fnmatch import fnmatch
from pathlib import Path

OURS = "vikworks UG (haftungsbeschränkt)"

NEVER = [
    (re.compile(r"^(vendor|models|build|out|dist)/"), "third-party or build output directory"),
    (re.compile(r"(^|/)node_modules/"), "installed dependencies"),
    (re.compile(r"\.(jar|war|zip|tgz|tar|tar\.gz|tar\.xz|7z)$"), "binary archive"),
    (re.compile(r"\.(aird|airdfragment|capella|capellafragment|melodymodeller|melodyfragment|afm|odesign)$"),
     "Capella / Sirius model file (models stay out of the repository)"),
]

FOREIGN = [
    re.compile(r"(?i)copyright\s*(\(c\)|©)"),
    # written so that this file's own source does not match them
    re.compile(r"(?i)\blicensed\s+under\b"),
    re.compile(r"@license(?=\s)"),
    re.compile(r"(?i)permission\s+is\s+hereby\s+granted"),
    re.compile(r"(?i)eclipse\s+public\s+license"),
]


def reuse_paths() -> list[str]:
    try:
        data = tomllib.loads(Path("REUSE.toml").read_text(encoding="utf-8"))
    except FileNotFoundError:
        return []
    out: list[str] = []
    for a in data.get("annotations", []):
        p = a.get("path", [])
        out.extend([p] if isinstance(p, str) else p)
    return out


def added_files() -> set[str]:
    r = subprocess.run(["git", "diff", "--cached", "--name-only", "--diff-filter=A"], capture_output=True, text=True)
    return set(r.stdout.split())


def main(files: list[str]) -> int:
    problems: list[str] = []
    for f in files:
        for rx, why in NEVER:
            if rx.search(f):
                problems.append(f"{f}: {why}; keep it out of the repository")
    listed = reuse_paths()
    for f in sorted(added_files() & set(files)):
        if any(fnmatch(f, p) for p in listed):
            continue  # attributed in REUSE.toml
        try:
            text = Path(f).read_text(encoding="utf-8", errors="ignore")
        except (FileNotFoundError, IsADirectoryError):
            continue
        head = text[:4000]
        if OURS in head and any(rx.search(head) for rx in FOREIGN):
            problems.append(
                f"{f}: carries our SPDX header next to a foreign copyright/licence notice. If it is reused, remove our "
                "header and list it in REUSE.toml with its own holder and licence (precedence = \"override\")."
            )
    for p in problems:
        print(p, file=sys.stderr)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
