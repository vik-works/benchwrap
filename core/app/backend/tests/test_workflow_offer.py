# SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
#
# SPDX-License-Identifier: Apache-2.0

"""The guided workflow offered for a chat request (propose_workflow, workflow.offer) and started from a free goal:
the tool only for a new request outside a workflow, the word check's hint and fallback, nothing changed by an
offer, the stages left out, the generic briefs with the goal and the dossier, an existing capability adopted.

    cd core/app/backend && python3 -m unittest discover -s tests -v
"""

import json
from pathlib import Path
import sys
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_workflow import Flow, TypedAd  # noqa: E402  (sets the tests' own state directory first)

from benchwrap import agent, workflow  # noqa: E402

MULTI = "Model a new capability 'Order Duty-Free Goods' for passengers, with its actors, functions and a scenario."


class FakeAd:
    system_prompt = "You model."
    ops = ("create",)
    search_fields = ("id",)
    type_hint = creatable_hint = ""


def call(name: str, args: dict) -> dict:
    return {"content": "", "tool_calls": [{"id": "1", "function": {"name": name, "arguments": json.dumps(args)}}]}


class Words(unittest.TestCase):
    def test_multi_stage_requests(self):
        for t in (MULTI, "Take the capability 'Provide Wi-Fi Connectivity Service' from capability to architecture",
                  "Create a capability for in-seat food ordering with actors, system functions and modes"):
            self.assertTrue(workflow.looks_multi_stage(t), t)
        for t in ("Rename the capability 'Provide Wi-Fi Connectivity Service' to 'Provide Wi-Fi'",
                  "In System Analysis, involve the actor 'Ground Operator' in the capability 'Provide Wi-Fi'",
                  "How many capabilities, actors and functions are there?",
                  "Under 'Entertain', create a system function 'Stream Radio' and allocate it to 'IFE System'", ""):
            self.assertFalse(workflow.looks_multi_stage(t), t)

    def test_offer(self):
        o = workflow.offer(MULTI)
        self.assertEqual((o["capability_name"], o["skip"]), ("Order Duty-Free Goods", []))
        self.assertEqual([s["id"] for s in o["stages"]], workflow.STAGE_IDS)
        o = workflow.offer("x", {"goal": "  order  snacks ", "capability_name": "Order Snacks",
                                 "skip_stages": ["modes", "capability", "nope", "rainy"]})
        self.assertEqual((o["goal"], o["capability_name"]), ("order snacks", "Order Snacks"))
        self.assertEqual(o["skip"], ["modes", "rainy"])  # never the capability, only known stages
        self.assertTrue(next(s for s in o["stages"] if s["id"] == "modes")["skip"])


class Plan(unittest.TestCase):
    """agent.plan with the language model faked: the tool, the hint, the offer."""

    def run_plan(self, request, answers, **k):
        sent = []

        def llm(messages, tools, model, thinking=False, max_tokens=None, cancel=None):
            sent.append({"tools": [t["function"]["name"] for t in tools or []], "user": messages[-1]["content"]})
            return answers.pop(0), {"completion_tokens": 3}, 0.1
        with mock.patch.object(agent, "_llm", llm), mock.patch.object(agent, "_system", lambda ad, direct: "s"), \
                mock.patch.object(agent, "_check_plan", lambda *a: []), mock.patch.object(agent, "_label", lambda *a: None):
            return agent.plan(None, FakeAd(), request, [], None, None, **k), sent

    def test_offered_through_the_tool(self):
        r, sent = self.run_plan(MULTI, [call("propose_workflow", {"goal": "duty-free orders",
                                                                  "capability_name": "Order Duty-Free Goods",
                                                                  "skip_stages": ["modes"]})], offer_workflow=True)
        self.assertEqual(r["kind"], "offer")
        self.assertEqual((r["offer"]["goal"], r["offer"]["skip"]), ("duty-free orders", ["modes"]))
        self.assertIn("propose_workflow", sent[0]["tools"])
        self.assertIn(agent.WORKFLOW_HINT, sent[0]["user"])  # the word check's hint, with this request only
        self.assertNotIn("plan", r)

    def test_not_offered_inside_a_workflow_or_when_declined(self):
        for k in ({}, {"offer_workflow": False}, {"offer_workflow": True, "phase": "plan"}):
            r, sent = self.run_plan(MULTI, [call("propose_workflow", {"goal": "g"}), {"content": "ok"}, {"content": "ok"}], **k)
            self.assertNotIn("propose_workflow", sent[0]["tools"], k)
            self.assertNotIn(agent.WORKFLOW_HINT, sent[0]["user"])
            self.assertNotEqual(r["kind"], "offer")

    def test_simple_request_has_no_hint_and_no_offer(self):
        step = {"op": "rename", "id": "x", "name": "y"}
        r, sent = self.run_plan("Rename the capability 'A' to 'B'",
                                [call("propose_plan", {"summary": "s", "steps": [step]})], offer_workflow=True)
        self.assertEqual(r["kind"], "plan")
        self.assertIn("propose_workflow", sent[0]["tools"])  # the model decides; it did not offer
        self.assertNotIn(agent.WORKFLOW_HINT, sent[0]["user"])
        self.assertNotIn("offer", r)

    def test_plan_for_a_multi_stage_request_carries_the_offer(self):
        step = {"op": "create", "parent": "p", "type": "Capability", "name": "Order Duty-Free Goods"}
        r, _ = self.run_plan(MULTI, [call("propose_plan", {"summary": "s", "steps": [step]})], offer_workflow=True)
        self.assertEqual(r["kind"], "plan")
        self.assertEqual(r["offer"]["capability_name"], "Order Duty-Free Goods")


