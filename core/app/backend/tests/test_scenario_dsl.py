# SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
#
# SPDX-License-Identifier: Apache-2.0

"""Scenario text: grammar, error messages, execution semantics, exporter, validator, compiler.

Unit tests run on a small invented model (no puppet). The round trip over a real model's scenarios runs when a
BenchWrap backend answers at SCENARIO_DSL_BASE (default http://localhost:8711, read-only; skipped otherwise):

    cd core/app/backend && python3 -m unittest discover -s tests -v
"""

import json
import os
import sys
import unittest
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from benchwrap import scenario_dsl as d  # noqa: E402

DOCS = Path(__file__).resolve().parents[3] / "docs" / "scenarios"

# ------------------------------------------------------------------------------------------------ a tiny model

SUPER = {"SystemComponent": {"Component"}, "LogicalComponent": {"Component"}, "SystemFunction": {"AbstractFunction"},
         "Mode": {"AbstractState"}, "State": {"AbstractState"}}
SA = [{"id": "prj", "name": "Demo", "type": "Project"}, {"id": "se", "name": "Demo", "type": "SystemEngineering"},
      {"id": "sa", "name": "System Analysis", "type": "SystemAnalysis"}]


class FakeModel(d.Model):
    def __init__(self) -> None:
        super().__init__()
        self.objs: dict[str, dict] = {}

    def add(self, id: str, name: str, type: str, parent: list[dict] | None = None, attrs: dict | None = None,
            refs: dict | None = None) -> list[dict]:
        path = (parent or SA) + [{"id": id, "name": name, "type": type}]
        self.objs[id] = {"id": id, "name": name, "type": type, "path": path,
                         "attributes": [{"name": k, "value": v} for k, v in (attrs or {}).items()],
                         "references": [{"name": k, "targets": [self._t(x) for x in v]} for k, v in (refs or {}).items()]}
        return path

    def _t(self, id: str) -> dict:
        o = self.objs.get(id)
        return {"id": id, "name": o["name"] if o else None, "type": o["type"] if o else None}

    def link(self, id: str, ref: str, *targets: str) -> None:
        o = self.objs[id]
        for r in o["references"]:
            if r["name"] == ref:
                r["targets"] += [self._t(x) for x in targets]
                return
        o["references"].append({"name": ref, "targets": [self._t(x) for x in targets]})

    def _get(self, route: str, **p):
        if route == "object":
            if p["id"] not in self.objs:
                raise KeyError(p["id"])
            return self.objs[p["id"]]
        if route == "search":
            q, t = p.get("q", "").lower(), p.get("type")
            res = [o for o in self.objs.values() if q in o["name"].lower()
                   and (t is None or o["type"] == t or t in SUPER.get(o["type"], set()))]
            return {"results": [{"id": o["id"], "name": o["name"], "type": o["type"], "layer": "SystemAnalysis",
                                 "path": " › ".join(x["name"] for x in o["path"][:-1])} for o in res]}
        raise KeyError(route)


def demo() -> FakeModel:
    m = FakeModel()
    m.add("cpkg", "Capabilities", "CapabilityPkg")
    m.add("cap", "Watch Movies", "Capability", SA + [{"id": "cpkg", "name": "Capabilities", "type": "CapabilityPkg"}])
    m.add("spkg", "Structure", "SystemComponentPkg")
    st = SA + [{"id": "spkg", "name": "Structure", "type": "SystemComponentPkg"}]
    m.add("sys", "IFE", "SystemComponent", st, {"actor": "false"})
    m.add("pax", "Passenger", "SystemComponent", st, {"actor": "true"})
    m.add("p_sys", "IFE", "Part", st, refs={"abstractType": ["sys"]})
    m.add("p_pax", "Passenger", "Part", st, refs={"abstractType": ["pax"]})
    m.link("sys", "representingParts", "p_sys")
    m.link("pax", "representingParts", "p_pax")
    m.add("root", "Root System Function", "SystemFunction")
    fr = SA + [{"id": "root", "name": "Root System Function", "type": "SystemFunction"}]
    m.add("f_sel", "Select Movie", "SystemFunction", fr, refs={"allocationBlocks": ["pax"]})
    m.add("f_play", "Play Movie", "SystemFunction", fr, refs={"allocationBlocks": ["sys"]})
    m.add("f_watch", "Watch Movie", "SystemFunction", fr, refs={"allocationBlocks": ["pax"]})
    m.link("pax", "allocatedFunctions", "f_sel", "f_watch")
    m.link("sys", "allocatedFunctions", "f_play")
    for port, fn in (("o1", "f_sel"), ("i1", "f_play"), ("o2", "f_play"), ("i2", "f_watch")):
        m.add(port, port.upper(), "FunctionOutputPort" if port[0] == "o" else "FunctionInputPort",
              fr + [{"id": fn, "name": m.objs[fn]["name"], "type": "SystemFunction"}])
    m.add("fe_req", "Movie Request", "FunctionalExchange", fr, refs={"source": ["o1"], "target": ["i1"]})
    m.add("fe_vid", "Video", "FunctionalExchange", fr, refs={"source": ["o2"], "target": ["i2"]})
    m.add("fe_vid2", "Video", "FunctionalExchange", fr, refs={"source": ["o1"], "target": ["i1"]})  # same name, P->S
    sm = st + [{"id": "sys", "name": "IFE", "type": "SystemComponent"}, {"id": "sm", "name": "Modes", "type": "StateMachine"}]
    m.add("reg", "Default Region", "Region", sm)
    m.add("m_on", "Connected", "Mode", sm + [{"id": "reg", "name": "Default Region", "type": "Region"}])
    return m


