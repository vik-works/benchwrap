# SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
#
# SPDX-License-Identifier: Apache-2.0

"""A functional chain (its description diagram, e.g. an LFCD) as an exchange scenario, in scenario text
(scenario_dsl.py), with what is wrong or missing in the chain itself. Deterministic: no language model; the assistant
explains the findings, asks what only the user knows, and proposes the text (propose_scenario), which is checked and
built like any other scenario.

    convert(puppet, chain, start=None, end=None) -> {"text", "findings", "check", ...}

The chain is read through the puppet: /tree (filters off) lists its involvements, control nodes and sequence links;
/object gives each one's references. As a graph: function involvements and control nodes are the nodes; exchange
involvements (function → function, with the exchange) and sequence links (with their guard) are the edges.

    function involvement            "<performer> does <function>", on the lifeline of the component performing it
    exchange involvement            a message between the two functions' lifelines, carrying the exchange
    sequence link                   order only (no message)
    AND split ... AND join          par, one branch per outgoing link
    OR split ... OR join            alt, the links' guards as the branches' guards
    ITERATE (a cycle through it,    loop, with the guard of the link into the loop
    or an IT ... IT pair)

Splits are matched with their joins by post-dominance (the first node every branch passes). What cannot be nested
(a split without a join, links crossing branches, a function no component performs) is a finding with the elements
and a suggestion; the text then still covers the rest, with a comment where something was left out.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Callable

from benchwrap import scenario_dsl as dsl

Puppet = Callable[..., Any]

INV_FUNCTION = "FunctionalChainInvolvementFunction"
INV_LINK = "FunctionalChainInvolvementLink"
CONTROL = "ControlNode"
SEQ_LINK = "SequenceLink"
CHAIN_REF = "FunctionalChainReference"
CHAINS = ("FunctionalChain", "OperationalProcess")
ALLOCATING = ("allocatingLogicalComponents", "allocatingPhysicalComponents", "allocatingSystemComponents",
              "allocationBlocks", "allocatorEntities")
OPERATOR = {"AND": "par", "OR": "alt", "ITERATE": "loop"}
MAX_NODES = 400


@dataclass
class Edge:
    id: str
    src: str
    dst: str
    kind: str  # exchange | sequence
    exchange: dict | None = None  # {"id", "name"}
    guard: str | None = None
    back: bool = False


@dataclass
class Node:
    id: str
    kind: str  # function | AND | OR | ITERATE
    function: dict | None = None  # {"id", "name"}
    out: list[Edge] = field(default_factory=list)
    inc: list[Edge] = field(default_factory=list)


@dataclass
class Finding:
    check: str
    severity: str  # error: the scenario cannot say it faithfully; warning: the chain should be fixed; info
    elements: list[dict]
    suggestion: str = ""

    def as_dict(self) -> dict:
        return {"check": self.check, "severity": self.severity,
                "elements": [e.get("name") or e.get("id") for e in self.elements],
                **({"suggestion": self.suggestion} if self.suggestion else {})}


class Chain:
    """The chain read from the model, as a graph."""

    def __init__(self, puppet: Puppet, chain: str):
        self.puppet = puppet
        self.model = dsl.PuppetModel(puppet)
        c = self.obj(chain)
        if not c or c.get("type") not in CHAINS:  # a description diagram's uid: its chain
            d = next((x for x in self._diagrams() if x.get("uid") == chain), None)
            c = self.obj(d.get("targetId")) if d else None
        if not c or c.get("type") not in CHAINS:
            raise ValueError("give a functional chain's id (or its description diagram's uid)")
        self.chain = c
        path = c.get("path") or []
        self.layer = next((dsl.LAYER_OF[p.get("type")] for p in path if p.get("type") in dsl.LAYER_OF), None)
        if self.layer is None:
            raise ValueError("the chain is in no Arcadia layer")
        self.nodes: dict[str, Node] = {}
        self.edges: list[Edge] = []
        self.findings: list[Finding] = []
        self.refs: list[dict] = []  # involvements of other chains (not followed)
        self._read()

    # --------------------------------------------------------------------------------------------- reading

    def obj(self, id: str | None) -> dict | None:
        try:
            return self.model.obj(id)
        except Exception:  # noqa: BLE001 - a dangling reference: reported where it matters
            return None

    def _diagrams(self) -> list[dict]:
        try:
            return self.puppet("GET", "/diagrams")
        except Exception:  # noqa: BLE001
            return []

    def _children(self, id: str) -> list[dict]:
        out: list[dict] = []
        while True:
            r = self.puppet("GET", "/tree", id=id, filters="", limit=200, offset=len(out))
            items = r.get("items") or []
            out += items
            if not items or len(out) >= (r.get("total") or 0) or len(out) > MAX_NODES * 3:
                return out

    def _read(self) -> None:
        for it in self._children(self.chain["id"]):
            t = it.get("type")
            if t not in (INV_FUNCTION, INV_LINK, CONTROL, SEQ_LINK, CHAIN_REF):
                continue
            o = self.obj(it["id"]) or {}
            if t == INV_FUNCTION:
                fn = _first(o, "involved")
                self.nodes[it["id"]] = Node(it["id"], "function", fn and {"id": fn["id"], "name": fn.get("name")})
            elif t == CONTROL:
                kind = str(dsl._attr(o, "kind") or "").upper()
                self.nodes[it["id"]] = Node(it["id"], kind if kind in OPERATOR else "OR")
            elif t == INV_LINK:
                ex, s, d = _first(o, "involved"), _first(o, "source"), _first(o, "target")
                if s and d:
                    self.edges.append(Edge(it["id"], s["id"], d["id"], "exchange",
                                           ex and {"id": ex["id"], "name": ex.get("name")}))
            elif t == SEQ_LINK:
                s, d = _first(o, "source"), _first(o, "target")
                if s and d:
                    self.edges.append(Edge(it["id"], s["id"], d["id"], "sequence",
                                           guard=self._guard(_first(o, "condition"))))
            else:
                self.refs.append({"id": it["id"], "name": it.get("name")})
        for e in self.edges:
            if e.src in self.nodes and e.dst in self.nodes:
                self.nodes[e.src].out.append(e)
                self.nodes[e.dst].inc.append(e)

    def _guard(self, c: dict | None) -> str | None:
        """A sequence link's condition (a Constraint): its specification's text, else its name."""
        if not c:
            return None
        o = self.obj(c["id"]) or {}
        for name in ("specification", "body", "bodies", "expression"):
            v = _text(dsl._attr(o, name))
            if v:
                return v
        for ch in self._children(c["id"]) if o else []:  # its OpaqueExpression: bodies
            co = self.obj(ch["id"]) or {}
            for name in ("bodies", "body"):
                v = _text(dsl._attr(co, name))
                if v:
                    return v
        return _text(o.get("name") or c.get("name"))

    # ------------------------------------------------------------------------------------- the model around

    def performers(self, fn: dict) -> list[dict]:
        o = self.obj(fn["id"]) or {}
        seen, out = set(), []
        for name in ALLOCATING:
            for t in dsl._refs(o, name):
                if t["id"] not in seen:
                    seen.add(t["id"])
                    out.append(t)
        comps = [t for t in out if (self.obj(t["id"]) or {}).get("type") in (
            "LogicalComponent", "PhysicalComponent", "SystemComponent", "Entity")]
        return comps or out

    def is_actor(self, comp: dict) -> bool:
        return str(dsl._attr(self.obj(comp["id"]), "actor")).lower() == "true"

    def exchanges_between(self, f1: dict, f2: dict) -> list[dict]:
        """The functional exchanges in the model from function f1 to function f2."""
        out = []
        for ex in dsl._refs(self.obj(f1["id"]), "outgoing"):
            port = _first(self.obj(ex["id"]), "targetFunctionInputPort") or _first(self.obj(ex["id"]), "target")
            owner = ((self.obj(port["id"]) or {}).get("path") or [{}])[-2:-1] if port else []
            if owner and owner[0].get("id") == f2["id"]:
                out.append({"id": ex["id"], "name": ex.get("name")})
        return out

    def capabilities(self) -> list[dict]:
        for name in ("involvingCapabilityRealizations", "involvingCapabilities", "involvingOperationalCapabilities"):
            caps = dsl._refs(self.chain, name)
            if caps:
                return caps
        owner = (self.chain.get("path") or [{}])[-2:-1]  # owned by a capability without being involved in it
        return [o for o in owner if o.get("type") in ("Capability", "CapabilityRealization", "OperationalCapability")]


# ------------------------------------------------------------------------------------------------ structure


class Writer:
    """The chain's graph as nested scenario text, plus the findings on the way."""

    def __init__(self, ch: Chain, start: str | None, end: str | None):
        self.ch = ch
        self.nodes = ch.nodes
        self.find = ch.findings
        self.lines: list[str] = []
        self.pins: list[str | None] = []  # per line: the element it names (pinned when its name is ambiguous)
        self.lifelines: dict[str, dict] = {}  # component id -> {"alias", "role", "name"}
        self.performer: dict[str, dict | None] = {}  # function id -> component
        self.visited: set[str] = set()
        self.joins: set[str] = set()
        self.entries = self._entries(start, end)
        self.pending: dict[str, list[Edge]] = {}  # function involvement -> exchanges written right before it
        self._alongside()
        self._back_edges()
        self.pdom = self._post_dominators()

    # ---- the part of the chain to write

    def _involvements_of(self, ref: str) -> list[str]:
        if ref in self.nodes:
            return [ref]
        return [n.id for n in self.nodes.values() if n.function and n.function["id"] == ref]

    def _entries(self, start: str | None, end: str | None) -> list[str]:
        nodes = self.nodes
        if start or end:
            s = self._involvements_of(start) if start else []
            t = self._involvements_of(end) if end else []
            if start and not s:
                raise ValueError("the start is not on this chain (give a function of it, or its involvement)")
            if end and not t:
                raise ValueError("the end is not on this chain (give a function of it, or its involvement)")
            fwd = _reach(nodes, s or [n for n in nodes if not nodes[n].inc] or list(nodes)[:1], "out")
            bwd = _reach(nodes, t, "inc") if t else set(nodes)
            keep = fwd & bwd
            if not keep:
                raise ValueError("no path on this chain leads from the start to the end")
            for nid in list(nodes):
                if nid not in keep:
                    del nodes[nid]
            for n in nodes.values():
                n.out = [e for e in n.out if e.dst in keep]
                n.inc = [e for e in n.inc if e.src in keep]
            return [x for x in s if x in keep] or [n for n in nodes if not nodes[n].inc][:1]
        # Capella's "first involvements" ignore sequence links: the starts are what nothing leads to
        first = [t["id"] for t in dsl._refs(self.ch.chain, "firstFunctionalChainInvolvements")]
        roots = [n for n in nodes if not nodes[n].inc]
        entries = [x for x in first if x in roots] + [r for r in roots if r not in first]
        if not entries and nodes:
            entries = [next(iter(nodes))]
        return entries

    def _alongside(self) -> None:
        """An exchange A -> B with another way from A to B (sequence links through AND/OR nodes, other functions):
        data next to the control flow. It does not shape the scenario; its message is written right before B."""
        for e in [e for e in self.ch.edges if e.kind == "exchange" and e.src in self.nodes and e.dst in self.nodes]:
            if self._other_way(e):
                self.nodes[e.src].out.remove(e)
                self.nodes[e.dst].inc.remove(e)
                self.pending.setdefault(e.dst, []).append(e)

    def _other_way(self, skip: Edge) -> bool:
        seen, todo = {skip.src}, [skip.src]
        while todo:
            n = todo.pop()
            for e in self.nodes[n].out:
                if e is skip or e.dst in seen:
                    continue
                if e.dst == skip.dst:
                    return True
                seen.add(e.dst)
                todo.append(e.dst)
        return False

    def _back_edges(self) -> None:
        """Edges closing a cycle (DFS from the entries): loops."""
        state: dict[str, int] = {}

        def dfs(n: str) -> None:
            state[n] = 1
            for e in self.nodes[n].out:
                if state.get(e.dst) == 1:
                    e.back = True
                elif e.dst not in state:
                    dfs(e.dst)
            state[n] = 2

        for s in self.entries + list(self.nodes):
            if s not in state:
                dfs(s)

    def _fwd(self, n: str) -> list[Edge]:
        return [e for e in self.nodes[n].out if not e.back]

    def _post_dominators(self) -> dict[str, set[str]]:
        exit_ = "#exit"
        succ = {n: [e.dst for e in self._fwd(n)] or [exit_] for n in self.nodes}
        allnodes = set(self.nodes) | {exit_}
        pdom = {n: set(allnodes) for n in self.nodes}
        pdom[exit_] = {exit_}
        changed = True
        while changed:
            changed = False
            for n in self.nodes:
                new = {n} | set.intersection(*(pdom[s] for s in succ[n]))
                if new != pdom[n]:
                    pdom[n], changed = new, True
        return pdom

    def _ipdom(self, n: str) -> str | None:
        strict = self.pdom[n] - {n, "#exit"}
        return max(strict, key=lambda x: len(self.pdom[x]), default=None)

    # ---- lifelines

    def lifeline(self, fn: dict | None) -> str | None:
        if not fn:
            return None
        if fn["id"] not in self.performer:
            ps = self.ch.performers(fn)
            self.performer[fn["id"]] = ps[0] if ps else None
            subs = dsl._refs(self.ch.obj(fn["id"]), "subFunctions")
            if not ps and subs:
                self.find.append(Finding("parent function on the chain", "error", [fn],
                                         f"“{fn['name']}” is broken down into sub-functions, which do the work: "
                                         "involve the sub-function meant here instead (e.g. "
                                         + ", ".join(f"“{s.get('name')}”" for s in subs[:3]) + ")"))
            elif not ps:
                self.find.append(Finding("function performed by no component", "error", [fn],
                                         f"allocate “{fn['name']}” to the component (or actor) that performs it"
                                         + self._near(fn)))
            elif len(ps) > 1:
                self.find.append(Finding("function performed by several components", "warning", [fn, *ps],
                                         f"the scenario uses “{ps[0].get('name')}”; say which one performs it here"))
        comp = self.performer[fn["id"]]
        if not comp:
            return None
        if comp["id"] not in self.lifelines:
            role = "actor" if self.ch.is_actor(comp) else ("system" if self.ch.layer == "SA" else "component")
            if self.ch.layer == "OA":
                role = "actor" if role == "actor" else "entity"
            self.lifelines[comp["id"]] = {"alias": self._alias(comp.get("name") or "L"), "role": role,
                                          "name": comp.get("name")}
        return self.lifelines[comp["id"]]["alias"]

    def _near(self, fn: dict) -> str:
        """Components performing the functions next to fn on the chain: likely candidates."""
        near: list[str] = []
        for n in self.nodes.values():
            if n.function and n.function["id"] == fn["id"]:
                for e in n.out + n.inc:
                    other = self.nodes.get(e.dst if e.src == n.id else e.src)
                    if other and other.function:
                        for p in self.ch.performers(other.function):
                            if p.get("name") and p["name"] not in near:
                                near.append(p["name"])
        return f" (its neighbours on the chain are performed by {', '.join('“' + x + '”' for x in near[:4])})" \
            if near else ""

    def _alias(self, name: str) -> str:
        base = "".join(w[:1].upper() + w[1:] for w in re.findall(r"[A-Za-z0-9]+", name))[:24] or "L"
        if base[0].isdigit():
            base = "L" + base
        alias, k = base, 2
        used = {v["alias"] for v in self.lifelines.values()}
        while alias in used:
            alias, k = f"{base}{k}", k + 1
        return alias

    # ---- writing

    def say(self, depth: int, line: str, pin: str | None = None) -> None:
        self.lines.append("  " * depth + line)
        self.pins.append(pin)

    def function(self, n: Node, depth: int) -> None:
        for e in self.pending.pop(n.id, []):  # the data that arrives alongside the control flow
            self.edge(e, depth)
        a = self.lifeline(n.function)
        if not n.function:
            self.say(depth, "# a function involvement without a function (skipped)")
        elif a:
            self.say(depth, f'{a} does {_q(n.function["name"])}', n.function["id"])
        else:
            self.say(depth, f'# {_q(n.function["name"])}: performed by no component (left out)')

    def edge(self, e: Edge, depth: int) -> None:
        if e.kind != "exchange":
            return
        s, d = self.nodes[e.src], self.nodes[e.dst]
        a, b = self.lifeline(s.function), self.lifeline(d.function)
        name = (e.exchange or {}).get("name")
        if not name:
            self.say(depth, "# an exchange involvement without an exchange (left out)")
        elif a and b:
            self.say(depth, f"{a} -> {b} : {_q(name)}", (e.exchange or {}).get("id"))
        else:
            self.say(depth, f"# {_q(name)}: left out (a function at its ends is performed by no component)")

    def walk(self, n: str | None, stop: str | None, depth: int) -> None:
        """Writes from node n up to (not including) stop."""
        while n is not None and n != stop:
            node = self.nodes[n]
            if n in self.visited:
                if node.function:
                    self.say(depth, f'# {_q(node.function["name"])} again: already above (links cross branches)')
                    self.find.append(Finding("links crossing branches", "warning", [node.function],
                                             "a branch leads into another branch's function; let the branches meet "
                                             "in a join (AND/OR) instead"))
                return
            self.visited.add(n)
            loop_back = [e for e in node.inc if e.back]
            if loop_back:
                n = self.loop(node, loop_back, stop, depth)
                continue
            if node.function:
                self.function(node, depth)
            elif node.kind == "ITERATE":
                n = self.iterate_pair(node, stop, depth)
                continue
            outs = self._fwd(n)
            if not outs:
                for e in node.out:  # an exchange closing a cycle elsewhere
                    self.edge(e, depth)
                return
            if len(outs) == 1:
                self.edge(outs[0], depth)
                n = outs[0].dst
                continue
            n = self.split(node, outs, stop, depth)

    def split(self, node: Node, outs: list[Edge], stop: str | None, depth: int) -> str | None:
        join = self._ipdom(node.id)
        if stop is not None and stop in self.pdom[node.id] and stop != join and (join is None or join in self.pdom[stop]):
            join = stop  # the enclosing branch ends before the branches meet
        jnode = self.nodes.get(join) if join else None
        if node.kind in ("AND", "OR"):
            op = OPERATOR[node.kind]
            if not jnode or jnode.kind != node.kind:
                self.find.append(Finding(f"{node.kind} split without a matching {node.kind} join", "error",
                                         self._branch_heads(outs),
                                         (f"its branches meet at “{_label(jnode)}”, not at an {node.kind} join: "
                                          f"put an {node.kind} join there" if jnode else
                                          f"its branches never meet again: add an {node.kind} join where they end, "
                                          "or end the chain in each branch on purpose")))
            if node.kind == "OR":
                missing = [e for e in outs if not e.guard]
                if missing:
                    self.find.append(Finding("OR branch without a guard", "warning",
                                             self._branch_heads(missing),
                                             "say when each branch applies (the sequence link's condition)"))
            if jnode and jnode.kind == node.kind:
                self.joins.add(jnode.id)
        else:  # a function with several outgoing links: written one after the other
            op = None
            self.find.append(Finding("several links leave one function without an AND/OR node", "info",
                                     [node.function or {"id": node.id}],
                                     "written one after the other; an AND (in parallel) or OR (alternatives) node "
                                     "would say which is meant"))
        if op:
            for k, e in enumerate(outs):
                word = op if k == 0 else ("and" if op == "par" else "else")
                g = f" {_q(e.guard)}" if e.guard else ""
                self.say(depth, f"{word}{g}")
                self.edge(e, depth + 1)
                self.walk(e.dst, join, depth + 1)
            self.say(depth, "end")
        else:
            for e in outs:
                self.edge(e, depth)
                self.walk(e.dst, join, depth)
        if jnode and jnode.function is None:  # the join itself writes nothing; go on after it
            self.visited.add(jnode.id)
            nxt = self._fwd(jnode.id)
            if len(nxt) > 1:
                return self.split(jnode, nxt, stop, depth)
            for e in nxt:
                self.edge(e, depth)
            return nxt[0].dst if nxt else None
        return join

    def loop(self, head: Node, back: list[Edge], stop: str | None, depth: int) -> str | None:
        """A cycle: loop over the body (the part that leads back to head), then go on with head's other links."""
        body_nodes = _reach(self.nodes, [e.src for e in back], "inc", within=None, stop_at=head.id)
        into = [e for e in self._fwd(head.id) if e.dst in body_nodes]
        exits = [e for e in self._fwd(head.id) if e.dst not in body_nodes]
        guard = next((e.guard for e in into + back if e.guard), None)
        if head.kind != "ITERATE":
            self.find.append(Finding("cycle without an ITERATE node", "warning",
                                     [head.function or {"id": head.id}],
                                     "a chain loops through an ITERATE node (IT) with its condition; written as a loop"))
        elif not guard:
            self.find.append(Finding("ITERATE without a condition", "warning", self._branch_heads(into) or [{"id": head.id}],
                                     "say when the loop repeats (the condition of the sequence link into it)"))
        if not exits and head.kind == "ITERATE":
            self.find.append(Finding("ITERATE without an exit", "warning", [{"id": head.id, "name": "IT node"}],
                                     "add the link that leaves the loop when its condition no longer holds"))
        self.say(depth, f"loop{' ' + _q(guard) if guard else ''}")
        if head.function:
            self.function(head, depth + 1)
        for k, e in enumerate(into):
            self.edge(e, depth + 1)
            self.walk(e.dst, head.id, depth + 1)
        for e in back:
            self.edge(e, depth + 1)
        self.say(depth, "end")
        for e in exits[1:]:
            self.find.append(Finding("several links leave a loop", "info", self._branch_heads([e]),
                                     "written one after the other"))
        for e in exits[:-1]:
            self.edge(e, depth)
            self.walk(e.dst, stop, depth)
        if exits:
            self.edge(exits[-1], depth)
            return exits[-1].dst
        return None

    def iterate_pair(self, node: Node, stop: str | None, depth: int) -> str | None:
        """An ITERATE node opening a loop that a later ITERATE node closes (no cycle drawn)."""
        outs = self._fwd(node.id)
        close = next((x for x in sorted(self.pdom[node.id] - {node.id, "#exit"}, key=lambda x: -len(self.pdom[x]))
                      if self.nodes[x].kind == "ITERATE"), None)
        guard = next((e.guard for e in outs if e.guard), None)
        if close is None:
            self.find.append(Finding("ITERATE without its end", "warning", [{"id": node.id, "name": "IT node"}],
                                     "close the loop: a link back to the IT node, or a closing IT node"))
        if not guard:
            self.find.append(Finding("ITERATE without a condition", "warning", self._branch_heads(outs) or
                                     [{"id": node.id, "name": "IT node"}],
                                     "say when the loop repeats (the condition of the sequence link into it)"))
        self.say(depth, f"loop{' ' + _q(guard) if guard else ''}")
        for e in outs:
            self.edge(e, depth + 1)
            self.walk(e.dst, close or stop, depth + 1)
        self.say(depth, "end")
        if close is None:
            return None
        self.visited.add(close)
        nxt = self._fwd(close)
        for e in nxt[:1]:
            self.edge(e, depth)
        return nxt[0].dst if nxt else None

    def _branch_heads(self, edges: list[Edge]) -> list[dict]:
        out = []
        for e in edges:
            d = self.nodes.get(e.dst)
            out.append(d.function if d and d.function else {"id": e.dst, "name": _label(d)})
        return out

    # ---- whole-chain checks

    def checks(self) -> None:
        nodes = self.nodes
        name = self.ch.chain.get("name") or ""
        if not nodes:
            self.find.append(Finding("empty chain", "error", [self.ch.chain],
                                     "involve the functions and exchanges it goes through first"))
            return
        if re.search(r"not\s*done|todo|tbd|wip", name, re.I):
            self.find.append(Finding("chain marked as unfinished", "warning", [self.ch.chain],
                                     f"its name says so (“{name}”): check it is complete"))
        for n in nodes.values():
            if n.function and not n.out and not n.inc and len(nodes) > 1:
                self.find.append(Finding("function connected to nothing on the chain", "error", [n.function],
                                         "connect it with an exchange (or a sequence link), or take it off the chain"))
        parts = [p for p in _parts(nodes) if len(p) > 1 or len(nodes) == 1
                 or any(nodes[x].out or nodes[x].inc for x in p)]  # lone functions: reported above
        if len(parts) > 1:
            heads = []
            for p in parts:
                firsts = [x for x in p if not any(e.src in p for e in nodes[x].inc)] or list(p)[:1]
                heads.append(nodes[firsts[0]])
            sugg = self._bridges(parts)
            self.find.append(Finding("chain falls apart", "error",
                                     [h.function or {"id": h.id, "name": _label(h)} for h in heads],
                                     f"{len(parts)} unconnected parts" + (f"; {sugg}" if sugg else
                                                                           ": connect them with an exchange or a "
                                                                           "sequence link")))
        elif len(starts := [x for x in self.entries if nodes[x].out or nodes[x].inc]) > 1:
            self.find.append(Finding("several starts", "warning",
                                     [nodes[x].function or {"id": x, "name": _label(nodes[x])} for x in starts],
                                     "a chain has one start; the scenario writes them one after the other"))
        unallocated: dict[str, dict] = {}
        for e in self.ch.edges:
            if e.kind == "sequence" and e.src in nodes and e.dst in nodes:
                s, d = nodes[e.src], nodes[e.dst]
                if s.function and d.function:
                    exs = self.ch.exchanges_between(s.function, d.function)
                    if exs:
                        self.find.append(Finding("sequence link where an exchange exists", "warning",
                                                 [s.function, d.function],
                                                 f"involve the exchange “{exs[0]['name']}” instead: the scenario "
                                                 "then shows the message"))
                    if e.guard:
                        self.find.append(Finding("guard on a link between two functions", "info",
                                                 [s.function, d.function],
                                                 "a guard belongs on a link out of an OR or IT node; ignored here"))
            if e.kind == "exchange" and e.exchange and self.ch.layer in ("LA", "PA") and e.src in nodes:
                if not dsl._refs(self.ch.obj(e.exchange["id"]), "allocatingComponentExchanges"):
                    unallocated.setdefault(e.exchange["id"], e.exchange)
        if unallocated:
            self.find.append(Finding("exchanges not allocated to a component exchange", "info",
                                     list(unallocated.values()),
                                     "allocate each to the component exchange that carries it between the two "
                                     "components; the scenario's messages then have a carrier"))
        for n in nodes.values():
            if n.kind in ("AND", "OR") and len([e for e in n.inc if not e.back]) > 1 and n.id not in self.joins:
                self.find.append(Finding(f"{n.kind} join without a matching split", "warning",
                                         [{"id": n.id, "name": f"{n.kind} node"}],
                                         f"the branches it joins do not start at one {n.kind} split"))
        seen: dict[str, int] = {}
        for n in nodes.values():
            if n.function:
                seen[n.function["id"]] = seen.get(n.function["id"], 0) + 1
        twice = [n.function for n in nodes.values() if n.function and seen[n.function["id"]] > 1]
        if twice and not any(e.back for e in self.ch.edges):
            self.find.append(Finding("function involved twice", "info", list({f["id"]: f for f in twice}.values()),
                                     "on purpose (it runs twice), or a copy to remove"))
        if self.ch.refs:
            self.find.append(Finding("involves another chain", "info", self.ch.refs,
                                     "the other chain is not followed; a 'ref' to its own scenario can stand for it"))

    def _bridges(self, parts: list[set[str]]) -> str:
        """Exchanges in the model that would connect the parts: from a part's last function to another's first."""
        nodes = self.nodes
        lasts = [[nodes[x].function for x in p if nodes[x].function and not any(e.dst in p for e in nodes[x].out)]
                 for p in parts]
        firsts = [[nodes[x].function for x in p if nodes[x].function and not any(e.src in p for e in nodes[x].inc)]
                  for p in parts]
        out = []
        for i, ls in enumerate(lasts):
            for j, fs in enumerate(firsts):
                if i == j:
                    continue
                for a in ls[:3]:
                    for b in fs[:3]:
                        for ex in self.ch.exchanges_between(a, b)[:1]:
                            out.append(f"the exchange “{ex['name']}” connects “{a['name']}” to “{b['name']}”")
        return "; ".join(out[:3])