class FreeGoal(unittest.TestCase):
    def setUp(self):
        workflow._flows.clear()
        self.m = Flow()

    def test_skipped_stages_and_briefs(self):
        wf = workflow.start("ann", goal="passengers order snacks from the seat display", capability_name=" Order  Snacks",
                            skip=["modes", "capability", "rainy"])
        self.assertEqual((wf["title"], wf["skip"]), ("Order Snacks", ["modes", "rainy"]))
        v = workflow.view(wf)
        self.assertEqual([s["id"] for s in v["stages"] if s.get("omit")], ["modes", "rainy"])
        self.assertIn("“Order Snacks”", v["brief"])
        self.assertIn("passengers order snacks", v["brief"])
        wf["dossier"]["capability"] = {"id": "c1", "name": "Order Snacks", "type": "Capability"}
        wf["dossier"]["system"] = {"id": "s1", "name": "IFE System", "type": "SystemComponent"}
        for want in ("actors", "functions", "exchanges", "sunny", "diagram"):
            workflow.advance(wf, "next")
            self.assertEqual(workflow.STAGE_IDS[wf["stage"]], want)
            b = workflow.brief(wf)
            self.assertNotIn("{", b)
            if want == "actors":
                self.assertIn("Step 2 of 6 of the workflow “Order Snacks”", workflow.request(wf, ""))
            if want != "diagram":
                self.assertIn("passengers order snacks", b, want)  # each stage keeps to the goal
        self.assertIn("“[SAB] Order Snacks” on “IFE System”", workflow.brief(wf))
        self.assertNotIn("mode", workflow.request(wf, "").split("Decided so far")[0].lower().replace("model", ""))
        planned = [x["stage"] for x in wf["log"] if x.get("planned")]
        self.assertEqual(planned, ["modes", "rainy"])
        v = workflow.view(wf)
        self.assertEqual([s["state"] for s in v["stages"] if s["id"] in ("modes", "rainy")], ["skipped", "skipped"])
        workflow.advance(wf, "next")
        self.assertEqual(wf["status"], "done")

    def test_scenario_brief_names_modes_only_when_there_are_some(self):
        wf = workflow.start("ann", goal="order snacks")
        wf["stage"] = workflow.STAGE_IDS.index("sunny")
        self.assertNotIn("mode", workflow.brief(wf))
        self.assertIn("of the dossier", workflow.brief(wf))
        wf["dossier"]["modes"] = [{"id": "m", "name": "Cruise", "type": "Mode", "available": True}]
        self.assertIn("in the mode “Cruise”", workflow.brief(wf))
        wf["stage"] += 1
        self.assertIn("its modes (“Cruise”)", workflow.brief(wf))
        self.assertIn("not the weather", workflow.brief(wf))  # a free run read "rainy day" as heavy rain

    def test_routes(self):
        from benchwrap import main
        saved = (main.puppet, main.tool, agent.plan, main.agent.available)
        seen = []
        try:
            main.puppet, main.tool, main.agent.available = self.m, lambda: TypedAd(), lambda: True
            self.m.objs["cap"]["name"] = "Cap"

            def fake_plan(puppet, ad, request, history, *a, **k):
                seen.append(k.get("offer_workflow"))
                return {"kind": "offer", "offer": workflow.offer(request, {"goal": request, "capability_name": "Cap"})}
            agent.plan = fake_plan
            r = main.agent_plan({"message": MULTI}, x_user="ann")
            self.assertEqual((r["kind"], r["offer"]["exists"]), ("offer", True))  # the fake model has "Cap"
            self.assertFalse([c for c in self.m.calls if c[1] in ("/create", "/set", "/link")])  # an offer changes nothing
            main.agent_plan({"message": MULTI, "no_workflow": True}, x_user="ann")
            self.assertEqual(seen, [True, False])
            # started from the offer: the named capability exists, so it is taken as it is
            v = main.workflow_start({"goal": "g", "capability_name": "cap", "skip": ["modes"]}, x_user="ann")
            self.assertEqual((v["status"], v["dossier"]["capability"]["id"], v["skip"]), ("applied", "cap", ["modes"]))
            main.agent_plan({"message": "", "workflow": v["id"]}, x_user="ann")
            self.assertFalse(seen[-1])  # inside a workflow: no offer
            v = main.workflow_start({"goal": "g", "capability_name": "Order Snacks"}, x_user="ann")
            self.assertEqual(v["status"], "open")
        finally:
            main.puppet, main.tool, agent.plan, main.agent.available = saved


if __name__ == "__main__":
    unittest.main()