GOOD = """\
scenario "Watch a movie" ES          # a comment
capability "Watch Movies" at SA

lifeline Pax : actor "Passenger"
lifeline IFE : system

IFE mode "Connected"
Pax does "Select Movie"
Pax -> IFE : "Movie Request"
IFE does "Play Movie"
alt "link up"
  IFE -> Pax : "Video"
  Pax does "Watch Movie"
else "link lost"
  IFE mode "Offline"
end
"""


class Grammar(unittest.TestCase):
    def test_parse_good(self):
        sc, diags = d.parse(GOOD)
        self.assertEqual(diags, [])
        self.assertEqual((sc.name, sc.kind, sc.capability, sc.layer), ("Watch a movie", "ES", "Watch Movies", "SA"))
        self.assertEqual([(ll.alias, ll.role, ll.name) for ll in sc.lifelines],
                         [("Pax", "actor", "Passenger"), ("IFE", "system", None)])
        fr = sc.body[-1]
        self.assertIsInstance(fr, d.Fragment)
        self.assertEqual([op.guard for op in fr.operands], ["link up", "link lost"])

    def test_render_is_canonical_and_stable(self):
        sc, _ = d.parse(GOOD)
        text = d.render(sc)
        sc2, diags = d.parse(text)
        self.assertEqual(diags, [])
        self.assertEqual(d.render(sc2), text)
        self.assertNotIn("#", text)

    def test_strings(self):
        sc, diags = d.parse('scenario "say \\"hi\\" \\\\ there" FS\ncapability "C # not a comment" at SA\n')
        self.assertEqual(diags, [])
        self.assertEqual(sc.name, 'say "hi" \\ there')
        self.assertEqual(sc.capability, "C # not a comment")
        self.assertEqual(d.quote(sc.name), '"say \\"hi\\" \\\\ there"')

    def test_accepted_variants(self):
        sc, diags = d.parse('scenario "s" es\ncapability "c"\nlifeline A : actor\nlifeline "B b" : system\n'
                            'state A "x"\nfunction "B b" "f"\nA => "B b" : "call"\n"B b" --> A : "back"\n'
                            'par\n A -> A : "x"\nand\n A -> A : "y"\nend\n')
        self.assertEqual(diags, [])
        self.assertEqual(sc.kind, "ES")
        self.assertEqual([type(x).__name__ for x in sc.body], ["State", "State", "Message", "Message", "Fragment"])
        self.assertEqual(sc.body[1].what, "does")
        rows, ev = d.events(sc)
        self.assertEqual(ev, [])
        call, reply = [r for r in rows if r["k"] == "message"][:2]
        self.assertEqual(reply["closes"], call["opens"])

    def assertError(self, text, *fragments, line=None):
        _, diags = d.parse(text)
        errs = [x for x in diags if x.severity == "error"]
        self.assertTrue(errs, f"no error for {text!r}")
        msg = " | ".join(str(x) for x in errs)
        for f in fragments:
            self.assertIn(f, msg)
        if line is not None:
            self.assertIn(line, [x.line for x in errs], msg)

    def test_errors(self):
        head = 'scenario "s" ES\ncapability "c" at SA\nlifeline A : actor\n'
        self.assertError('lifeline A : actor\n', "must start with", line=1)
        self.assertError('scenario s ES\n', "in double quotes", line=1)
        self.assertError('scenario "s" XY\n', "scenario kind", line=1)
        self.assertError(head + 'A -> B : "x"\n', "unknown lifeline 'B'", "declare it first", line=4)
        self.assertError(head + 'A -> A "x"\n', "write ':' before the message's name", line=4)
        self.assertError(head + 'A -> A : "x\n', "unterminated string", line=4)
        self.assertError(head + 'alt link up\nend\n', 'put the guard in double quotes: alt "link ...', line=4)
        self.assertError(head + 'alt "g"\nA -> A : "x"\n', "'alt' opened here is never closed", line=4)
        self.assertError(head + 'end\n', "'end' closes nothing", line=4)
        self.assertError(head + 'else "g"\n', "outside a fragment", line=4)
        self.assertError(head + 'lifeline alt : actor\n', "'alt' is a keyword", line=4)
        self.assertError(head + 'lifeline A : actor\n', "declared twice", line=4)
        self.assertError(head + 'lifeline B : wizard\n', "expected the lifeline's role", line=4)
        self.assertError(head + 'A -> A : "x" (no idea)\n', "unknown option", line=4)
        self.assertError(head + 'A -> A : "x" $\n', "unexpected character", line=4)
        self.assertError('scenario "s" ES\n', "no capability line")

    def test_structure_errors(self):
        head = 'scenario "s" ES\ncapability "c" at SA\nlifeline A : actor\nlifeline B : actor\n'

        def errs(body):
            sc, diags = d.parse(head + body)
            self.assertEqual(diags, [])
            return [str(x) for x in d.events(sc)[1]]

        self.assertIn("has no open execution", " ".join(errs('A -> B : "x"\nend B\n')))
        self.assertIn("add 'end B' inside the branch",
                      " ".join(errs('alt "g"\n  A -> B : "x" ...\nelse "h"\n  A -> B : "y"\nend\n')))
        self.assertIn("reply from 'B'", " ".join(errs('B --> A : "r"\n')))
        self.assertIn("does not cover B", " ".join(errs('opt "g" over A\n  A -> B : "x"\nend\n')))
        self.assertIn("never ends", " ".join(errs('A -> B : "x" ...\n')))


