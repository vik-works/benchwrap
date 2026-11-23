# SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
#
# SPDX-License-Identifier: Apache-2.0

"""The staged workflow (workflow.py): stage requests with the dossier, the dossier built from applied steps (through
the assistant's own apply on a fake puppet), questions and answers as decisions, the checkpoints, and the routes.

    cd core/app/backend && python3 -m unittest discover -s tests -v
"""

import atexit
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

# the backend's state file (persist.py) goes to a directory of the tests' own, never next to a live model
os.environ["BENCHWRAP_STATE_DIR"] = tempfile.mkdtemp(prefix="benchwrap-test-state-")
atexit.register(shutil.rmtree, os.environ["BENCHWRAP_STATE_DIR"], True)

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from fastapi import HTTPException  # noqa: E402
from test_agent_relations import Ad, Model  # noqa: E402

from benchwrap import agent, workflow  # noqa: E402

TYPES = {"Capability": "Capability", "System Actor": "SystemComponent", "System Function": "SystemFunction",
         "State Machine": "StateMachine", "Mode": "Mode"}


class Flow(Model):
    """The relations fake, with typed creates and the actor flag on /object."""

    def __init__(self):
        super().__init__()
        self.objs["act"]["actor"] = True
        self.objs["pkg"] = {"type": "CapabilityPkg", "name": "Capabilities"}
        self.epoch = 1_700_000_000_000  # the puppet's clock: another one after a restart

    def __call__(self, method, route, content=None, **p):
        if route == "/changes":  # the change feed's seq: one per change made so far, each with its time
            seq = sum(1 for c in self.calls if c[1] in ("/create", "/link", "/connect") and not c[2].get("dryRun"))
            since = int(p.get("since") or 0)
            return {"seq": seq, "entries": [{"seq": n, "time": self.epoch + n} for n in range(since + 1, seq + 1)]}
        if route == "/search":
            q = str(p.get("q") or "").lower()
            return {"results": [{"id": k, "name": o["name"], "type": o["type"], "layer": "SystemAnalysis"}
                                for k, o in self.objs.items() if q in str(o.get("name") or "").lower()
                                and (not p.get("type") or o["type"] == p["type"])]}
        if route == "/undoMine":
            self.calls.append((method, route, p))
            return {"how": "group", "complete": True}
        if route == "/create":
            self.calls.append((method, route, p))
            self.n += 1
            id = f"new{self.n}"
            self.objs[id] = {"type": TYPES.get(p.get("type"), "SystemFunction"), "name": p.get("name"),
                             "parent": p["parent"], **({"actor": True} if p.get("type") == "System Actor" else {})}
            return {"created": [id]}
        r = super().__call__(method, route, content, **p)
        if route == "/object":
            r["attributes"] = [{"name": "actor", "value": "true"}] if self.objs[p["id"]].get("actor") else []
        return r


class TypedAd(Ad):
    def create(self, puppet, parent, type, name, client, user):
        return puppet("POST", "/create", parent=parent, name=name, type=type)["created"][0], True