# ------------------------------------------------------------------------------------------------ the result


def convert(puppet: Puppet, chain: str, start: str | None = None, end: str | None = None,
            check: bool = True) -> dict:
    """The chain (or the part from start to end: functions of it, or their involvements) as scenario text, with the
    findings about the chain. check: the text resolved against the model (scenario_dsl.check), names pinned where
    they are ambiguous."""
    ch = Chain(puppet, chain)
    if len(ch.nodes) > MAX_NODES:
        raise ValueError(f"the chain is too big ({len(ch.nodes)} steps; at most {MAX_NODES})")
    w = Writer(ch, start, end)
    for s in w.entries:
        w.walk(s, None, 0)
    for n in list(w.nodes):  # what no walk from a start reached (another part of the chain)
        if n not in w.visited and not any(e.src in w.nodes for e in w.nodes[n].inc if not e.back):
            w.walk(n, None, 0)
    w.checks()
    caps = ch.capabilities()
    if not caps:
        ch.findings.append(Finding("chain in no capability", "warning", [ch.chain],
                                   "a scenario lives in a capability"
                                   + (" (realization)" if ch.layer in ("LA", "PA") else "")
                                   + ": involve the chain in the one it belongs to"))
    part = " (part)" if start or end else ""
    head = [f'scenario {_q("[ES] " + (ch.chain.get("name") or "chain") + part)} ES',
            f'capability {_q(caps[0].get("name"))} at {ch.layer}' if caps else
            f"# capability: the chain is in none (write: capability \"<name>\" at {ch.layer})",
            f'# from the functional chain {_q(ch.chain.get("name"))}']
    lls = [f'lifeline {v["alias"]} : {v["role"]} {_q(v["name"])}' for v in w.lifelines.values()]
    lines = head + [""] + lls + [""] + w.lines
    pins = [None] * (len(head) + 1) + list(w.lifelines) + [None] + w.pins
    text = "\n".join(lines) + "\n"
    out: dict[str, Any] = {
        "chain": ch.chain.get("name"), "layer": ch.layer,
        "capability": caps[0].get("name") if caps else None,
        "other_capabilities": [c.get("name") for c in caps[1:5]],
        "counts": {"functions": sum(1 for n in w.nodes.values() if n.function),
                   "exchanges": sum(1 for e in ch.edges if e.kind == "exchange" and e.src in w.nodes),
                   "control_nodes": sum(1 for n in w.nodes.values() if not n.function),
                   "sequence_links": sum(1 for e in ch.edges if e.kind == "sequence" and e.src in w.nodes)},
        "findings": _dedupe(ch.findings),
        "text": text,
    }
    if check and caps:
        out["text"], out["check"] = _checked(puppet, lines, pins)
    out["_ids"] = {k: v for k, v in _ids(ch, w).items() if k}
    return out