class Executions(unittest.TestCase):
    def rows(self, body):
        sc, diags = d.parse('scenario "s" ES\ncapability "c" at SA\nlifeline A : actor\nlifeline B : actor\n'
                            'lifeline C : actor\n' + body)
        self.assertEqual(diags, [])
        rows, ev = d.events(sc)
        self.assertEqual([x for x in ev if x.severity == "error"], [])
        return [(r["k"], r.get("lifeline", r.get("to"))) for r in rows]

    def test_auto_close_after_receiver_lines(self):
        self.assertEqual(self.rows('A -> B : "x"\nB does "f"\nB mode "m"\nA does "g"\n'),
                         [("message", 1), ("state", 1), ("state", 1), ("end", 1), ("state", 0)])

    def test_keep_open(self):
        self.assertEqual(self.rows('A -> B : "x" ...\nB -> C : "y"\nC does "f"\nend B\n'),
                         [("message", 1), ("message", 2), ("state", 2), ("end", 2), ("end", 1)])

    def test_interleaved_ends(self):
        # the loop of the IFE sample's "Flight Phases": B's execution ends before C's
        self.assertEqual(self.rows('A -> B : "x" ...\nB -> C : "y" ...\nend B\nend C\n'),
                         [("message", 1), ("message", 2), ("end", 1), ("end", 2)])

    def test_no_execution(self):
        self.assertEqual(self.rows('A -> B : "x" (no execution)\n'), [("message", 1)])


def outline(rows, lifelines=("A", "B", "C")):
    return {"id": "sc1", "name": "S", "kind": "DATA_FLOW", "lifelines": [
        {"index": i, "id": f"ir{i}", "name": n, "instance": {"id": f"p{i}", "name": n, "type": "Part"},
         "type": {"id": f"c{i}", "name": n, "type": "SystemComponent"}} for i, n in enumerate(lifelines)],
        "rows": rows, "unmapped": []}


