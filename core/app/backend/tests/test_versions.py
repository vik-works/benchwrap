# SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
#
# SPDX-License-Identifier: Apache-2.0

"""Versions of a model's history (historian.py): named versions (git tags), resolving a version, restoring one as a
new commit; undo from the history (gitundo.py) never reaches past a restore. A real repository, no puppet.

    cd core/app/backend && python3 -m unittest discover -s tests -v
"""

import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from benchwrap import gitundo  # noqa: E402
from benchwrap.historian import Historian  # noqa: E402

SEM = "M.capella"


def entry(seq, user, objects=()):
    return {"seq": seq, "time": 1_700_000_000_000 + seq, "user": user, "route": "/set",
            "objects": {o: ["name"] for o in objects}, "diagrams": []}


class Versions(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="versions-test-"))
        self.addCleanup(shutil.rmtree, self.dir, True)
        g = ["git", "-C", str(self.dir), "-c", "user.name=Import", "-c", "user.email=i@x"]
        (self.dir / SEM).write_text("v0\n")
        subprocess.run(g + ["init", "-q", "-b", "main"], check=True)
        subprocess.run(g + ["add", "-A"], check=True)
        subprocess.run(g + ["commit", "-qm", "Import"], check=True)

        class Vocab:
            route_fact = staticmethod(lambda r: None)
            is_undo = staticmethod(lambda r: False)
            is_import = staticmethod(lambda r: False)
            is_auxiliary = staticmethod(lambda r: False)

        self.h = Historian(str(self.dir), lambda: {"seq": 0}, lambda uid: None, lambda e: None, lambda: Vocab)
        self.root = self.git("rev-parse", "HEAD").strip()

    def git(self, *a):
        return subprocess.run(["git", "-C", str(self.dir), *a], capture_output=True, text=True, check=True).stdout

    def commit(self, author, seq, text, extra=None):
        (self.dir / SEM).write_text(text)
        if extra:
            (self.dir / extra).write_text("new\n")
        self.h._git_commit(author, [entry(seq, author, ["x"])])
        return self.git("rev-parse", "HEAD").strip()

    def test_name_a_version_and_resolve_it(self):
        c1 = self.commit("Ann", 1, "v1\n")
        t = self.h.tag("before-review", c1[:7], "Bob")
        self.assertEqual(t["hash"], c1)
        self.assertEqual(self.h.resolve("before-review"), c1)
        tags = self.h.tags()[c1]
        self.assertEqual(tags[0]["name"], "before-review")
        self.assertEqual(tags[0]["by"], "Bob")  # the tagger is who named it
        self.assertEqual(self.h.log()[0]["tags"][0]["name"], "before-review")
        with self.assertRaises(ValueError):
            self.h.tag("before-review", self.root, "Bob")  # names are unique

    def test_resolve_refuses_what_is_not_this_history(self):
        self.assertIsNone(self.h.resolve(""))
        self.assertIsNone(self.h.resolve("--all"))
        self.assertIsNone(self.h.resolve("HEAD; rm -rf /"))
        self.assertIsNone(self.h.resolve("0" * 40))
        # a commit on another line of history (a branch) is not a version of this one
        self.git("checkout", "-q", "-b", "side")
        side = self.commit("Ann", 1, "side\n")
        self.git("checkout", "-q", "main")
        self.assertIsNone(self.h.resolve(side))

    def test_restore_is_a_new_commit_with_that_versions_files(self):
        self.commit("Ann", 1, "v1\n", extra="added-later.txt")
        self.commit("Ann", 2, "v2\n")
        self.git("tag", "-a", "original", self.root, "-m", "o")
        journal_before = (self.dir / ".puppet" / "journal.jsonl").read_text()
        r = self.h.restore_files(self.root, "Bob")
        self.assertEqual((self.dir / SEM).read_text(), "v0\n")
        self.assertFalse((self.dir / "added-later.txt").exists())  # files of later versions are gone
        self.assertEqual((self.dir / ".puppet" / "journal.jsonl").read_text(), journal_before)  # the record stays
        self.assertEqual(r["label"], "original")
        self.assertEqual(r["subject"], "Restore the version original (Import)")
        self.assertEqual(self.git("log", "-1", "--format=%an").strip(), "Bob")
        self.assertIn(f"Restores: {self.root}", self.git("log", "-1", "--format=%b"))
        self.assertEqual(len(self.git("log", "--format=%H").split()), 4)  # nothing of the history is lost
        self.assertIsNone(self.h.restore_files(self.root, "Bob"))  # already that version: no commit
        self.assertEqual([(v["name"], v["current"]) for v in self.h.versions()], [("original", True)])

    def test_undo_from_the_history_stops_at_a_restore(self):
        self.commit("Ann", 1, "v1\n")
        self.h.restore_files(self.root, "Bob")
        hist = gitundo.read_history(lambda *a: self.git(*a))
        self.assertEqual(hist, [])  # Ann's rename is not the model any more: nothing to undo
        self.assertIsNone(gitundo.plan("Ann", hist, [], SEM))
        c3 = self.commit("Ann", 3, "v3\n")
        hist = gitundo.read_history(lambda *a: self.git(*a))
        self.assertEqual([c.hash for c, _ in hist], [c3])  # what came after the restore can be undone


if __name__ == "__main__":
    unittest.main()