class Workflow(unittest.TestCase):
    def setUp(self):
        workflow._flows.clear()
        self.m, self.ad = Flow(), TypedAd()
        self.wf = workflow.start("ann", "stream-cloud-video")

    def run_stage(self, steps):
        applied = agent.apply(self.m, self.ad, steps, "c", "ann", compose=self.m.compose)
        self.assertTrue(applied["done"], applied)
        workflow.record(self.m, self.wf, steps, applied)
        return applied

    def test_start_and_request(self):
        v = workflow.view(self.wf)
        self.assertEqual([s["id"] for s in v["stages"]], workflow.STAGE_IDS)
        self.assertEqual(v["stages"][0]["state"], "current")
        r = workflow.request(self.wf, "")
        self.assertIn("Step 1 of 8", r)
        self.assertIn("Stream Video from a Cloud Provider", r)
        self.assertIn("Capability: none yet", r)
        r2 = workflow.request(self.wf, "call it Stream Cloud Video")
        self.assertIn("The user adds: call it Stream Cloud Video", r2)
        with self.assertRaises(ValueError):
            workflow.start("ann", "nope")
        with self.assertRaises(ValueError):
            workflow.start("ann")
        self.assertIn("is applied already, see below. Now the user wants this changed in it, and only this: add a "
                      "description", workflow.request(self.wf, "add a description", revising=True))
        self.assertIn("Prime", workflow.request(workflow.start("bob", goal="Prime video over Starlink"), ""))

    def test_dossier_from_applied_steps(self):
        self.run_stage([{"op": "create", "ref": "cap", "parent": "pkg", "type": "Capability",
                         "name": "Stream Video from a Cloud Provider"}])
        cap = self.wf["dossier"]["capability"]
        self.assertEqual(cap["name"], "Stream Video from a Cloud Provider")
        self.assertEqual(self.wf["status"], "applied")
        workflow.advance(self.wf, "next")
        self.assertEqual((self.wf["stage"], self.wf["status"]), (1, "open"))
        # actors: an existing one involved, a new one created and involved
        self.run_stage([{"op": "link", "relation": "involves", "source": cap["id"], "target": "act"},
                        {"op": "create", "ref": "cl", "parent": "sys", "type": "System Actor",
                         "name": "Cloud Streaming Provider"},
                        {"op": "link", "relation": "involves", "source": cap["id"], "target": "$cl"}])
        self.assertEqual(sorted(a["name"] for a in self.wf["dossier"]["actors"]),
                         ["Cloud Streaming Provider", "Passenger"])
        workflow.advance(self.wf, "next")
        # functions: created, allocated (to an actor and to the system), involved; then an exchange
        self.run_stage([{"op": "create", "ref": "w", "parent": "root", "type": "System Function",
                         "name": "Watch Streamed Video"},
                        {"op": "link", "relation": "allocates", "source": "act", "target": "$w"},
                        {"op": "link", "relation": "allocates", "source": "sys", "target": "f2"},
                        {"op": "link", "relation": "involves", "source": cap["id"], "target": "$w"},
                        {"op": "connect", "kind": "functional_exchange", "source": "$w", "target": "f2",
                         "name": "Title Selection"},
                        {"op": "diagram", "kind": "System Architecture Blank", "target": "sys", "name": "[SAB] X",
                         "elements": ["act", "$w"]}])
        d = self.wf["dossier"]
        fns = {f["name"]: f for f in d["functions"]}
        self.assertEqual(fns["Watch Streamed Video"]["allocated_to"], "Passenger")
        self.assertTrue(fns["Watch Streamed Video"]["involved"])
        self.assertEqual(fns["Stream Content"]["allocated_to"], "IFE System")
        self.assertEqual(d["system"]["name"], "IFE System")
        self.assertEqual(d["exchanges"][0]["source"], "Watch Streamed Video")
        self.assertEqual(d["exchanges"][0]["target"], "Stream Content")
        self.assertEqual(d["diagrams"][0]["uid"], "d1")
        text = workflow.dossier_text(d)
        self.assertIn("(allocated to “Passenger”) (involved)", text)
        self.assertIn("“Title Selection” id fe", text)
        self.assertIn("Step 3 of 8", workflow.request(self.wf, ""))
        self.assertIn(fns["Watch Streamed Video"]["id"], workflow.request(self.wf, ""))
        # undone elsewhere: gone from the dossier with the next request
        del self.m.objs[fns["Watch Streamed Video"]["id"]]
        workflow.refresh(self.m, self.wf)
        self.assertNotIn("Watch Streamed Video", [f["name"] for f in self.wf["dossier"]["functions"]])

    def test_failed_apply_keeps_stage_open(self):
        steps = [{"op": "link", "relation": "involves", "source": "cap", "target": "lf"}]
        applied = agent.apply(self.m, self.ad, steps, "c", "ann")
        self.assertFalse(applied["done"])
        workflow.record(self.m, self.wf, steps, applied)
        self.assertEqual(self.wf["status"], "open")

    def test_questions_become_decisions_and_checkpoints(self):
        workflow.asked(self.wf, {"kind": "confirm", "needs": {"questions": ["Which package?"]}})
        workflow.answered(self.wf, "The System Analysis capabilities package.")
        self.assertEqual(self.wf["dossier"]["decisions"][0]["answer"], "The System Analysis capabilities package.")
        self.assertIn("Decided (capability): asked “Which package?”", workflow.dossier_text(self.wf["dossier"]))
        workflow.advance(self.wf, "skip")
        self.assertEqual(workflow.view(self.wf)["stages"][0]["state"], "skipped")
        workflow.advance(self.wf, "stop")
        self.assertEqual(workflow.view(self.wf)["stages"][1]["state"], "stopped")
        self.assertIsNone(workflow.view(self.wf)["brief"])
        with self.assertRaises(ValueError):
            workflow.advance(self.wf, "next")
        wf = workflow.start("ann", "stream-cloud-video")
        for _ in workflow.STAGES:
            workflow.advance(wf, "next")
        self.assertEqual(wf["status"], "done")
        self.assertTrue(all(s["state"] == "done" for s in workflow.view(wf)["stages"]))

    def test_per_owner_and_bounded(self):
        with self.assertRaises(KeyError):
            workflow.get(self.wf["id"], "bob")
        for _ in range(workflow.MAX_PER_OWNER + 2):
            workflow.start("ann", "stream-cloud-video")
        self.assertEqual(sum(1 for w in workflow._flows.values() if w["owner"] == "ann"), workflow.MAX_PER_OWNER)