def msg(id, f, t, name, opens=None, kind="async"):
    r = {"k": "message", "id": id, "name": name, "kind": kind, "from": f, "to": t,
         "exchange": {"id": "x" + id, "name": name, "type": "FunctionalExchange"}, "items": []}
    if opens:
        r["opens"] = [{"execution": opens, "lifeline": t}]
    return r


class Exporter(unittest.TestCase):
    def roundtrip(self, o):
        sc, notes = d.from_outline(o, {"id": "cap", "name": "C"}, "SA", {"c0"})
        text = d.render(sc)
        sc2, diags = d.parse(text)
        self.assertEqual(diags, [], text)
        rows, _ = d.events(sc2)
        self.assertEqual(d.diff_events(d.normalize_outline(o), d.normalize_events(rows)), [], text)
        self.assertEqual(d.render(sc2), text)
        return text

    def test_flat(self):
        text = self.roundtrip(outline([
            msg("m1", 0, 1, "x", "e1"), {"k": "state", "kind": "SystemFunction", "what": {"name": "f"}, "lifeline": 1},
            {"k": "end", "id": "e1", "lifeline": 1}, msg("m2", 1, 0, "y", "e2"), {"k": "end", "id": "e2", "lifeline": 0}]))
        self.assertIn('lifeline A : actor\n', text)
        self.assertIn('lifeline B : system "B"\n', text)  # the system's name is always written
        self.assertIn('A -> B : "x"\nB does "f"\nB -> A : "y"\n', text)
        self.assertNotIn("...", text)

    def test_nested_and_fragments(self):
        text = self.roundtrip(outline([
            {"k": "state", "kind": "Mode", "what": {"name": "On"}, "lifeline": 1},
            {"k": "open", "id": "cf", "op": "alt", "covers": [0, 1, 2]},
            {"k": "operand", "id": "o1", "guard": "g1"},
            msg("m1", 0, 1, "x", "e1"), msg("m2", 1, 2, "y", "e2"),
            {"k": "end", "id": "e1", "lifeline": 1}, {"k": "end", "id": "e2", "lifeline": 2},
            {"k": "operand", "id": "o2", "guard": None},
            msg("m3", 0, 1, "z", "e3"), {"k": "end", "id": "e3", "lifeline": 1},
            {"k": "close", "id": "cf"},
            {"k": "ref", "id": "iu", "name": "r", "scenario": {"id": "s2", "name": "Other"}, "covers": [0, 1]},
        ]))
        self.assertIn('alt "g1"\n  A -> B : "x" ...\n  B -> C : "y" ...\n  end B\n  end C\nelse\n',
                      text)
        self.assertIn('ref "Other" over A, B\n', text)

    def test_over_only_when_it_differs(self):
        text = self.roundtrip(outline([
            {"k": "open", "id": "cf", "op": "opt", "covers": [0, 1, 2]}, {"k": "operand", "id": "o1", "guard": "g"},
            msg("m1", 0, 1, "x", "e1"), {"k": "end", "id": "e1", "lifeline": 1}, {"k": "close", "id": "cf"}]))
        self.assertIn('opt "g" over A, B, C\n', text)

    def test_end_before_state_on_receiver(self):
        self.roundtrip(outline([msg("m1", 0, 1, "x", "e1"), {"k": "end", "id": "e1", "lifeline": 1},
                                {"k": "state", "kind": "Mode", "what": {"name": "On"}, "lifeline": 1}]))


