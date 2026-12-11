# SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
#
# SPDX-License-Identifier: Apache-2.0

"""Build step of the intake image: the Python distributions it installs (name, version, licence) into a contents
file, /usr/share/benchwrap/contents.txt in the image, and the importer plugins it found."""

from importlib.metadata import distributions, entry_points
import sys

rows = []
for d in distributions():
    m = d.metadata
    lic = m.get("License-Expression") or ((m.get("License") or "").strip().splitlines() or ["?"])[0]
    classifiers = [c.split(" :: ")[-1] for c in m.get_all("Classifier") or [] if c.startswith("License ::")]
    rows.append(f'{m["Name"]} {d.version}  {lic[:80]}{"  (" + "; ".join(classifiers) + ")" if classifiers else ""}')
with open(sys.argv[1], "w", encoding="utf-8") as f:
    f.write("\n".join(sorted(rows, key=str.lower)) + "\n")
print("installed:\n  " + "\n  ".join(sorted(rows, key=str.lower)))
print("importers:", ", ".join(sorted(ep.name for ep in entry_points(group="benchwrap.importers"))) or "none")