class Routes(unittest.TestCase):
    """The workflow routes and the plan/apply hooks in main.py, with the language model and the puppet faked."""

    def setUp(self):
        from benchwrap import main
        self.main, self.m = main, Flow()
        workflow._flows.clear()
        main.undo_groups.clear()
        self.saved = (main.puppet, main.tool, agent.plan, main.agent.available, main.compose_diagram)
        main.puppet = self.m
        main.tool = lambda: TypedAd()
        main.compose_diagram = self.m.compose
        main.agent.available = lambda: True
        self.seen = []

        def fake_plan(puppet, ad, request, history, *a, **k):
            self.seen.append(request)
            return {"kind": "plan", "plan": {"summary": "s", "steps": [
                {"op": "create", "parent": "pkg", "type": "Capability", "name": "Stream Video from a Cloud Provider"}]}}
        agent.plan = fake_plan

    def tearDown(self):
        self.main.puppet, self.main.tool, agent.plan, self.main.agent.available, self.main.compose_diagram = self.saved

    def test_stage_round_trip(self):
        m = self.main
        v = m.workflow_start({"preset": "stream-cloud-video"}, x_user="ann")
        r = m.agent_plan({"message": "", "workflow": v["id"]}, x_user="ann")
        self.assertIn("Step 1 of 8", self.seen[-1])
        self.assertEqual(r["workflow"]["current"], "capability")
        a = m.agent_apply({"steps": r["plan"]["steps"], "workflow": v["id"]}, x_client_id="c", x_user="ann")
        self.assertTrue(a["done"])
        self.assertEqual(a["workflow"]["status"], "applied")
        self.assertEqual(a["workflow"]["dossier"]["capability"]["name"], "Stream Video from a Cloud Provider")
        v2 = m.workflow_advance(v["id"], {"action": "next"}, x_user="ann")
        self.assertEqual(v2["current"], "actors")
        m.agent_plan({"message": "", "workflow": v["id"]}, x_user="ann")
        self.assertIn("Capability: “Stream Video from a Cloud Provider” Capability id new", self.seen[-1])
        with self.assertRaises(HTTPException) as e:
            m.agent_plan({"message": "", "workflow": v["id"]}, x_user="bob")
        self.assertEqual(e.exception.status_code, 404)
        with self.assertRaises(HTTPException):
            m.workflow_advance(v["id"], {"action": "jump"}, x_user="ann")
        json.dumps(m.workflow_get(v["id"], x_user="ann"))  # serialisable

    def test_failed_stage_apply_is_rolled_back(self):
        m = self.main
        v = m.workflow_start({"preset": "stream-cloud-video"}, x_user="ann")
        steps = [{"op": "create", "ref": "a", "parent": "sys", "type": "System Actor", "name": "Cloud"},
                 {"op": "link", "relation": "involves", "source": "cap", "target": "lf"}]  # refused by the puppet
        a = m.agent_apply({"steps": steps, "workflow": v["id"]}, x_client_id="c", x_user="ann")
        self.assertFalse(a["done"])
        self.assertEqual(a["rolledBack"]["from"], 1)
        undo = [c[2] for c in self.m.calls if c[1] == "/undoMine"]
        self.assertEqual((len(undo), undo[0]["from"], undo[0]["user"]), (1, 1, "ann"))
        self.assertEqual(a["workflow"]["dossier"]["actors"], [])
        self.assertEqual(a["workflow"]["status"], "open")

    def test_adopts_an_existing_capability(self):
        m = self.main
        self.m.objs["cap"]["name"] = "Stream video from a cloud provider "  # case and spaces aside
        v = m.workflow_start({"preset": "stream-cloud-video"}, x_user="ann")
        self.assertEqual(v["status"], "applied")
        self.assertEqual(v["dossier"]["capability"]["id"], "cap")
        self.assertTrue(v["stages"][0].get("adopted"))
        self.assertEqual(v["log"][-1]["action"], "adopted")
        # "Change...": a request within the stage, with the adopted capability's id in the dossier
        m.agent_plan({"message": "give it a description", "workflow": v["id"]}, x_user="ann")
        self.assertIn("applied already", self.seen[-1])
        self.assertIn("Capability id cap", self.seen[-1])
        self.assertEqual(m.workflow_advance(v["id"], {"action": "next"}, x_user="ann")["current"], "actors")

    def test_adopts_when_the_plan_would_create_it_again(self):
        m = self.main
        v = m.workflow_start({"goal": "stream films over a satellite link"}, x_user="ann")  # no name known yet
        self.assertEqual(v["status"], "open")
        self.m.objs["cap"]["name"] = "Stream Video from a Cloud Provider"  # what fake_plan proposes to create
        r = m.agent_plan({"message": "", "workflow": v["id"]}, x_user="ann")
        self.assertEqual(r["kind"], "answer")
        self.assertIn("in the model already", r["text"])
        self.assertEqual(r["workflow"]["dossier"]["capability"]["id"], "cap")
        self.assertEqual(r["workflow"]["status"], "applied")
        self.assertFalse([c for c in self.m.calls if c[1] == "/create"])

    def test_new_capability_is_not_adopted(self):
        v = self.main.workflow_start({"preset": "stream-cloud-video"}, x_user="ann")
        self.assertEqual((v["status"], v["dossier"]["capability"]), ("open", None))
        self.assertNotIn("adopted", v["stages"][0])

    def test_state_survives_a_restart(self):
        m = self.main
        v = m.workflow_start({"preset": "stream-cloud-video"}, x_user="ann")
        r = m.agent_plan({"message": "", "workflow": v["id"]}, x_user="ann")
        m.agent_apply({"steps": r["plan"]["steps"], "workflow": v["id"]}, x_client_id="c", x_user="ann")
        m.undo_groups["ann"] = [[1, 1, self.m.epoch + 1]]
        m.save_state()
        state = Path(os.environ["BENCHWRAP_STATE_DIR"]) / "backend-state.json"
        self.assertTrue(state.is_file())
        self.assertFalse([p for p in state.parent.iterdir() if p.name.endswith(".tmp")])
        workflow._flows.clear()  # the backend restarts: memory is gone
        m.undo_groups.clear()
        m.load_state()
        got = m.workflow_get(v["id"], x_user="ann")
        self.assertEqual((got["status"], got["dossier"]["capability"]["name"]),
                         ("applied", "Stream Video from a Cloud Provider"))
        self.assertEqual(m.undo_groups["ann"], [[1, 1, self.m.epoch + 1]])
        with self.assertRaises(HTTPException):
            m.workflow_get(v["id"], x_user="bob")
        state.write_text("{not json")  # a broken file: start empty, do not fail
        m.load_state()
        self.assertEqual(workflow._flows, {})

    def test_undo_group_is_used_only_while_the_puppet_has_it(self):
        m = self.main
        for k in range(3):
            self.m("POST", "/create", parent="pkg", name=f"e{k}", type="System Function")
        m.undo_groups["ann"] = [[1, 3, self.m.epoch + 3]]
        self.assertTrue(m.group_valid(m.undo_groups["ann"][-1]))
        m.undo(x_client_id="c", x_user="ann")
        undo = [c[2] for c in self.m.calls if c[1] == "/undoMine"]
        self.assertEqual((undo[-1].get("from"), undo[-1].get("to")), (1, 3))
        self.assertEqual(m.undo_groups["ann"], [])
        # the puppet restarted: the same seqs are other changes now (another time), or not there at all
        m.undo_groups["ann"] = [[1, 3, self.m.epoch + 3]]
        self.m.epoch += 10_000
        self.assertFalse(m.group_valid(m.undo_groups["ann"][-1]))
        m.undo(x_client_id="c", x_user="ann")
        undo = [c[2] for c in self.m.calls if c[1] == "/undoMine"]
        self.assertNotIn("from", undo[-1])  # the plain per-user undo, not the stale range
        self.assertEqual(m.undo_groups["ann"], [])
        self.assertFalse(m.group_valid([5, 9, self.m.epoch + 9]))  # beyond the feed: restarted


if __name__ == "__main__":
    unittest.main()
