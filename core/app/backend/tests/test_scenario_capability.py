# SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
#
# SPDX-License-Identifier: Apache-2.0

"""A scenario put into a capability nobody named (agent._capability_advice and the propose_scenario turn): the model
is told which capabilities involve the scenario's functions, once, and asks or picks; the same text again is taken.
A fake puppet and a fake language model.

    cd core/app/backend && python3 -m unittest discover -s tests -v
"""

import json
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from benchwrap import adapters, agent  # noqa: E402


def Ad():  # noqa: N802 - the Capella adapter (tool definitions only: the fake language model calls no read tool)
    return adapters.adapters()["capella"]({"tool": "capella", "features": ["link", "connect"]})

CAPS = {"ent": ("Provide Video Entertainment Services", ["watch", "interrupt"]),
        "cloud": ("Stream Video from a Cloud Provider", ["monitor", "onboard", "watch"]),
        "games": ("Provide Video Gaming Services", ["play"])}


def puppet(method, route, content=None, **p):
    if route == "/search":
        return {"results": [{"id": k, "name": n, "type": "Capability", "layer": "SystemAnalysis"}
                            for k, (n, _) in CAPS.items()]}
    if route == "/object":
        n, fns = CAPS[p["id"]]
        return {"id": p["id"], "name": n, "type": "Capability",
                "references": [{"name": "involvedAbstractFunctions", "targets": [{"id": f} for f in fns]}]}
    raise AssertionError(route)


def item(what, id, text, status="resolved"):
    return SimpleNamespace(what=what, id=id, text=text, status=status)


def scenario(cap_id, cap_name, fns):
    sc = SimpleNamespace(capability=cap_name)
    rep = SimpleNamespace(capability=cap_id, layer="SA", items=[item("capability", cap_id, cap_name)] + [
        item("function", f, f.title()) for f in fns])
    return sc, rep


class Advice(unittest.TestCase):
    def test_unnamed_capability_with_rivals(self):
        sc, rep = scenario("ent", "Provide Video Entertainment Services", ["monitor", "interrupt", "onboard"])
        a = agent._capability_advice(puppet, sc, rep, "Write the rainy-day scenario where the link is lost")
        self.assertIsNotNone(a)
        names = [c["capability"] for c in a["capabilities"]]
        self.assertEqual(names[0], "Stream Video from a Cloud Provider")  # involves the most of them
        self.assertIn("Provide Video Entertainment Services", names)
        self.assertNotIn("Provide Video Gaming Services", names)  # involves none of them
        self.assertEqual(a["capabilities"][0]["does_not_involve"], ["Interrupt"])
        self.assertIn("ask the user", a["hint"])
        self.assertIn("“Stream Video from a Cloud Provider” (it involves Monitor, Onboard)", a["question"])
        self.assertIn("I drafted it in “Provide Video Entertainment Services”", a["question"])

    def test_no_advice_when_clear(self):
        sc, rep = scenario("ent", "Provide Video Entertainment Services", ["monitor", "interrupt"])
        said = "Write the rainy-day scenario of Provide video entertainment services"
        self.assertIsNone(agent._capability_advice(puppet, sc, rep, said))  # named
        sc, rep = scenario("games", "Provide Video Gaming Services", ["play"])
        self.assertIsNone(agent._capability_advice(puppet, sc, rep, "a scenario"))  # nobody else involves "play"
        sc, rep = scenario("$c", "Something New", ["watch"])
        self.assertIsNone(agent._capability_advice(puppet, sc, rep, "a scenario"))  # a new capability
        sc, rep = scenario("ent", "Provide Video Entertainment Services", ["monitor"])
        self.assertIsNone(agent._capability_advice(puppet, sc, rep, None))  # told once already


class Turn(unittest.TestCase):
    """The plan loop: advice instead of a plan the first time, the plan the second time (same text, or another)."""

    def setUp(self):
        self.saved = (agent._llm, agent._scenario_plan)
        self.said = []

        def fake_scenario_plan(p, args, said=None):
            self.said.append(said)
            plan = {"summary": "", "kind": "scenario", "dsl": args["dsl"], "steps": [{"op": "scenario"}]}
            if said is not None and "cloud" not in said.lower() and "Entertainment" in args["dsl"]:
                plan["advice"] = {"not_named": "x", "capabilities": [{"capability": "Stream Video from a Cloud "
                                                                                    "Provider"}], "hint": "ask",
                                  "question": "Which capability?"}
            return plan, []
        agent._scenario_plan = fake_scenario_plan

    def tearDown(self):
        agent._llm, agent._scenario_plan = self.saved

    def script(self, *dsls):
        replies = iter(dsls)
        self.seen_tool = []

        def fake_llm(messages, tools, model, think=False, **_):
            if messages[-1]["role"] == "tool":
                self.seen_tool.append(json.loads(messages[-1]["content"].split("\n", 1)[-1])
                                      if messages[-1]["content"].lstrip().startswith("{") else messages[-1]["content"])
            call = {"id": "c", "type": "function", "function": {"name": "propose_scenario",
                                                                 "arguments": json.dumps({"summary": "s",
                                                                                          "dsl": next(replies)})}}
            return {"content": "", "tool_calls": [call]}, {}, 0.1
        agent._llm = fake_llm

    def test_understand_asks_which_capability(self):
        self.script('capability "Provide Video Entertainment Services"')
        r = agent.plan(puppet, Ad(), "Write the rainy-day scenario", [], None, None, phase="understand")
        self.assertEqual((r["kind"], len(r["trace"])), ("confirm", 1))  # asked without another model turn
        self.assertEqual(r["needs"]["questions"], ["Which capability?"])
        self.assertIn("advice", r["trace"][0])

    def test_plan_phase_advice_once_then_the_same_text_is_taken(self):
        self.script('capability "Provide Video Entertainment Services"', 'capability "Provide Video Entertainment Services"')
        r = agent.plan(puppet, Ad(), "Write the rainy-day scenario", [], None, None, phase="plan")
        self.assertEqual(r["kind"], "plan")
        self.assertEqual(len(r["trace"]), 2)
        self.assertIn("advice", r["trace"][0])
        self.assertIn("not_yet_proposed", self.seen_tool[0]["data"])
        self.assertIsNone(self.said[1])  # no second advice
        self.assertNotIn("advice", r["plan"])

    def test_named_in_the_answer(self):
        self.script('capability "Stream Video from a Cloud Provider"')
        history = [{"role": "user", "content": "Write the rainy-day scenario"},
                   {"role": "assistant", "content": "Which capability?"}]
        r = agent.plan(puppet, Ad(), "In Stream Video from a Cloud Provider", history, None, None, phase="plan")
        self.assertEqual((r["kind"], len(r["trace"])), ("plan", 1))
        self.assertIn("Write the rainy-day scenario", self.said[0])  # the user's turns are what was said


if __name__ == "__main__":
    unittest.main()
