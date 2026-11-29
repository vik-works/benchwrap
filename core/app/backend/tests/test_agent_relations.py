# SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
#
# SPDX-License-Identifier: Apache-2.0

"""The assistant's link / unlink / connect / diagram steps: plan checks (with the puppet's dry run), labels, apply
with $refs, verify by re-reading. A fake puppet stands in for the model (no language model, no puppet).

    cd core/app/backend && python3 -m unittest discover -s tests -v
"""

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fastapi import HTTPException  # noqa: E402

from benchwrap import agent  # noqa: E402


class Ad:
    features = {"link", "connect", "createDiagram", "drop"}
    tool_name = "Fake"

    def creatable(self, puppet, parent):
        return ["System Function"] if parent == "root" else []

    def create(self, puppet, parent, type, name, client, user):
        return puppet("POST", "/create", parent=parent, name=name)["created"][0], True


class Model:
    """A few SA elements, their relations as /object references, and the puppet routes the steps use."""

    def __init__(self):
        self.objs = {
            "cap": {"type": "Capability", "name": "Stream"},
            "act": {"type": "SystemComponent", "name": "Passenger"},
            "sys": {"type": "SystemComponent", "name": "IFE System"},
            "f1": {"type": "SystemFunction", "name": "Watch"},
            "f2": {"type": "SystemFunction", "name": "Stream Content"},
            "root": {"type": "SystemFunction", "name": "Root"},
            "lf": {"type": "LogicalFunction", "name": "Decode"},
        }
        self.rel: set[tuple[str, str, str]] = set()  # (relation, source, target)
        self.calls: list[tuple[str, str, dict]] = []
        self.n = 0
        self.diagrams: dict[str, set[str]] = {}

    def refs(self, id):
        out = {"involvedSystemComponents": [], "involvedAbstractFunctions": [], "allocatedFunctions": [],
               "availableInStates": [], "outgoing": [], "incoming": [], "source": [], "target": []}
        for rel, s, t in self.rel:
            if rel == "involves" and s == id:
                out["involvedAbstractFunctions" if "f" in t else "involvedSystemComponents"].append(t)
            if rel == "allocates" and s == id:
                out["allocatedFunctions"].append(t)
            if rel == "exchange":
                if s == id:
                    out["outgoing"].append(t)
                if t == id:
                    out["incoming"].append(s)
        o = self.objs[id]
        if o.get("ends"):
            out["source"], out["target"] = [o["ends"][0]], [o["ends"][1]]
        return [{"name": k, "targets": [{"id": x} for x in v]} for k, v in out.items()]

    def __call__(self, method, route, content=None, **p):
        body = json.loads(content) if content else {}
        self.calls.append((method, route, {**p, **body}))
        if route == "/object":
            if p["id"] not in self.objs:
                raise HTTPException(404, "no object")
            o = self.objs[p["id"]]
            return {"id": p["id"], "name": o["name"], "type": o["type"], "references": self.refs(p["id"]),
                    "path": [{"id": x} for x in (o.get("parent"), p["id"]) if x], "attributes": []}
        if route in ("/link", "/unlink"):
            key = (body["relation"], body["source"], body["target"])
            if self.objs[body["target"]]["type"].startswith("Logical"):
                raise HTTPException(400, "both ends must be in the same layer")
            if route == "/link" and key in self.rel:
                raise HTTPException(409, "already")
            if body.get("dryRun"):
                return {"ok": True, "dryRun": True}
            (self.rel.add if route == "/link" else self.rel.discard)(key)
            return {"ok": True, "link": "L1"}
        if route == "/connect":
            if body.get("dryRun"):
                return {"ok": True, "dryRun": True}
            self.n += 1
            id = f"fe{self.n}"
            self.objs[id] = {"type": "FunctionalExchange", "name": body.get("name"),
                             "ends": (body["source"], body["target"])}
            self.rel.add(("exchange", body["source"], id))
            self.rel.add(("exchange", id, body["target"]))
            return {"ok": True, "id": id}
        if route == "/create":
            self.n += 1
            id = f"new{self.n}"
            self.objs[id] = {"type": "SystemFunction", "name": p.get("name"), "parent": p["parent"]}
            return {"created": [id]}
        if route == "/diagramKinds":
            return {"kinds": [{"name": "System Architecture Blank", "diagram": True}]}
        if route == "/diagrams":
            return [{"uid": u} for u in self.diagrams]
        if route == "/svgmap":
            return {"elements": [{"semanticId": x} for x in self.diagrams[p["uid"]]]}
        raise AssertionError(route)

    def compose(self, body, client, user):
        uid = f"d{len(self.diagrams) + 1}"
        self.diagrams[uid] = set(body["elements"])
        return {"uid": uid, "notShown": []}


