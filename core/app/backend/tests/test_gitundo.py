# SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
#
# SPDX-License-Identifier: Apache-2.0

"""Undo from the history (gitundo.py): which commit is taken back for whom, and every refusal; the historian's group
tags and Reverts trailers; reading the history from a real git repository the historian committed to.

    cd core/app/backend && python3 -m unittest discover -s tests -v
"""

import json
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
T0 = 1_700_000_000_000


def entry(seq, user, objects=(), diagrams=(), route="/set", t=None, **extra):
    return {"seq": seq, "time": t if t is not None else T0 + seq, "user": user, "route": route,
            "objects": {o: ["name"] for o in objects}, "diagrams": list(diagrams), **extra}


def commit(h, author, entries, files=(SEM, gitundo.JOURNAL), subject=None):
    return (gitundo.Commit(h, author, 0, subject or f"change {h}", list(files)), entries)


class Plan(unittest.TestCase):
    def plan(self, me, history, live=()):
        # build_ops mutates the commits' op lists: hand each call fresh ones
        fresh = [(gitundo.Commit(c.hash, c.author, c.time, c.subject, list(c.files)), es) for c, es in history]
        return gitundo.plan(me, fresh, list(live), SEM)

    def test_latest_own_commit(self):
        h = [commit("a1", "Ann", [entry(1, "Ann", ["x"])]), commit("b1", "Bob", [entry(2, "Bob", ["y"])]),
             commit("a2", "Ann", [entry(3, "Ann", ["z"])])]
        p = self.plan("Ann", h)
        self.assertIsInstance(p, gitundo.Plan)
        self.assertEqual([c.hash for c in p.commits], ["a2"])
        self.assertEqual((p.before, p.after), ("a2^", "a2"))
        self.assertEqual([c.hash for c in self.plan("Bob", h).commits], ["b1"])
        self.assertIsNone(self.plan("Cleo", h))

    def test_assistant_changes_are_the_users(self):
        h = [commit("a1", "Ann (assistant)", [entry(1, "Ann (assistant)", ["x"])])]
        self.assertEqual([c.hash for c in self.plan("Ann", h).commits], ["a1"])

    def test_changed_since_by_someone_else(self):
        h = [commit("a1", "Ann", [entry(1, "Ann", ["x"])]), commit("b1", "Bob", [entry(2, "Bob", ["x"])])]
        r = self.plan("Ann", h)
        self.assertIsInstance(r, gitundo.Refusal)
        self.assertIn("changed since by Bob", r.reason)
        self.assertEqual(r.commit.hash, "a1")

    def test_live_unsaved_change_blocks(self):
        h = [commit("a1", "Ann", [entry(1, "Ann", ["x"])])]
        r = self.plan("Ann", h, live=[entry(1, "Bob", ["x"], t=T0 + 999)])  # a new process: seq 1 again
        self.assertIsInstance(r, gitundo.Refusal)
        self.assertIn("Bob (not saved yet)", r.reason)
        # the live feed repeats what is saved already (same seq and time): no double counting
        self.assertIsInstance(self.plan("Ann", h, live=[entry(1, "Ann", ["x"])]), gitundo.Plan)

    def test_change_undone_again_does_not_block(self):
        h = [commit("a1", "Ann", [entry(1, "Ann", ["x"])]), commit("b1", "Bob", [entry(2, "Bob", ["x"])]),
             commit("b2", "Bob", [entry(3, "Bob", ["x"], route="/undoMine", undoes=2)])]
        self.assertEqual([c.hash for c in self.plan("Ann", h).commits], ["a1"])

    def test_undone_and_undo_commits_are_skipped(self):
        # before the stop Ann undid her latest change through the feed: the next undo is the one before it
        h = [commit("a1", "Ann", [entry(1, "Ann", ["x"])]), commit("a2", "Ann", [entry(2, "Ann", ["y"])]),
             commit("a3", "Ann", [entry(3, "Ann", ["y"], route="/undoMine", undoes=2)])]
        self.assertEqual([c.hash for c in self.plan("Ann", h).commits], ["a1"])

    def test_reverted_commit_is_skipped(self):
        h = [commit("a1", "Ann", [entry(1, "Ann", ["x"])]), commit("a2", "Ann", [entry(2, "Ann", ["y"])])]
        live = [entry(1, "Ann", ["y"], route="/undoCommit", t=T0 + 500, reverts=["a2"])]
        self.assertEqual([c.hash for c in self.plan("Ann", h, live).commits], ["a1"])
        h.append(commit("a3", "Ann", [entry(1, "Ann", ["y"], route="/undoCommit", t=T0 + 500, reverts=["a2"])]))
        self.assertEqual([c.hash for c in self.plan("Ann", h).commits], ["a1"])
        h.append(commit("a4", "Ann", [entry(2, "Ann", ["x"], route="/undoCommit", t=T0 + 600, reverts=["a1"])]))
        self.assertIsNone(self.plan("Ann", h))

    def test_seq_reuse_across_sessions(self):
        # session 1: seq 1 by Ann; session 2: seq 1 by Ann again, then its feed undo -> the second one is undone
        h = [commit("a1", "Ann", [entry(1, "Ann", ["x"])]),
             commit("a2", "Ann", [entry(1, "Ann", ["y"], t=T0 + 100)]),
             commit("a3", "Ann", [entry(2, "Ann", ["y"], route="/undoMine", undoes=1, t=T0 + 101)])]
        self.assertEqual([c.hash for c in self.plan("Ann", h).commits], ["a1"])

    def test_layout_only_is_skipped_and_reported(self):
        h = [commit("a1", "Ann", [entry(1, "Ann", ["x"])]),
             commit("a2", "Ann", [entry(2, "Ann", diagrams=["d1"], route="/layout")],
                    files=("M.aird", gitundo.JOURNAL), subject="Lay out diagram “D”")]
        p = self.plan("Ann", h)
        self.assertEqual([c.hash for c in p.commits], ["a1"])
        self.assertEqual(p.skipped[0]["subject"], "Lay out diagram “D”")
        self.assertIn("layout", p.skipped[0]["reason"])
        r = self.plan("Ann", h[1:])
        self.assertIsInstance(r, gitundo.Refusal)
        self.assertIsNone(r.commit)
        self.assertEqual(len(r.skipped), 1)

    def test_model_and_diagram_change_refused(self):
        h = [commit("a1", "Ann", [entry(1, "Ann", ["x"])]),
             commit("a2", "Ann", [entry(2, "Ann", ["n"], diagrams=["d1"], route="/tool")],
                    files=(SEM, "M.aird", gitundo.JOURNAL))]
        r = self.plan("Ann", h)
        self.assertIsInstance(r, gitundo.Refusal)
        self.assertIn("diagram", r.reason)
        self.assertEqual(r.commit.hash, "a2")  # latest first: never jumps over a model change

    def test_aird_rewritten_with_a_model_change_is_fine(self):
        # a label refreshed in the .aird along with a rename (no diagram in the operation): the model change counts
        h = [commit("a1", "Ann", [entry(1, "Ann", ["x"])], files=(SEM, "M.aird", gitundo.JOURNAL))]
        self.assertIsInstance(self.plan("Ann", h), gitundo.Plan)

    def test_co_authored_and_other_files_refused(self):
        h = [commit("a1", "Ann", [entry(1, "Ann", ["x"]), entry(2, "Bob", ["y"])])]
        self.assertIn("by Bob", self.plan("Ann", h).reason)
        h = [commit("a1", "Ann", [entry(1, "Ann", ["x"])], files=(SEM, "frag.capellafragment", gitundo.JOURNAL))]
        self.assertIn("frag.capellafragment", self.plan("Ann", h).reason)

    def test_journal_only_commit_skipped(self):
        h = [commit("a1", "Ann", [entry(1, "Ann", ["x"])]),
             commit("a2", "Ann", [entry(2, "Ann", ["y"])], files=(gitundo.JOURNAL,))]
        p = self.plan("Ann", h)
        self.assertEqual([c.hash for c in p.commits], ["a1"])
        self.assertIn("nothing in the model file", p.skipped[0]["reason"])

    def test_undo_within_the_same_save(self):
        # a change and its undo in one save (within the quiet period) cancel out: nothing left of that save
        h = [commit("a1", "Ann", [entry(1, "Ann", ["x"])]),
             commit("a2", "Ann", [entry(2, "Ann", ["y"]), entry(3, "Ann", ["y"], route="/undoMine", undoes=2)])]
        self.assertEqual([c.hash for c in self.plan("Ann", h).commits], ["a1"])

    def test_partly_undone_save(self):
        # two changes in one save, the second undone later: the rest of the save is still undoable
        h = [commit("a1", "Ann", [entry(1, "Ann", ["x"]), entry(2, "Ann", ["y"])]),
             commit("a2", "Ann", [entry(3, "Ann", ["y"], route="/undoMine", undoes=2)])]
        self.assertEqual([c.hash for c in self.plan("Ann", h).commits], ["a1"])

    def test_undo_mixed_with_new_change_refused(self):
        h = [commit("a1", "Ann", [entry(1, "Ann", ["x"])]),
             commit("a2", "Ann", [entry(2, "Ann", ["x"], route="/undoMine", undoes=1), entry(3, "Ann", ["z"])])]
        self.assertIn("also undid", self.plan("Ann", h).reason)

    def test_group_taken_back_as_one(self):
        h = [commit("a0", "Ann", [entry(1, "Ann", ["w"])]),
             commit("a1", "Ann", [entry(2, "Ann", ["x"], group="g1")]),
             commit("a2", "Ann", [entry(3, "Ann", ["y"], group="g1")], subject="last")]
        p = self.plan("Ann", h)
        self.assertEqual([c.hash for c in p.commits], ["a1", "a2"])
        self.assertEqual((p.before, p.after), ("a1^", "a2"))
        self.assertIn("+1 more", p.subject)

    def test_group_with_others_in_between_refused(self):
        h = [commit("a1", "Ann", [entry(1, "Ann", ["x"], group="g1")]), commit("b1", "Bob", [entry(2, "Bob", ["q"])]),
             commit("a2", "Ann", [entry(3, "Ann", ["y"], group="g1")])]
        self.assertIn("in the middle", self.plan("Ann", h).reason)


