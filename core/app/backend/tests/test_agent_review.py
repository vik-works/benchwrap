# SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
#
# SPDX-License-Identifier: Apache-2.0

"""The assistant's model review (review_model: the Capella adapter's Arcadia checks over /search, /object and /tree)
and the element names an answer links (agent._named), with a fake puppet.

    cd core/app/backend && python3 -m unittest discover -s tests -v
"""

import json
import sys
import unittest
from unittest import mock
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from benchwrap import adapters, agent  # noqa: E402

SA = {"id": "sa", "type": "SystemAnalysis", "name": "System Analysis"}
PKG = {"id": "fpkg", "type": "SystemFunctionPkg"}


def ref(name: str, *targets: str) -> dict:
    return {"name": name, "derived": True, "many": True, "count": len(targets),
            "targets": [{"id": t, "name": t} for t in targets]}


def fn(id: str, *refs: dict, parent: str | None = "root", described: bool = True) -> dict:
    path = [SA, PKG] + ([{"id": parent, "type": "SystemFunction"}] if parent else []) + [{"id": id}]
    return {"id": id, "name": id, "type": "SystemFunction", "path": path, "references": list(refs),
            "attributes": [{"name": "description", "value": "text" if described else None}]}


OBJS = {
    "root": fn("root", ref("subFunctions", "ok", "lonely"), parent=None),
    "ok": fn("ok", ref("allocatingSystemComponents", "sys"), ref("incoming", "x"), ref("inFunctionRealizations", "r"),
             ref("outFunctionRealizations", "o")),
    "lonely": fn("lonely", described=False),
    "cap": {"id": "cap", "name": "Play Games", "type": "Capability", "path": [SA, {"id": "cap"}],
            "references": [ref("involvedSystemComponents", "sys")], "attributes": []},
    "sys": {"id": "sys", "name": "IFE System", "type": "SystemComponent", "path": [SA, {"id": "cpkg"}, {"id": "sys"}],
            "references": [ref("allocatedFunctions", "ok"), ref("involvingCapabilities", "cap")],
            "attributes": [{"name": "description", "value": "the system"}]},
}


def puppet(method, route, content=None, **p):
    if route == "/search":
        return {"results": [{"id": o["id"], "name": o["name"], "type": o["type"], "layer": "SystemAnalysis"}
                            for o in OBJS.values() if o["type"] == p.get("type")]}
    if route == "/object":
        return OBJS[p["id"]]
    if route == "/tree":
        return {"items": []}
    if route == "/diagrams":
        return [{"uid": "d1", "name": "[SAB] IFE", "kind": "System Architecture Blank", "targetId": "sa"}]
    if route == "/elements":
        return [{"targetId": i, "name": i, "targetType": "SystemFunction", "kind": "DNodeContainer"}
                for i in ("ok", "lonely", "root")]
    raise AssertionError(route)


class Review(unittest.TestCase):
    def setUp(self):
        self.ad = adapters.adapters()["capella"]({})

    def findings(self, **kw) -> dict:
        out = self.ad.review(puppet, kw.get("layer"), kw.get("under"))
        self.assertEqual(set(out["_ids"]), {n for f in out["findings"] for n in f["elements"]})
        names = {o["name"]: o["id"] for o in OBJS.values()}
        return {f["check"]: [names[n] for n in f["elements"]] for f in out["findings"]} | {c: [] for c in out["passed"]}

    def test_layer(self):
        f = self.findings(layer="SA")
        self.assertEqual(f["leaf functions not allocated to any component or actor"], ["lonely"])
        self.assertEqual(f["leaf functions without any exchange (no incoming, no outgoing)"], ["lonely"])
        self.assertEqual(f["leaf functions not realized by any function of Logical Architecture"], ["lonely"])
        self.assertEqual(f["capabilities involving no function"], ["cap"])
        self.assertEqual(f["capabilities without any scenario"], ["cap"])
        self.assertEqual(f["elements without a description"], ["cap", "lonely"])
        self.assertEqual(f["components and actors with no function allocated"], [])  # passed

    def test_layer_from_scope_and_capability_scope(self):
        f = self.findings(under="cap")  # a capability: itself and what it involves; the layer from its path
        self.assertEqual(f["capabilities involving no function"], ["cap"])
        self.assertEqual(f["leaf functions not allocated to any component or actor"], [])

    def test_needs_a_layer(self):
        with self.assertRaises(ValueError):
            self.ad.review(puppet, None, None)

    def test_a_tool_of_the_assistant(self):
        names = [t["function"]["name"] for t in agent._tools(self.ad, "understand", True)]
        self.assertIn("review_model", names)
        out = agent._run_tool(puppet, self.ad, "review_model", {"layer": "SA"}, None)
        self.assertEqual(out["layer"], "System Analysis")
        self.assertNotIn("_ids", agent._as_data("review_model", out))  # the backend's, not the model's
        acc: dict[str, str] = {}
        agent._named(acc, out)
        self.assertEqual(acc["lonely"], "lonely")


class WhatTheUserSees(unittest.TestCase):
    """The open diagram up front: name, kind, what is on screen when zoomed in, a multi-selection (from the browser)."""

    def setUp(self):
        self.ad = adapters.adapters()["capella"]({})

    def test_diagram_with_view(self):
        out = agent._diagram(puppet, self.ad, "d1", {"in_view": ["lonely", "elsewhere"], "selected": ["ok", "root"]})
        self.assertEqual((out["name"], out["kind"]), ("[SAB] IFE", "System Architecture Blank"))
        self.assertEqual([e["id"] for e in out["on_screen"]], ["lonely"])
        self.assertEqual([e["id"] for e in out["off_screen"]], ["ok", "root"])
        self.assertEqual([e["id"] for e in out["selected"]], ["ok", "root"])
        self.assertEqual(list(out)[-2:], ["on_screen", "off_screen"])  # a cut takes the rest, not what is seen

    def test_whole_diagram_in_view(self):
        out = agent._diagram(puppet, self.ad, "d1", {"in_view": None, "selected": ["ok"]})
        self.assertNotIn("on_screen", out)
        self.assertEqual(len(out["elements"]), 3)
        self.assertNotIn("selected", out)  # one element: that is the selection, sent on its own

    def test_up_front_in_the_conversation(self):
        seen = []

        def llm(messages, tools, model, thinking=False, max_tokens=None, cancel=None):
            seen.append(messages)
            return {"content": "A diagram."}, {"completion_tokens": 3}, 0.1

        with mock.patch.object(agent, "_llm", llm), mock.patch.object(agent, "_system", lambda ad, direct: "s"):
            r = agent.plan(puppet, self.ad, "what am I looking at?", [], "d1", None,
                           view={"in_view": ["ok"], "selected": []})
        self.assertEqual(r["kind"], "answer")
        calls = [m for m in seen[0] if m.get("role") == "tool"]
        self.assertEqual(calls[0]["name"], "current_diagram")
        self.assertIn('"on_screen": [{"id": "ok"', calls[0]["content"])


class Named(unittest.TestCase):
    def test_names_to_ids(self):
        acc: dict[str, str] = {}
        agent._named(acc, {"results": [{"id": "1", "name": "Play Games"}, {"id": "2", "name": "  "}],
                           "findings": [{"elements": [{"id": "3", "name": "IFE System"}, {"id": "4", "name": "Play Games"}]}]})
        self.assertEqual(acc, {"Play Games": "1", "IFE System": "3"})


if __name__ == "__main__":
    unittest.main()