class Relations(unittest.TestCase):
    def setUp(self):
        self.m, self.ad = Model(), Ad()

    def check(self, steps):
        return agent._check_plan(self.m, self.ad, {"steps": steps})

    def test_ops_offered_by_features(self):
        self.assertIn("connect", agent._ops(self.ad))

        class Bare(Ad):
            features = set()
        self.assertEqual(agent._ops(Bare()), ["create", "rename", "set", "delete"])
        self.assertIn("unknown op 'link'", agent._check_plan(self.m, Bare(), {"steps": [
            {"op": "link", "relation": "involves", "source": "cap", "target": "act"}]})[0])

    def test_check(self):
        self.assertEqual(self.check([{"op": "link", "relation": "involves", "source": "cap", "target": "act"}]), [])
        self.assertIn("relation", self.check([{"op": "link", "relation": "uses", "source": "cap", "target": "act"}])[0])
        self.assertIn("same layer", self.check([{"op": "link", "relation": "involves", "source": "cap",
                                                 "target": "lf"}])[0])
        self.assertIn("no element", self.check([{"op": "link", "relation": "involves", "source": "cap",
                                                 "target": "nope"}])[0])
        self.assertIn("needs a name", self.check([{"op": "connect", "kind": "functional_exchange", "source": "f1",
                                                    "target": "f2"}])[0])
        # a new element as one end: no dry run, but the $ref must be defined
        ok = [{"op": "create", "ref": "n", "parent": "root", "type": "System Function", "name": "New"},
              {"op": "link", "relation": "allocates", "source": "act", "target": "$n"},
              {"op": "connect", "ref": "x", "kind": "functional_exchange", "source": "$n", "target": "f2", "name": "X"},
              {"op": "diagram", "kind": "system architecture blank", "target": "sys", "elements": ["act", "$n"]}]
        self.assertEqual(self.check(ok), [])
        self.assertEqual(ok[3]["kind"], "System Architecture Blank")  # spelled as the tool spells it
        self.assertIn("no diagram kind", self.check([{"op": "diagram", "kind": "Bogus", "target": "sys"}])[0])
        dry = [c for c in self.m.calls if c[1] in ("/link", "/connect")]
        self.assertTrue(all(c[2].get("dryRun") for c in dry))

    def test_allocation_direction_with_new_ends(self):
        # a function the plan creates has no dry run: the direction is checked from the types the steps name
        new = {"op": "create", "ref": "n", "parent": "root", "type": "System Function", "name": "New"}
        p = self.check([new, {"op": "link", "relation": "allocates", "source": "$n", "target": "act"}])
        self.assertTrue(any("swap source and target" in x for x in p), p)
        self.assertEqual(self.check([new, {"op": "link", "relation": "allocates", "source": "act", "target": "$n"}]),
                         [])

    def test_duplicate_reported(self):
        self.m.rel.add(("involves", "cap", "act"))
        self.assertIn("already", self.check([{"op": "link", "relation": "involves", "source": "cap",
                                              "target": "act"}])[0])

    def test_apply_verify_labels(self):
        steps = [{"op": "create", "ref": "n", "parent": "root", "type": "System Function", "name": "New"},
                 {"op": "link", "relation": "involves", "source": "cap", "target": "act"},
                 {"op": "link", "relation": "allocates", "source": "act", "target": "$n"},
                 {"op": "connect", "ref": "x", "kind": "functional_exchange", "source": "$n", "target": "f2",
                  "name": "Video"},
                 {"op": "diagram", "kind": "System Architecture Blank", "target": "sys", "name": "[SAB] X",
                  "elements": ["act", "$n"]}]
        agent._label(self.m, {"steps": steps})
        self.assertEqual(steps[1]["label"], "Involve SystemComponent “Passenger” in Capability “Stream”")
        self.assertEqual(steps[2]["label"], "Allocate “New” (new) to SystemComponent “Passenger”")
        self.assertIn("with functional exchange “Video”", steps[3]["label"])
        self.assertIn("showing 2 elements", steps[4]["label"])
        applied = agent.apply(self.m, self.ad, steps, "c", "u", compose=self.m.compose)
        self.assertTrue(applied["done"], applied)
        self.assertEqual(applied["refs"]["x"], applied["results"][3]["id"])
        self.assertIn(("allocates", "act", applied["refs"]["n"]), self.m.rel)
        v = agent.verify(self.m, self.ad, "req", steps, applied)
        self.assertTrue(v["ok"], v)
        # unlink reads back as gone
        un = [{"op": "unlink", "relation": "involves", "source": "cap", "target": "act"}]
        a2 = agent.apply(self.m, self.ad, un, "c", "u")
        self.assertTrue(agent.verify(self.m, self.ad, "req", un, a2)["ok"])

    def test_verify_notices_missing_relation(self):
        steps = [{"op": "link", "relation": "involves", "source": "cap", "target": "act"}]
        applied = agent.apply(self.m, self.ad, steps, "c", "u")
        self.m.rel.clear()  # someone took it away again
        v = agent._verify_relation(self.m, steps[0], applied["results"][0], {})
        self.assertFalse(v["ok"])