def _checked(puppet: Puppet, lines: list[str], pins: list[str | None]) -> tuple[str, dict]:
    """The text resolved against the model; a name it finds ambiguous is pinned (@id) to the element the chain
    means, and checked again."""
    model = dsl.PuppetModel(puppet)
    for attempt in range(2):
        text = "\n".join(lines) + "\n"
        try:
            sc, rep = dsl.check(text, model)
        except Exception as e:  # noqa: BLE001
            return text, {"ok": False, "errors": [str(e)[:300]]}
        ambiguous = [i for i in rep.errors if "pin one with @" in (i.detail or "") or "ambiguous" in (i.detail or "")]
        if attempt or not ambiguous:
            break
        for i in ambiguous:
            k = i.line - 1
            if 0 <= k < len(lines) and pins[k] and "@" not in lines[k]:
                lines[k] = lines[k] + f" @{pins[k]}"
    errs = [str(dsl.Diagnostic(i.line, f"{i.what} {i.text}: {i.detail}".strip())) for i in rep.errors]
    creates = [f"{i.what} {i.text}" for i in rep.items if i.status == "create" and i.what != "scenario"]
    return text, {"ok": rep.ok, "errors": errs[:15], "to_create": creates[:15]}


def _ids(ch: Chain, w: Writer) -> dict[str, str]:
    out = {ch.chain.get("name"): ch.chain["id"]}
    for n in w.nodes.values():
        if n.function:
            out[n.function.get("name")] = n.function["id"]
    for e in ch.edges:
        if e.exchange:
            out[e.exchange.get("name")] = e.exchange["id"]
    for cid, ll in w.lifelines.items():
        out[ll["name"]] = cid
    return out