class HistorianMarkers(unittest.TestCase):
    """A real repository: the historian's commits read back by read_history, groups and reverts as trailers."""

    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="gitundo-test-"))
        self.addCleanup(shutil.rmtree, self.dir, True)
        g = ["git", "-C", str(self.dir), "-c", "user.name=Import", "-c", "user.email=i@x"]
        (self.dir / SEM).write_text("v0\n")
        subprocess.run(g + ["init", "-q", "-b", "main"], check=True)
        subprocess.run(g + ["add", "-A"], check=True)
        subprocess.run(g + ["commit", "-qm", "Import"], check=True)

        class Vocab:
            route_fact = staticmethod(lambda r: None)
            is_undo = staticmethod(lambda r: (r or "").startswith("/undo"))
            is_import = staticmethod(lambda r: False)
            is_auxiliary = staticmethod(lambda r: r == "/autoRoute")

        self.h = Historian(str(self.dir), lambda: {"seq": 0}, lambda uid: None, lambda e: None, lambda: Vocab)

    def git(self, *a):
        return subprocess.run(["git", "-C", str(self.dir), *a], capture_output=True, text=True, check=True).stdout

    def commit(self, author, entries, text):
        (self.dir / SEM).write_text(text)
        self.h._git_commit(author, entries)

    def test_groups_reverts_and_read_back(self):
        gid = self.h.open_group("Ann", 2)
        self.h.close_group(gid, 3)
        self.commit("Ann", [entry(1, "Ann", ["x"])], "v1\n")
        tagged = []
        for e in (entry(2, "Ann (assistant)", ["y"]), entry(3, "Ann", ["z"]), entry(4, "Ann", ["w"])):
            self.h.offer({"type": "change", **e})
            tagged.append(self.h.seen[e["seq"]].get("group"))
        self.assertEqual(tagged, [gid, gid, None])
        self.commit("Ann", [self.h.seen[2], self.h.seen[3]], "v2\n")
        self.assertIn(f"Undo-Group: {gid}", self.git("log", "-1", "--format=%b"))
        self.commit("Ann", [entry(5, "Ann", ["y", "z"], route="/undoCommit", reverts=["abc"])], "v1\n")
        self.assertIn("Reverts: abc", self.git("log", "-1", "--format=%b"))
        hist = gitundo.read_history(lambda *a: self.git(*a))
        self.assertEqual([c.subject.split()[0] for c, _ in hist][0], "Import")
        self.assertEqual([len(es) for _, es in hist], [0, 1, 2, 1])
        self.assertEqual(hist[1][0].files, [gitundo.JOURNAL, SEM])
        self.assertEqual(hist[2][1][0]["group"], gid)
        self.assertEqual(hist[3][1][0]["reverts"], ["abc"])
        self.h.reset()
        self.assertEqual(self.h.groups, [])