class ScenarioStep(unittest.TestCase):
    """A scenario plan is one step: apply hands its text to the backend's build, verify does the round trip."""

    def test_apply_and_verify(self):
        built = []

        def build(text, client, user):
            built.append((text, user))
            return {"ok": True, "scenario": "sc1", "uid": "d1", "group": {"changes": 24}, "verified": {"ok": True}}

        steps = [{"op": "scenario", "dsl": 'scenario "x" ES\n', "label": "Build"}]
        m = Model()
        r = agent.apply(m, Ad(), steps, "c", "Ada", scenario=build)
        self.assertTrue(r["done"], r)
        self.assertEqual(r["results"][0]["diagram"], "d1")
        self.assertEqual(built[0][1], "Ada%20%28assistant%29")  # in the user's name, marked as the assistant's

        def failing(text, client, user):
            return {"ok": False, "error": "step 9 (message, line 12): no", "uid": "d2", "scenario": "sc2"}

        r = agent.apply(m, Ad(), steps, "c", "Ada", scenario=failing)
        self.assertFalse(r["done"])
        self.assertIn("line 12", r["results"][0]["error"])
        self.assertEqual(r["results"][0]["diagram"], "d2")

    def test_role_slip_repaired(self):
        from types import SimpleNamespace
        from benchwrap import scenario_dsl as d
        text = 'scenario "s" ES\nlifeline Sat : system "Satellite"\nlifeline IFE : actor "IFE"\n'
        rep = SimpleNamespace(errors=[
            d.Item(2, "lifeline", "Satellite", "error", detail="“Satellite” is an actor: write ': actor'"),
            d.Item(3, "lifeline", "IFE", "error", detail="“IFE” is not an actor: write ': system'")])
        self.assertEqual(agent._repair_scenario(text, rep),
                         'scenario "s" ES\nlifeline Sat : actor "Satellite"\nlifeline IFE : system "IFE"\n')
        self.assertIsNone(agent._repair_scenario(text, SimpleNamespace(errors=[
            d.Item(5, "exchange", "x", "error", detail="no exchange")])))

    def test_unknown_without_hook(self):
        r = agent.apply(Model(), Ad(), [{"op": "scenario", "dsl": ""}], "c", "Ada")
        self.assertFalse(r["done"])
        self.assertIn("scenario build", r["results"][0]["error"])


if __name__ == "__main__":
    unittest.main()