class Validation(unittest.TestCase):
    def test_resolution_table(self):
        m = demo()
        sc, rep = d.check(GOOD, m)
        self.assertTrue(rep.ok, rep.table())
        by = {(i.what, i.text): i for i in rep.items}
        self.assertEqual(by[("capability", "Watch Movies")].id, "cap")
        self.assertEqual(rep.lifelines["Pax"]["instance"], "p_pax")
        self.assertEqual(rep.lifelines["IFE"]["element"], "sys")  # the system, found without a name
        self.assertEqual(by[("exchange", "Pax -> IFE : Movie Request")].id, "fe_req")
        # "Video" twice in the model: only one connects IFE to the passenger
        self.assertEqual(by[("exchange", "IFE -> Pax : Video")].id, "fe_vid")
        self.assertEqual(by[("mode", "Connected")].status, "resolved")
        off = by[("mode", "Offline")]
        self.assertEqual((off.status, off.create["parent"], off.create["type"]), ("create", "reg", "Mode"))
        self.assertIn("4 to create", rep.table())  # the mode, and involving both lifelines in the capability

    def test_to_create_and_errors(self):
        m = demo()
        text = GOOD.replace('"Watch Movies" at SA', '"Stream Movies" at SA').replace(
            'IFE -> Pax : "Video"\n  Pax does "Watch Movie"',
            'IFE -> Pax : "Video Stream"\n  Pax does "Watch Movie"\n  IFE -> Pax : "Subtitles"')
        text = text.replace('lifeline IFE : system\n', 'lifeline IFE : system\nlifeline Cloud : actor "Cloud"\n')
        text = text.replace('Pax does "Select Movie"\n', 'Pax does "Select Movie"\nCloud does "Serve"\n')
        sc, rep = d.check(text, m)
        by = {(i.what, i.text): i for i in rep.items}
        self.assertEqual(by[("capability", "Stream Movies")].status, "create")
        self.assertEqual(by[("capability", "Stream Movies")].create["parent"], "cpkg")
        self.assertEqual(by[("lifeline", "Cloud")].create["type"], "System Actor")
        self.assertEqual(by[("function", "Serve")].status, "create")
        self.assertTrue(any(i.what == "allocation" and i.create["op"] == "link" and i.create["relation"] == "allocates"
                            and i.create["target"].startswith("$") for i in rep.items))
        vs = by[("exchange", "IFE -> Pax : Video Stream")]
        self.assertEqual((vs.status, vs.create["op"], vs.create["source"], vs.create["target"]),
                         ("create", "connect", "f_play", "f_watch"))
        # the new actor is involved in the new capability (optional: Capella may have done it)
        inv = [i for i in rep.items if i.what == "involvement"]
        self.assertTrue(inv and all(i.create["optional"] for i in inv))
        # the second message has no 'Pax does' after it, but the passenger's last function is not taken for the
        # receiver: the receiver's function must follow the message
        sub = by[("exchange", "IFE -> Pax : Subtitles")]
        self.assertEqual(sub.status, "error")
        self.assertIn("which function of Pax receives it", sub.detail)
        self.assertFalse(rep.ok)
        self.assertFalse(d.compile(sc, rep)["ok"])

    def test_role_mismatch_and_pins(self):
        m = demo()
        sc, rep = d.check(GOOD.replace('lifeline Pax : actor "Passenger"', 'lifeline Pax : system "Passenger"'), m)
        self.assertIn("is an actor: write ': actor'", rep.table())
        sc, rep = d.check(GOOD.replace('"Movie Request"', '"Movie Request" @fe_vid'), m)
        self.assertIn("@fe_vid does not connect", rep.table())
        self.assertIn("is named “Video”", rep.table())
        sc, rep = d.check(GOOD.replace('"Movie Request"', '"Movie Request" @nope'), m)
        self.assertIn("@nope is no element of the model", rep.table())

    def test_wrong_layer_kind(self):
        sc, rep = d.check('scenario "s" OES\ncapability "Watch Movies" at SA\n', demo())
        self.assertIn("a OES belongs to OA, not SA", rep.table())

    def test_compile(self):
        sc, rep = d.check(GOOD, demo())
        out = d.compile(sc, rep)
        self.assertTrue(out["ok"], out.get("errors"))
        ops = [s["op"] for s in out["steps"]]
        # the new mode, the involvements (nothing is involved in "Watch Movies" yet), the scenario, the lifelines
        self.assertEqual(ops[:4], ["create", "link", "link", "scenario"])
        self.assertEqual({s["target"] for s in out["steps"] if s["op"] == "link"}, {"pax", "sys"})
        scen = out["steps"][3]
        self.assertEqual((scen["activity"], scen["capability"]), (d.SCENARIO_ACTIVITY[("ES", "SA")], "cap"))
        lls = [s for s in out["steps"] if s["op"] == "lifeline"]
        self.assertEqual([(s["lane"], s["instance"], s["tool"]) for s in lls],
                         [(0, "p_pax", "add.multiple.lifelines.for.an.existing.actor"),
                          (1, "p_sys", "add.multiple.lifelines.for.an.existing.component")])
        ev = [s for s in out["steps"] if s["op"] in ("message", "state", "fragment", "operand")]
        self.assertEqual([s["op"] for s in ev],
                         ["state", "state", "message", "state", "fragment", "message", "state", "operand", "state"])
        self.assertIsNone(ev[0]["after"])  # the first event: at the start
        req = ev[2]
        self.assertEqual((req["from"], req["to"], req["exchange"], req["opens"], req["after"]),
                         ("$L_Pax", "$L_IFE", "fe_req", "x1", ev[1]["ref"].join("$ ").strip()))
        self.assertEqual((ev[3]["on"], ev[3]["after"]), ("$x1", "$" + req["ref"]))  # "IFE does" inside the execution
        frag = ev[4]
        self.assertEqual((frag["tool"], frag["guard"], frag["after"]), ("alt", "link up", "$x1"))  # after it ended
        self.assertEqual(frag["covers"], ["$L_Pax", "$L_IFE"])
        self.assertEqual(ev[5]["after"], f"${frag['ref']}.op0")  # the first event of a branch: at its top
        self.assertEqual((ev[7]["fragment"], ev[7]["guard"]), (f"${frag['ref']}", "link lost"))
        self.assertEqual(ev[8]["after"], f"${frag['ref']}.op1")
        self.assertIn("alt over $L_Pax, $L_IFE [link up]", d.steps_text(out))

    def test_compile_refuses_what_it_cannot_build(self):
        m = demo()
        for change, says in ((('Pax -> IFE : "Movie Request"', 'Pax => IFE : "Movie Request"'), "call messages"),
                             (('Pax -> IFE : "Movie Request"', '? -> IFE : "Movie Request"'), "found and lost"),
                             (('scenario "Watch a movie" ES', 'scenario "Watch a movie" FS'), "a FS is not")):
            sc, rep = d.check(GOOD.replace(*change), m)
            out = d.compile(sc, rep) if rep.ok else {"ok": False, "errors": [rep.table()]}
            with self.subTest(says=says):
                self.assertFalse(out["ok"])
        sc, rep = d.check(GOOD, m)
        out = d.compile(sc, rep, max_events=3)
        self.assertFalse(out["ok"])
        self.assertIn("at most 3", " ".join(out["errors"]))

    def test_canonical_ignores_pins_aliases_and_implied_over(self):
        a, _ = d.parse(GOOD.replace('"Movie Request"', '"Movie Request" @fe_req').replace('alt "link up"',
                                                                                           'alt "link up" over Pax, IFE'))
        b, _ = d.parse(GOOD.replace("Pax", "Passenger").replace('lifeline Passenger : actor "Passenger"',
                                                                 "lifeline Passenger : actor"))
        self.assertEqual(d.canonical(a), d.canonical(b, [ll.alias for ll in a.lifelines]))
        sa, _ = d.parse(GOOD.replace("lifeline IFE : system", 'lifeline IFE : component "IFE"'))
        self.assertIn("lifeline IFE : system", d.canonical(sa))  # at SA the one non-actor component is the system
        c, _ = d.parse(GOOD.replace('else "link lost"', 'else "link down"'))
        self.assertNotEqual(d.canonical(a), d.canonical(c))