class Route(unittest.TestCase):
    """/api/undo: the feed first; the history only when the feed has nothing of the user's, through /undoCommit."""

    def setUp(self):
        import os
        os.environ.setdefault("BENCHWRAP_STATE_DIR", tempfile.mkdtemp(prefix="benchwrap-test-state-"))
        from benchwrap import main
        self.main = main
        self.tmp = Path(tempfile.mkdtemp(prefix="gitundo-route-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.calls = []
        self.feed_has = False
        self.history = [commit("a1", "Ann", [entry(1, "Ann", ["x"])], files=("M.capella", gitundo.JOURNAL))]

        test = self

        class Ad:
            caps = {"features": ["undoCommit"]}
            default_model = "/M/M.aird"
            semantic_ext = ".capella"
            is_auxiliary = staticmethod(lambda r: False)

            def semantic_file(self, model):
                return "M.capella"

        class Hist:
            enabled = True
            written_seq = 99

        def puppet(method, route, content=None, **p):
            test.calls.append((route, json.loads(content) if content else p))
            if route == "/undoMine":
                return {"undone": True, "seq": 3, "how": "stack"} if test.feed_has else \
                    {"undone": False, "reason": "nothing of yours to undo"}
            if route == "/changes":
                return {"seq": 7, "entries": []}
            if route == "/undoCommit":
                return {"undone": True, "how": "history", "seq": 8}
            raise AssertionError(route)

        saved = (main.puppet, main.tool, main.historian, main.git, main.IMPORT_HOST, main.gitundo.read_history,
                 main.undo_groups.copy())
        main.puppet, main.tool, main.historian = puppet, lambda: Ad(), Hist()
        main.git = lambda *a, check=True: f"content of {a[-1]}"
        main.IMPORT_HOST = self.tmp
        main.gitundo.read_history = lambda git, limit=gitundo.LIMIT: [
            (gitundo.Commit(c.hash, c.author, c.time, c.subject, list(c.files)), es) for c, es in self.history]
        main.undo_groups.clear()

        def restore():
            (main.puppet, main.tool, main.historian, main.git, main.IMPORT_HOST, main.gitundo.read_history, g) = saved
            main.undo_groups.clear()
            main.undo_groups.update(g)

        self.addCleanup(restore)

    def test_feed_first(self):
        self.feed_has = True
        r = self.main.undo(x_client_id="c1", x_user="Ann")
        self.assertEqual(r["how"], "stack")
        self.assertEqual([c[0] for c in self.calls], ["/undoMine"])

    def test_history_when_feed_has_nothing(self):
        r = self.main.undo(x_client_id="c1", x_user="Ann")
        self.assertTrue(r["undone"])
        self.assertEqual(r["subject"], "change a1")
        route, body = self.calls[-1]
        self.assertEqual(route, "/undoCommit")
        self.assertEqual(body["commits"], ["a1"])
        self.assertEqual(body["expectSeq"], 7)  # the feed seq the checks saw
        self.assertTrue(body["before"].endswith("/undo-before.capella"))
        self.assertEqual((self.tmp / "undo-before.capella").read_text(), "content of a1^:M.capella")
        self.assertEqual((self.tmp / "undo-after.capella").read_text(), "content of a1:M.capella")

    def test_refusal_names_the_change(self):
        self.history.append(commit("b1", "Bob", [entry(2, "Bob", ["x"])]))
        r = self.main.undo(x_client_id="c1", x_user="Ann")
        self.assertFalse(r["undone"])
        self.assertEqual(r["reason"], "change a1: changed since by Bob (at %s)" % gitundo._when(T0 + 2))
        self.assertNotIn("/undoCommit", [c[0] for c in self.calls])

    def test_nobody_in_history(self):
        r = self.main.undo(x_client_id="c1", x_user="Cleo")
        self.assertEqual(r, {"undone": False, "reason": "nothing of yours to undo"})


if __name__ == "__main__":
    unittest.main()
