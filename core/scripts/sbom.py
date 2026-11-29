#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
#
# SPDX-License-Identifier: Apache-2.0

"""Bill of materials for a release, offline and from what the repository pins.

  core/scripts/sbom.py 0.1.0            # -> dist/sbom/0.1.0/

Writes two documents:

* benchwrap-<v>.spdx      every file in the repository with its copyright and licence (REUSE: ours, and the few
                          reused files under their own holder and licence)
* benchwrap-<v>.cdx.json  CycloneDX 1.5: what benchwrap needs at run time and where it comes from. Nothing listed
                          there is distributed with a source release: npm and Python packages are installed from their
                          registries by whoever runs it, the Eclipse bundles come from the user's own installation
                          of the modelling tool. Each component says so (property benchwrap:distributed = false).

A release that ships built artefacts (a bundled web UI, a container image) redistributes code and needs that code's
notices beside it; this script reports such an artefact if it finds one in dist/.
"""

import base64
import datetime as dt
import email.parser
import json
import re
import subprocess
import sys
import tomllib
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ORG = "vikworks UG (haftungsbeschränkt)"


def prop(name: str, value: str) -> dict:
    return {"name": name, "value": value}


def npm(lock: Path, part: str) -> list[dict]:
    data = json.loads(lock.read_text(encoding="utf-8"))
    out = []
    for key, p in sorted(data.get("packages", {}).items()):
        if not key or p.get("dev") or p.get("link"):
            continue  # the project itself, build-time-only tooling, workspace links
        name = key.split("node_modules/")[-1]
        c = {
            "type": "library",
            "name": name,
            "version": p.get("version", ""),
            "purl": f"pkg:npm/{name.replace('@', '%40', 1) if name.startswith('@') else name}@{p.get('version', '')}",
            "scope": "required",
            "properties": [prop("benchwrap:part", part), prop("benchwrap:distributed", "false"),
                           prop("benchwrap:source", "npm registry")],
        }
        if p.get("license"):
            c["licenses"] = [{"expression": p["license"]}]
        if p.get("integrity", "").startswith("sha512-"):
            c["hashes"] = [{"alg": "SHA-512", "content": base64.b64decode(p["integrity"][7:]).hex()}]
        out.append(c)
    return out


def py_licence(name: str) -> str | None:
    """From the installed metadata, if the backend's (or the lobby's) environment exists."""
    norm = re.sub(r"[-_.]+", "_", name).lower()
    metas = [m for venv in ("core/app/backend/.venv", "core/lobby/.venv")
             for m in (ROOT / venv).glob("lib/python*/site-packages/*.dist-info/METADATA")]
    for meta in metas:
        if re.sub(r"[-_.]+", "_", meta.parent.name.split("-", 1)[0]).lower() != norm:
            continue
        m = email.parser.Parser().parsestr(meta.read_text(encoding="utf-8", errors="ignore"), headersonly=True)
        if m.get("License-Expression"):
            return m["License-Expression"]
        lic = m.get("License")
        if lic and len(lic) < 60 and "\n" not in lic:
            return lic
        cls = [c.split("::")[-1].strip() for c in m.get_all("Classifier") or [] if c.startswith("License ::")]
        return " AND ".join(cls) or None
    return None


def python(lock: Path, project: str, part: str = "backend") -> list[dict]:
    data = tomllib.loads(lock.read_text(encoding="utf-8"))
    out = []
    for p in data.get("package", []):
        if p["name"] == project:
            continue
        c = {
            "type": "library",
            "name": p["name"],
            "version": p.get("version", ""),
            "purl": f"pkg:pypi/{p['name']}@{p.get('version', '')}",
            "scope": "required",
            "properties": [prop("benchwrap:part", part), prop("benchwrap:distributed", "false"),
                           prop("benchwrap:source", "PyPI")],
        }
        lic = py_licence(p["name"])
        if lic:
            spdx_like = re.fullmatch(r"[A-Za-z0-9.+\-]+( (AND|OR|WITH) [A-Za-z0-9.+\-]+)*", lic.strip())
            c["licenses"] = [{"expression": lic.strip()}] if spdx_like else [{"license": {"name": lic}}]
        sdist = p.get("sdist", {}).get("hash", "")
        if sdist.startswith("sha256:"):
            c["hashes"] = [{"alg": "SHA-256", "content": sdist[7:]}]
        out.append(c)
    return out


def tools() -> list[Path]:
    """The tool parts present in this checkout (tools/<tool>/ with a puppet bundle)."""
    return sorted(d for d in (ROOT / "tools").glob("*") if (d / "puppet/META-INF/MANIFEST.MF").is_file())


