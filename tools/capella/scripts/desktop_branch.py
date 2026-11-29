# SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
#
# SPDX-License-Identifier: Apache-2.0

"""Simulate work done OUTSIDE the live session (as on a desktop, or by a script): clone the shared remote, branch,
edit the model with capellambse, commit as another person, push. Feeds the M5 import.

usage: uv run --with capellambse python tools/capella/scripts/desktop_branch.py <origin.git> <workdir> [branch]
"""

import pathlib
import shutil
import subprocess
import sys
import warnings

warnings.filterwarnings("ignore")
import capellambse  # noqa: E402

origin, work = sys.argv[1], pathlib.Path(sys.argv[2])
branch = sys.argv[3] if len(sys.argv) > 3 else "desktop/eve"
shutil.rmtree(work, ignore_errors=True)
subprocess.run(["git", "clone", "-q", origin, str(work)], check=True)
subprocess.run(["git", "-C", str(work), "checkout", "-q", "-b", branch], check=True)

m = capellambse.MelodyModel(str(work / "In-Flight Entertainment System.aird"))
pcs = m.search("PhysicalComponent")
vsu = pcs.by_name("Video Server Unit")
vsu.name = "Video Server Unit (VSU)"                                            # plain rename
mlu = pcs.by_name("Media Loading Unit")
mlu.description = "<p>Loads movies and audio content <strong>before each flight</strong>.</p>"  # rich text
spare = vsu.parent.owned_components.create(name="Spare Unit")                        # new component
cmu = pcs.by_name("CMU Processor")
cmu.name = "CMU Processor (Eve)"                                                 # will conflict with a live rename
m.save()
print("created", spare.uuid)

env = {"GIT_AUTHOR_NAME": "Eve Desktop", "GIT_AUTHOR_EMAIL": "eve@example.org",
       "GIT_COMMITTER_NAME": "Eve Desktop", "GIT_COMMITTER_EMAIL": "eve@example.org"}
import os  # noqa: E402

subprocess.run(["git", "-C", str(work), "commit", "-qam", "Rename VSU, describe MLU, add Spare Unit, rename CMU"],
               check=True, env={**os.environ, **env})
subprocess.run(["git", "-C", str(work), "push", "-q", "origin", branch], check=True)
print(subprocess.run(["git", "-C", str(work), "show", "--stat", "--format=%h %an: %s", "HEAD"], capture_output=True,
                     text=True).stdout)
