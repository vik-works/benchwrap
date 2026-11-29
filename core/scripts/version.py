#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
#
# SPDX-License-Identifier: Apache-2.0

"""BenchWrap's version: one semver in the repository root's VERSION file, mirrored into every package that has one.

  core/scripts/version.py            the build's version: X.Y.Z when HEAD is tagged vX.Y.Z (clean tree), else
                                     X.Y.Z-dev+<commit> (the next release, built from <commit>; "+dirty" if modified)
  core/scripts/version.py --head     the same for HEAD only (what a deploy from `git archive HEAD` ships)
  core/scripts/version.py check      every mirror equals VERSION (pre-commit)
A build can be told its version: BENCHWRAP_VERSION (deploy.sh sets it to the --head version).
  core/scripts/version.py set 0.2.0  write VERSION and the mirrors

Releases are tags vX.Y.Z (.github/workflows/release.yml builds and publishes them); VERSION names the release the
tree is heading for. Bump it with `set` right after tagging, by semver: patch for fixes, minor for features, major
(from 1.0 on) for breaking changes to the puppet API or deployment.
"""

import json
import pathlib
import re
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parents[2]
SEMVER = re.compile(r"\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?")

# file -> (pattern whose group 1 is the version, how to write it)
MIRRORS = {
    "core/app/backend/pyproject.toml": (r'(?m)^version = "([^"]+)"', 'version = "{v}"'),
    "core/lobby/pyproject.toml": (r'(?m)^version = "([^"]+)"', 'version = "{v}"'),
    "core/puppet/META-INF/MANIFEST.MF": (r"(?m)^Bundle-Version: (\S+)", "Bundle-Version: {v}"),
    "tools/capella/puppet/META-INF/MANIFEST.MF": (r"(?m)^Bundle-Version: (\S+)", "Bundle-Version: {v}"),
    "tools/papyrus/puppet/META-INF/MANIFEST.MF": (r"(?m)^Bundle-Version: (\S+)", "Bundle-Version: {v}"),
    "core/app/frontend/package.json": (r'(?m)^  "version": "([^"]+)"', '  "version": "{v}"'),
}


def base() -> str:
    v = (ROOT / "VERSION").read_text().strip()
    if not SEMVER.fullmatch(v):
        sys.exit(f"VERSION: not a semver: {v!r}")
    return v


def git(*args: str) -> str:
    r = subprocess.run(["git", "-C", str(ROOT), *args], capture_output=True, text=True)
    return r.stdout.strip() if r.returncode == 0 else ""


def build(head: bool = False) -> str:
    """The version of what is checked out (used by builds and deploys); head: ignore the working tree."""
    import os
    if os.environ.get("BENCHWRAP_VERSION"):
        return os.environ["BENCHWRAP_VERSION"]
    v = base()
    built = ROOT / "BUILD"  # a deployed tree has no .git: deploy.sh writes the version it built from
    if built.exists() and not git("rev-parse", "--git-dir"):
        return built.read_text().strip()
    commit = git("rev-parse", "--short", "HEAD")
    if not commit:
        return f"{v}-dev"
    dirty = not head and bool(git("status", "--porcelain", "--untracked-files=no"))
    if git("tag", "--points-at", "HEAD").split().count(f"v{v}") and not dirty:
        return v
    return f"{v}-dev+{commit}{'.dirty' if dirty else ''}"


def check() -> int:
    v, bad = base(), []
    for f, (pat, _) in MIRRORS.items():
        p = ROOT / f
        if not p.exists():
            continue
        m = re.search(pat, p.read_text())
        if not m or m.group(1) != v:
            bad.append(f"{f}: {m.group(1) if m else 'no version'}")
    if bad:
        print(f"VERSION is {v}, but:\n  " + "\n  ".join(bad) + "\nrun core/scripts/version.py set " + v)
        return 1
    return 0


def set_version(v: str) -> None:
    if not re.fullmatch(r"\d+\.\d+\.\d+", v):
        sys.exit("set: X.Y.Z (no pre-release: OSGi bundles take X.Y.Z only)")
    (ROOT / "VERSION").write_text(v + "\n")
    for f, (pat, fmt) in MIRRORS.items():
        p = ROOT / f
        if p.exists():
            p.write_text(re.sub(pat, fmt.format(v=v), p.read_text(), count=1))
    # the frontend's lock file mirrors its version: let npm rewrite it (no install, no scripts)
    subprocess.run(["npm", "install", "--package-lock-only", "--ignore-scripts", "--no-audit", "--no-fund"],
                   cwd=ROOT / "core/app/frontend", check=True, capture_output=True)
    # the uv lock files record each project's own version too
    for proj in ("core/app/backend", "core/lobby"):
        subprocess.run(["uv", "lock", "--quiet"], cwd=ROOT / proj, check=True)
    print(f"version {v}")


if __name__ == "__main__":
    a = sys.argv[1:]
    if not a or a == ["--head"]:
        print(build(head=bool(a)))
    elif a[0] == "check":
        sys.exit(check())
    elif a[0] == "set" and len(a) == 2:
        set_version(a[1])
    else:
        sys.exit(__doc__)