class Build(unittest.TestCase):
    """The builder's calls, against a puppet that records them and answers like Capella (no ordering semantics)."""

    def test_calls_and_refs(self):
        sc, rep = d.check(GOOD, demo())
        compiled = d.compile(sc, rep)
        calls: list[tuple] = []
        state = {"lifelines": [], "rows": [], "n": 0}

        def nid(p: str) -> str:
            state["n"] += 1
            return f"{p}{state['n']}"

        def call(method, route, body=None, **q):
            calls.append((route, body, q))
            if route == "/createDiagram":
                state["lifelines"] = [{"id": "ir0", "instance": {"id": "p_sys"}, "views": ["v_ir0", "v_x_ir0"]}]
                return {"uid": "U"}
            if route == "/scenario":
                return {"id": "SC", "lifelines": state["lifelines"], "rows": state["rows"]}
            if route == "/delete":
                state["lifelines"] = []
                return {"executed": True}
            if route == "/tool":
                t = q["tool"]
                if t.startswith("add.multiple"):
                    i = nid("ir")
                    state["lifelines"].append({"id": i, "instance": {"id": q["pick"]}, "views": ["v" + i, "vx" + i]})
                elif t == "functional.exchange":
                    m, x = nid("m"), nid("x")
                    state["rows"].append({"k": "message", "id": m, "exchange": {"id": q["pick"]}, "name": "n",
                                          "opens": [{"execution": x, "views": ["v" + x]}]})
                elif t in ("state.mode", "allocated.function"):
                    state["rows"].append({"k": "state", "id": nid("s")})
                elif t == "alt":
                    cf, op = nid("cf"), nid("op")
                    state["rows"].append({"k": "open", "id": cf, "views": ["v" + cf]})
                    return {"executed": True, "added": [{"targetType": "CombinedFragment", "targetId": cf},
                                                        {"targetType": "InteractionOperand", "targetId": op}]}
                elif t == "operand":
                    return {"executed": True, "added": [{"targetType": "InteractionOperand", "targetId": nid("op")}]}
                return {"executed": True, "added": []}
            if route == "/link":
                return {"link": nid("l")}
            return {}

        made = []
        out = d.build(compiled, call, lambda parent, type, name: made.append((parent, type, name)) or "m_off")
        self.assertEqual(made, [("reg", "Mode", "Offline")])
        self.assertEqual((out["uid"], out["scenario"]), ("U", "SC"))
        tools = [(q["tool"], q.get("pick"), q.get("after")) for r, b, q in calls if r == "/tool"]
        self.assertEqual(tools[0][:2], ("add.multiple.lifelines.for.an.existing.actor", "p_pax"))
        # the system's lifeline Capella adds is removed, then appended in the text's order
        self.assertLess(next(i for i, c in enumerate(calls) if c[0] == "/delete"),
                        next(i for i, c in enumerate(calls) if c[0] == "/tool"))
        msg = next(q for r, b, q in calls if r == "/tool" and q["tool"] == "functional.exchange")
        self.assertEqual((msg["source"], msg["target"], msg["pick"]),
                         ("vx" + out["refs"]["L_Pax"], "vx" + out["refs"]["L_IFE"], "fe_req"))
        inside = [q for r, b, q in calls if r == "/tool" and q["tool"] == "allocated.function"][1]
        self.assertEqual(inside["container"], "v" + out["refs"]["x1"])  # "IFE does" on the execution's view
        guards = [b for r, b, q in calls if r == "/scenarioCondition"]
        self.assertEqual([(g["which"], g["text"]) for g in guards], [("guard", "link up"), ("guard", "link lost")])
        mode_off = [q for r, b, q in calls if r == "/tool" and q["tool"] == "state.mode"][-1]
        self.assertEqual(mode_off["pick"], "m_off")  # the new mode, by its $ref

    def test_failure_reports_the_step(self):
        sc, rep = d.check(GOOD, demo())
        compiled = d.compile(sc, rep)

        def call(method, route, body=None, **q):
            if route == "/createDiagram":
                raise RuntimeError("boom")
            return {"link": None}

        with self.assertRaises(d.BuildError) as e:
            d.build(compiled, call, lambda *a: "m_off")
        self.assertIn("(scenario", str(e.exception))
        self.assertFalse(e.exception.results[-1]["ok"])