def _dedupe(fs: list[Finding]) -> list[dict]:
    seen, out = set(), []
    order = {"error": 0, "warning": 1, "info": 2}
    for f in sorted(fs, key=lambda f: order.get(f.severity, 3)):
        d = f.as_dict()
        key = (d["check"], tuple(d["elements"]))
        if key not in seen:
            seen.add(key)
            out.append(d)
    return out


def _first(o: dict | None, name: str) -> dict | None:
    t = dsl._refs(o, name)
    return t[0] if t else None


def _reach(nodes: dict[str, Node], start: list[str], direction: str, within: set[str] | None = None,
           stop_at: str | None = None) -> set[str]:
    seen: set[str] = set()
    todo = [s for s in start if s in nodes]
    while todo:
        n = todo.pop()
        if n in seen:
            continue
        seen.add(n)
        if n == stop_at:
            continue
        for e in getattr(nodes[n], direction):
            nxt = e.dst if direction == "out" else e.src
            if nxt in nodes and (within is None or nxt in within):
                todo.append(nxt)
    if stop_at:
        seen.discard(stop_at)
    return seen


def _parts(nodes: dict[str, Node]) -> list[set[str]]:
    left, parts = set(nodes), []
    while left:
        p: set[str] = set()
        todo = [next(iter(left))]
        while todo:
            n = todo.pop()
            if n in p:
                continue
            p.add(n)
            todo += [e.dst for e in nodes[n].out if e.dst in nodes] + [e.src for e in nodes[n].inc if e.src in nodes]
        parts.append(p)
        left -= p
    return parts


def _label(n: Node | None) -> str:
    if n is None:
        return "?"
    return n.function["name"] if n.function else f"{n.kind} node"


def _text(v: Any) -> str | None:
    """An attribute's text: a list (bodies) joined, "[]" and blanks as nothing."""
    if isinstance(v, (list, tuple)):
        v = " ".join(str(x) for x in v if x)
    elif isinstance(v, str) and v.strip().startswith("[") and v.strip().endswith("]"):
        import ast
        try:
            lv = ast.literal_eval(v.strip())
            v = " ".join(str(x) for x in lv if x) if isinstance(lv, (list, tuple)) else v
        except (ValueError, SyntaxError):
            v = v.strip()[1:-1]
    s = _clean(v) if v else ""
    return s or None


def _clean(v: Any) -> str:
    s = re.sub(r"<[^>]+>", " ", str(v))
    return re.sub(r"\s+", " ", s).strip()[:120]


def _q(s: Any) -> str:
    return '"' + str(s or "").replace('"', "'") + '"'