def eclipse(tool: Path) -> list[dict]:
    """The core and tool bundles' Require-Bundle: provided by the user's installation of the tool, never shipped by us
    (our own bundles aside)."""
    names = []
    for manifest in (ROOT / "core/puppet/META-INF/MANIFEST.MF", tool / "puppet/META-INF/MANIFEST.MF"):
        text = manifest.read_text(encoding="utf-8").replace("\n ", "")
        req = re.search(r"^Require-Bundle:\s*(.*)$", text, re.M)
        for b in re.split(r",(?![^\"]*\")", req.group(1)) if req else []:
            n = b.split(";")[0].strip()
            if n not in names and not n.startswith("benchwrap."):
                names.append(n)
    plugins = ROOT / "vendor" / tool.name / "plugins"
    out = []
    for n in names:
        found = sorted(plugins.glob(f"{n}_*")) if plugins.is_dir() else []
        ver = found[-1].name[len(n) + 1:].removesuffix(".jar") if found else ""
        out.append({
            "type": "library",
            "name": n,
            "version": ver,
            "scope": "required",
            "properties": [prop("benchwrap:part", "puppet"), prop("benchwrap:distributed", "false"),
                           prop("benchwrap:source", f"the user's Eclipse {tool.name.capitalize()} installation"),
                           prop("benchwrap:tool", tool.name)],
        })
    return out


def image_contents(tool: Path) -> list[dict]:
    """What the tool's puppet image installs (tools/<tool>/docker/<version>/sources.txt): distributed in that image,
    pinned."""
    out = []
    label = tool.name.capitalize()
    for src in sorted((tool / "docker").glob("*/sources.txt")):
        # a "# bom: <url>" comment in sources.txt names the tool's own CycloneDX BOM
        bom = next((m.group(1) for m in re.finditer(r"^#\s*bom:\s*(\S+)", src.read_text(encoding="utf-8"), re.M)), None)
        for line in src.read_text(encoding="utf-8").splitlines():
            if not line.strip() or line.lstrip().startswith("#"):
                continue
            kind, name, version, licence, holder, url, checksum, _install = [f.strip() for f in line.split("|")]
            alg, value = checksum.split(":", 1)
            c = {
                "type": "application" if kind == tool.name else "library",
                "name": name,
                "version": version,
                "scope": "required",
                "supplier": {"name": holder},
                "licenses": [{"expression": licence}],
                "hashes": [{"alg": {"sha256": "SHA-256", "sha512": "SHA-512"}[alg], "content": value}],
                "externalReferences": [{"type": "distribution", "url": url}],
                "properties": [prop("benchwrap:part", f"puppet image ({label} {src.parent.name})"),
                               prop("benchwrap:distributed", "in the puppet image"), prop("benchwrap:kind", kind)],
            }
            if kind == tool.name and bom:  # the tool's own BOM of all its bundles, if it publishes one
                c["externalReferences"].append({"type": "bom", "url": bom})
            out.append(c)
    return out


def main() -> int:
    if len(sys.argv) != 2:
        print(__doc__, file=sys.stderr)
        return 2
    version = sys.argv[1]
    out = ROOT / "dist" / "sbom" / version
    out.mkdir(parents=True, exist_ok=True)

    spdx = out / f"benchwrap-{version}.spdx"
    subprocess.run(["uvx", "reuse", "--root", str(ROOT), "spdx", "--creator-organization", ORG, "-o", str(spdx)],
                   check=True)

    rev = subprocess.run(["git", "-C", str(ROOT), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    components = (npm(ROOT / "core/app/frontend/package-lock.json", "frontend")
                  + npm(ROOT / "core/app/router/package-lock.json", "router")
                  + python(ROOT / "core/app/backend/uv.lock", "benchwrap")
                  + python(ROOT / "core/lobby/uv.lock", "benchwrap-lobby", "lobby")
                  + [c for t in tools() for c in eclipse(t) + image_contents(t)])
    bom = {
        "bomFormat": "CycloneDX",
        "specVersion": "1.5",
        "serialNumber": f"urn:uuid:{uuid.uuid4()}",
        "version": 1,
        "metadata": {
            "timestamp": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "component": {"type": "application", "name": "benchwrap", "version": version,
                          "licenses": [{"license": {"id": "Apache-2.0"}}], "supplier": {"name": ORG},
                          "properties": [prop("benchwrap:git-commit", rev)]},
            "supplier": {"name": ORG},
        },
        "components": components,
    }
    cdx = out / f"benchwrap-{version}.cdx.json"
    cdx.write_text(json.dumps(bom, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")

    no_lic = [c["name"] for c in components if "licenses" not in c and c["properties"][0]["value"] != "puppet"]
    shipped = [p.name for p in (ROOT / "dist").glob("*") if p.is_file() and p.suffix in (".tgz", ".zip", ".tar", ".whl", ".gz")]
    print(f"{spdx.relative_to(ROOT)}")
    shipped_in_image = sum(1 for c in components if c["properties"][1]["value"] == "in the puppet image")
    print(f"{cdx.relative_to(ROOT)}: {len(components)} components; a source release distributes none of them, "
          f"the puppet images {shipped_in_image} (the tools and their add-ons)")
    if no_lic:
        print(f"  without a licence in their metadata ({len(no_lic)}): {', '.join(no_lic)}")
    if shipped:
        print(f"  built artefacts in dist/ redistribute third-party code; ship their notices too: {', '.join(shipped)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
