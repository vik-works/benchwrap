# SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
#
# SPDX-License-Identifier: Apache-2.0

"""A functional chain as scenario text (chain_scenario.convert) and the findings about the chain, on a fake model:
OR/AND split and join, ITERATE loops, guards, exchanges alongside the control flow, a part of a chain, and a broken
chain's findings.

    cd core/app/backend && python3 -m unittest tests.test_chain_scenario -v
"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from benchwrap import chain_scenario as cs  # noqa: E402

LA = {"id": "la", "type": "LogicalArchitecture", "name": "Logical Architecture"}
CAP = {"id": "cap", "type": "CapabilityRealization", "name": "Broadcast"}


def ref(name, *targets):
    return {"name": name, "targets": [t if isinstance(t, dict) else {"id": t} for t in targets]}


class Model:
    """A fake puppet over a chain built with fn / ex / ctl / seq."""

    def __init__(self, name="Chain"):
        self.objs: dict[str, dict] = {}
        self.children: list[dict] = []
        self.chain = {"id": "ch", "name": name, "type": "FunctionalChain", "path": [LA, CAP, {"id": "ch"}],
                      "references": [ref("involvingCapabilityRealizations", {"id": "cap", "name": "Broadcast"})]}
        self.objs["ch"] = self.chain
        for c in ("server", "screen", "speaker"):
            self.objs[c] = {"id": c, "name": c.title(), "type": "LogicalComponent", "references": [],
                            "attributes": [{"name": "actor", "value": "false"}]}

    def fn(self, key, comp="server", name=None):
        f = {"id": "f_" + key, "name": name or key.title(), "type": "LogicalFunction",
             "references": [ref("allocatingLogicalComponents", {"id": comp, "name": comp.title()})] if comp else []}
        self.objs[f["id"]] = f
        self.objs["i_" + key] = {"id": "i_" + key, "type": "FunctionalChainInvolvementFunction",
                                 "references": [ref("involved", {"id": f["id"], "name": f["name"]})]}
        self.children.append({"id": "i_" + key, "type": "FunctionalChainInvolvementFunction"})

    def ctl(self, key, kind):
        self.objs["c_" + key] = {"id": "c_" + key, "type": "ControlNode", "references": [],
                                 "attributes": [{"name": "kind", "value": kind}]}
        self.children.append({"id": "c_" + key, "type": "ControlNode"})

    def _end(self, k):
        return ("c_" + k[1:]) if k.startswith("@") else ("i_" + k)

    def ex(self, a, b, name):
        eid = "x_" + name.replace(" ", "")
        self.objs.setdefault(eid, {"id": eid, "name": name, "type": "FunctionalExchange", "references": [
            ref("allocatingComponentExchanges", "ce")]})
        lid = f"l_{a}_{b}"
        self.objs[lid] = {"id": lid, "type": "FunctionalChainInvolvementLink", "references": [
            ref("involved", {"id": eid, "name": name}), ref("source", self._end(a)), ref("target", self._end(b))]}
        self.children.append({"id": lid, "type": "FunctionalChainInvolvementLink"})

    def seq(self, a, b, guard=None):
        sid = f"s_{a}_{b}"
        refs = [ref("source", self._end(a)), ref("target", self._end(b))]
        if guard:
            self.objs["g_" + sid] = {"id": "g_" + sid, "type": "Constraint", "name": "", "references": [],
                                     "attributes": []}
            self.objs["o_" + sid] = {"id": "o_" + sid, "type": "OpaqueExpression", "references": [],
                                     "attributes": [{"name": "bodies", "value": [guard]}]}
            refs.append(ref("condition", "g_" + sid))
        self.objs[sid] = {"id": sid, "type": "SequenceLink", "references": refs}
        self.children.append({"id": sid, "type": "SequenceLink"})

    def __call__(self, method, route, content=None, **p):
        if route == "/object":
            if p["id"] not in self.objs:
                raise KeyError(p["id"])
            return self.objs[p["id"]]
        if route == "/tree":
            if p["id"] == "ch":
                return {"items": self.children[p.get("offset", 0):], "total": len(self.children)}
            if p["id"].startswith("g_"):
                return {"items": [{"id": "o_" + p["id"][2:], "type": "OpaqueExpression"}], "total": 1}
            return {"items": [], "total": 0}
        if route == "/diagrams":
            return []
        raise AssertionError(route)


def body(out: dict) -> list[str]:
    lines = out["text"].splitlines()
    return [ln.strip() for ln in lines[lines.index("") + 1:] if ln.strip() and not ln.startswith("lifeline")]


def checks(out: dict) -> set[str]:
    return {f["check"] for f in out["findings"]}


class Convert(unittest.TestCase):
    def test_or_with_guards_and_exchanges_alongside(self):
        m = Model()
        m.fn("prep"), m.fn("video", "screen"), m.fn("audio", "speaker"), m.fn("done")
        m.ctl("or1", "OR"), m.ctl("or2", "OR")
        m.seq("prep", "@or1"), m.seq("@or1", "video", "video selected"), m.seq("@or1", "audio", "audio only")
        m.ex("prep", "video", "Video Stream"), m.ex("prep", "audio", "Audio Stream")  # data next to the control flow
        m.seq("video", "@or2"), m.seq("audio", "@or2"), m.seq("@or2", "done")
        out = cs.convert(m, "ch", check=False)
        self.assertEqual(body(out), [
            'Server does "Prep"', 'alt "video selected"', 'Server -> Screen : "Video Stream"', 'Screen does "Video"',
            'else "audio only"', 'Server -> Speaker : "Audio Stream"', 'Speaker does "Audio"', "end",
            'Server does "Done"'])
        self.assertFalse([f for f in out["findings"] if f["severity"] != "info"])

    def test_and_parallel(self):
        m = Model()
        m.fn("a"), m.fn("b", "screen"), m.fn("c", "speaker"), m.fn("d")
        m.ctl("s", "AND"), m.ctl("j", "AND")
        m.seq("a", "@s"), m.seq("@s", "b"), m.seq("@s", "c"), m.seq("b", "@j"), m.seq("c", "@j"), m.seq("@j", "d")
        out = cs.convert(m, "ch", check=False)
        self.assertEqual(body(out)[1:6], ["par", 'Screen does "B"', "and", 'Speaker does "C"', "end"])

    def test_iterate_cycle(self):
        m = Model()
        m.fn("start"), m.fn("store", "screen"), m.fn("prep"), m.fn("send")
        m.ctl("it", "ITERATE")
        m.seq("start", "@it"), m.seq("@it", "store", "more files"), m.ex("store", "prep", "Files"),
        m.seq("prep", "@it"), m.seq("@it", "send", "all prepared")
        out = cs.convert(m, "ch", check=False)
        self.assertEqual(body(out), ['Server does "Start"', 'loop "more files"', 'Screen does "Store"',
                                     'Screen -> Server : "Files"', 'Server does "Prep"', "end", 'Server does "Send"'])
        self.assertNotIn("several starts", checks(out))  # Capella's "first involvements" ignore sequence links

    def test_a_part_of_the_chain(self):
        m = Model()
        for k in ("a", "b", "c", "d"):
            m.fn(k)
        m.ex("a", "b", "x1"), m.ex("b", "c", "x2"), m.ex("c", "d", "x3")
        out = cs.convert(m, "ch", "f_b", "i_c", check=False)  # a function, an involvement
        self.assertEqual(body(out), ['Server does "B"', 'Server -> Server : "x2"', 'Server does "C"'])
        self.assertIn("(part)", out["text"].splitlines()[0])

    def test_broken_chain(self):
        m = Model()
        m.fn("cmd"), m.fn("cap"), m.fn("proc"), m.fn("video", "screen"), m.fn("audio", "speaker")
        m.fn("log", None), m.fn("lonely")
        m.ctl("or1", "OR")
        m.ex("cmd", "cap", "Selection")  # cap .. proc: nothing in between
        m.seq("proc", "@or1"), m.seq("@or1", "video", "video"), m.seq("@or1", "audio")  # no join, one guard missing
        m.seq("video", "log")
        out = cs.convert(m, "ch", check=False)
        found = checks(out)
        for c in ("OR split without a matching OR join", "OR branch without a guard",
                  "function performed by no component", "function connected to nothing on the chain",
                  "chain falls apart"):
            self.assertIn(c, found)
        self.assertIn('# "Log": performed by no component (left out)', body(out))

    def test_parent_function_and_empty_chain(self):
        m = Model("Stop [NOT DONE]")
        out = cs.convert(m, "ch", check=False)
        self.assertIn("empty chain", checks(out))
        m = Model()
        m.fn("a"), m.fn("parent", None)
        m.objs["f_parent"]["references"].append(ref("subFunctions", {"id": "f_a", "name": "A"}))
        m.ex("a", "parent", "x")
        self.assertIn("parent function on the chain", checks(cs.convert(m, "ch", check=False)))

    def test_not_a_chain(self):
        m = Model()
        with self.assertRaises(ValueError):
            cs.convert(m, "server", check=False)


if __name__ == "__main__":
    unittest.main()