def _backend(base: str) -> bool:
    try:
        with urllib.request.urlopen(base + "/api/status", timeout=3) as r:
            return json.loads(r.read()).get("ok", False)
    except Exception:  # noqa: BLE001
        return False


BASE = os.environ.get("SCENARIO_DSL_BASE", "http://localhost:8711")


@unittest.skipUnless(_backend(BASE), f"no BenchWrap backend at {BASE}")
class RoundTrip(unittest.TestCase):
    """Every scenario of the open model: export -> parse -> validate resolves every name to the element the scenario
    uses, re-renders identically, and has the same events as the model's own outline."""

    def test_model_scenarios(self):
        m = d.HttpModel(BASE)
        uids = [x["uid"] for x in m.diagrams() if "cenario" in (x.get("kind") or "")]
        self.assertTrue(uids)
        for uid in uids:
            for pins in ("none", "auto"):
                with self.subTest(uid=uid, pins=pins):
                    r = d.round_trip(m, uid, pins)
                    self.assertTrue(r["identical"], r["text"])
                    self.assertEqual(r["diffs"], [])
                    self.assertEqual(r["errors"], [])
                    self.assertEqual(r["wrong"], [])

    def test_showcase_files_validate(self):
        m = d.HttpModel(BASE)
        for f in sorted(DOCS.glob("*.scn")):
            with self.subTest(file=f.name):
                sc, rep = d.check(f.read_text(encoding="utf-8"), m)
                self.assertTrue(rep.ok, rep.table())
                self.assertTrue(d.compile(sc, rep)["ok"], d.compile(sc, rep).get("errors"))


if __name__ == "__main__":
    unittest.main()
