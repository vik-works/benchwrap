# SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
#
# SPDX-License-Identifier: Apache-2.0

"""Scenario text: a compact, line-oriented language for Capella scenarios (sequence diagrams).

A language model reads existing scenarios as this text and proposes new ones in it; a deterministic pipeline does
the rest, with no language model involved:

    parse(text)            -> Scenario (AST) + diagnostics with line numbers
    events(ast)            -> the time-ordered event list (the shape of the puppet's /scenario rows)
    validate(ast, model)   -> Report: every name resolved against the model (resolved / to create / error)
    compile(ast, report)   -> ordered steps on existing puppet operations (Capella's own scenario tools)
    build(steps, call)     -> runs them: a new scenario with its diagram (backend: POST /api/scenario/build)
    verify(model, uid, t)  -> the built scenario exported again and compared with the text
    export(outline, ...)   -> the text of an existing scenario (puppet /scenario JSON), names pinned where ambiguous

Names resolve to model elements; a name that resolves to nothing becomes an explicit "to create" item, never an
invented element. The language is specified in core/docs/scenario-dsl.md. Standard library only.
"""

from __future__ import annotations

import json
import re
import urllib.parse
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

# ------------------------------------------------------------------------------------------------ vocabulary

#: DSL kind -> Capella ScenarioKind
KINDS = {"ES": "DATA_FLOW", "FS": "FUNCTIONAL", "IS": "INTERFACE", "OES": "INTERACTION", "OAS": "FUNCTIONAL"}
LAYERS = {"OA": "OperationalAnalysis", "SA": "SystemAnalysis", "LA": "LogicalArchitecture",
          "PA": "PhysicalArchitecture"}
LAYER_OF = {v: k for k, v in LAYERS.items()}
LAYER_NAME = {"OA": "Operational Analysis", "SA": "System Analysis", "LA": "Logical Architecture",
              "PA": "Physical Architecture"}
#: which lifeline roles each kind of scenario has
ROLES = {"ES": ("actor", "system", "component"), "IS": ("actor", "system", "component"), "FS": ("function",),
         "OES": ("entity", "actor", "role"), "OAS": ("activity",)}
KIND_LAYERS = {"ES": ("SA", "LA", "PA"), "IS": ("SA", "LA", "PA"), "FS": ("SA", "LA", "PA"), "OES": ("OA",),
               "OAS": ("OA",)}
OPERATORS = ("alt", "opt", "loop", "par", "critical", "neg", "assert", "strict", "seq", "ignore", "consider", "unset")
ARROWS = {"->": "async", "=>": "call", "-->": "reply", "->+": "create", "->x": "delete", "->>": "timer"}
ARROW_OF = {v: k for k, v in ARROWS.items()}
#: message kinds that open an execution on the receiver (Capella's tools create one)
OPENS = ("async", "call", "create", "timer")
STATE_WORDS = ("does", "state", "mode")
KEYWORDS = {"scenario", "capability", "pre", "post", "lifeline", "end", "else", "and", "ref", "start", "over", "via",
            "carrying", "at", "function", *OPERATORS, *STATE_WORDS}

# metaclasses per layer
COMPONENT = {"SA": "SystemComponent", "LA": "LogicalComponent", "PA": "PhysicalComponent", "OA": "Entity"}
FUNCTION = {"SA": "SystemFunction", "LA": "LogicalFunction", "PA": "PhysicalFunction", "OA": "OperationalActivity"}
CAPABILITY = {"SA": "Capability", "LA": "CapabilityRealization", "PA": "CapabilityRealization",
              "OA": "OperationalCapability"}
CAPABILITY_PKG = {"SA": "CapabilityPkg", "LA": "CapabilityRealizationPkg", "PA": "CapabilityRealizationPkg",
                  "OA": "OperationalCapabilityPkg"}
COMPONENT_PKG = {"SA": "SystemComponentPkg", "LA": "LogicalComponentPkg", "PA": "PhysicalComponentPkg",
                 "OA": "EntityPkg"}
# "Add Capella Element" labels (the agent's plan check confirms them against Capella's own menu before anyone approves)
LABEL_CAPABILITY = {"SA": "Capability", "LA": "Capability Realization", "PA": "Capability Realization",
                    "OA": "Operational Capability"}
LABEL_ACTOR = {"SA": "System Actor", "LA": "Logical Actor", "PA": "Physical Actor", "OA": "Operational Actor"}
LABEL_COMPONENT = {"LA": "Logical Component", "PA": "Physical Component", "OA": "Entity"}
LABEL_FUNCTION = {"SA": "System Function", "LA": "Logical Function", "PA": "Physical Function",
                  "OA": "Operational Activity"}
#: home-screen activities that create a scenario with its diagram in a capability (puppet /createDiagram activity=)
ACTIVITY = "org.polarsys.capella.core.explorer.activity.ui.hyperlinkadapter."
SCENARIO_ACTIVITY = {
    ("ES", "SA"): ACTIVITY + "sa.NewExchangeScenarioAdapter", ("FS", "SA"): ACTIVITY + "sa.NewFunctionalScenarioAdapter",
    ("IS", "SA"): ACTIVITY + "sa.NewScenarioDiagramAdapter", ("ES", "LA"): ACTIVITY + "la.NewExchangeScenarioAdapter",
    ("FS", "LA"): ACTIVITY + "la.NewFunctionalScenarioAdapter", ("IS", "LA"): ACTIVITY + "la.NewScenarioDiagramAdapter",
    ("ES", "PA"): ACTIVITY + "pa.NewExchangeScenarioAdapter", ("FS", "PA"): ACTIVITY + "pa.NewFunctionalScenarioAdapter",
    ("IS", "PA"): ACTIVITY + "pa.NewScenarioDiagramAdapter", ("OES", "OA"): ACTIVITY + "oa.NewInteractionScenarioAdapter",
    ("OAS", "OA"): ACTIVITY + "oa.NewActivityScenarioAdapter",
}
FUNCTION_TYPES = {"SystemFunction", "LogicalFunction", "PhysicalFunction", "OperationalActivity", "AbstractFunction"}

#: the language in a nutshell, for a language model's system prompt (agent.py, AGENT_SCENARIO_DSL=1)
PROMPT = """Scenarios (sequence diagrams) are written as scenario text, one statement per line, names in double
quotes exactly as in the model, # starts a comment:
  scenario "<name>" ES|FS|IS|OES|OAS          (ES exchange scenario, FS functional, OES/OAS operational)
  capability "<capability>" at SA|LA|PA|OA
  lifeline <Short> : actor|system|component|function|entity|activity "<element name>"
  A -> B : "<exchange>"          message (=> call, --> reply); B's execution ends after B's lines that follow
  A -> B : "<exchange>" ...      B's execution stays open until: end B
  B does "<function>"   B mode "<mode>"   B state "<state>"
  alt "<guard>" / else "<guard>" / end      (also opt, loop, par ... and ..., critical)
  ref "<other scenario>" over A, B
A name the model lacks becomes an element to create (the user sees and approves it). For a new exchange in an ES,
say which functions it connects: "A does ..." before the message and "B does ..." right after it. To write a
scenario: get_scenario_dsl on a scenario of the capability (or on the capability's id) shows the style and lists the
names to use (functions per lifeline, exchanges between them, modes); then call propose_scenario."""

MAX_TEXT = 40_000  # characters of scenario text accepted (it may come from a language model)
MAX_LINES = 600

# ------------------------------------------------------------------------------------------------ AST


@dataclass
class Diagnostic:
    line: int
    message: str
    severity: str = "error"  # error | warning

    def __str__(self) -> str:
        return f"line {self.line}: {self.message}" if self.line else self.message


@dataclass
class Lifeline:
    alias: str
    role: str
    name: str | None  # the element's name (None: the system, at SA)
    pin: str | None = None
    line: int = 0
    orig: str | None = None  # exporter: the instance (Part / function) the lifeline represents


@dataclass
class Message:
    src: str | None  # lifeline alias; None = found message (from outside)
    dst: str | None  # None = lost message
    kind: str = "async"
    name: str | None = None
    pin: str | None = None  # the exchange, pinned
    via: str | None = None  # the exchange's name, when it differs from the message's
    via_pin: str | None = None
    items: list[tuple[str, str | None]] = field(default_factory=list)
    keep_open: bool = False  # "...": the receiver's execution stays open until "end <receiver>"
    no_exec: bool = False
    no_exchange: bool = False
    line: int = 0
    orig: str | None = None  # exporter: the exchange's id
    orig_items: list[str] = field(default_factory=list)

    @property
    def exchange(self) -> str | None:
        return None if self.no_exchange else (self.via or self.name)


@dataclass
class State:
    lifeline: str
    what: str  # does | state | mode
    name: str
    pin: str | None = None
    line: int = 0
    orig: str | None = None


@dataclass
class End:
    lifeline: str
    line: int = 0


@dataclass
class Start:
    lifeline: str
    line: int = 0


@dataclass
class Operand:
    guard: str | None
    body: list = field(default_factory=list)
    line: int = 0


@dataclass
class Fragment:
    op: str
    operands: list[Operand] = field(default_factory=list)
    over: list[str] | None = None
    line: int = 0
    end_line: int = 0


@dataclass
class Ref:
    name: str
    pin: str | None = None
    over: list[str] | None = None
    line: int = 0
    orig: str | None = None


@dataclass
class Scenario:
    name: str = ""
    kind: str = "ES"
    capability: str | None = None
    layer: str | None = None
    cap_pin: str | None = None
    pre: str | None = None
    post: str | None = None
    lifelines: list[Lifeline] = field(default_factory=list)
    body: list = field(default_factory=list)
    line: int = 0
    orig_capability: str | None = None

    def lifeline(self, ref: str | None) -> Lifeline | None:
        if ref is None:
            return None
        for ll in self.lifelines:
            if ll.alias == ref:
                return ll
        named = [ll for ll in self.lifelines if ll.name == ref]
        return named[0] if len(named) == 1 else None

    def lane(self, ref: str | None) -> int | None:
        ll = self.lifeline(ref)
        return None if ll is None else self.lifelines.index(ll)


# ------------------------------------------------------------------------------------------------ lexer

_TOKEN = re.compile(r"""
   (?P<ws>\s+)
  |(?P<comment>\#.*)
  |(?P<str>"(?:[^"\\\n]|\\.)*")
  |(?P<badstr>")
  |(?P<pin>@[A-Za-z0-9_\-]+)
  |(?P<arrow>-->|->>|->\+|->x(?![A-Za-z0-9_])|->|=>)
  |(?P<ellipsis>\.\.\.|…)
  |(?P<punct>[:,()])
  |(?P<q>\?)
  |(?P<word>[A-Za-z_][A-Za-z0-9_.]*)
""", re.X)

_ESC = {'"': '"', "\\": "\\", "n": "\n", "t": "\t"}


@dataclass
class Tok:
    kind: str  # str | pin | arrow | ellipsis | punct | q | word
    value: str
    col: int


class DslError(Exception):
    def __init__(self, message: str, col: int | None = None):
        super().__init__(message)
        self.col = col


def _unquote(s: str) -> str:
    return re.sub(r"\\(.)", lambda m: _ESC.get(m.group(1), m.group(1)), s[1:-1])


def quote(s: str) -> str:
    """A name as a DSL string: double quotes, with \\ \" and newlines escaped."""
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n").replace("\t", "\\t") + '"'


def tokenize(line: str) -> list[Tok]:
    out: list[Tok] = []
    pos = 0
    while pos < len(line):
        m = _TOKEN.match(line, pos)
        if not m:
            raise DslError(f"unexpected character {line[pos]!r}", pos + 1)
        k = m.lastgroup
        if k == "badstr":
            raise DslError('unterminated string: a name starts with " and must end with " on the same line', pos + 1)
        if k not in ("ws", "comment"):
            v = m.group(0)
            out.append(Tok(k, _unquote(v) if k == "str" else v[1:] if k == "pin" else v, pos + 1))
        pos = m.end()
    return out


# ------------------------------------------------------------------------------------------------ parser


class _Line:
    """The tokens of one line, consumed left to right."""

    def __init__(self, toks: list[Tok]):
        self.toks = toks
        self.i = 0

    def peek(self, k: int = 0) -> Tok | None:
        return self.toks[self.i + k] if self.i + k < len(self.toks) else None

    def next(self) -> Tok | None:
        t = self.peek()
        self.i += 1
        return t

    def word(self, *words: str) -> bool:
        t = self.peek()
        if t and t.kind == "word" and t.value.lower() in words:
            self.i += 1
            return True
        return False

    def punct(self, p: str) -> bool:
        t = self.peek()
        if t and t.kind == "punct" and t.value == p:
            self.i += 1
            return True
        return False

    def string(self, what: str, hint: str = "") -> str:
        t = self.next()
        if t is None or t.kind != "str":
            got = "nothing" if t is None else repr(t.value)
            raise DslError(f"expected {what} in double quotes, got {got}" + (f" ({hint})" if hint else ""),
                           t.col if t else None)
        return t.value

    def opt_string(self) -> str | None:
        t = self.peek()
        if t and t.kind == "str":
            self.i += 1
            return t.value
        return None

    def pin(self) -> str | None:
        t = self.peek()
        if t and t.kind == "pin":
            self.i += 1
            return t.value
        return None

    def ref(self, what: str = "a lifeline") -> str:
        t = self.next()
        if t is None or t.kind not in ("word", "str"):
            raise DslError(f"expected {what}, got {'nothing' if t is None else repr(t.value)}", t.col if t else None)
        return t.value

    def done(self) -> None:
        t = self.peek()
        if t is not None:
            raise DslError(f"unexpected {t.value!r} at the end of the line", t.col)


def parse(text: str) -> tuple[Scenario, list[Diagnostic]]:
    """Text -> AST, with every problem found (the parser goes on after an error, line by line)."""
    sc = Scenario()
    diags: list[Diagnostic] = []
    if len(text) > MAX_TEXT:
        return sc, [Diagnostic(0, f"the scenario text is longer than {MAX_TEXT} characters")]
    lines = text.splitlines()
    if len(lines) > MAX_LINES:
        return sc, [Diagnostic(0, f"the scenario text has more than {MAX_LINES} lines")]
    # the open fragments: (fragment, the body list content goes to)
    stack: list[Fragment] = []

    def body() -> list:
        return stack[-1].operands[-1].body if stack else sc.body

    seen_header = False
    for n, raw in enumerate(lines, 1):
        try:
            toks = tokenize(raw)
        except DslError as e:
            diags.append(Diagnostic(n, (f"column {e.col}: " if e.col else "") + str(e)))
            continue
        if not toks:
            continue
        ln = _Line(toks)
        try:
            first = toks[0]
            w = first.value.lower() if first.kind == "word" else None
            if w == "scenario":
                ln.next()
                if seen_header:
                    raise DslError("a second 'scenario' line: one scenario per text")
                seen_header = True
                sc.name = ln.string("the scenario's name", 'scenario "Stream video" ES')
                t = ln.next()
                if t is None or t.kind != "word" or t.value.upper() not in KINDS:
                    raise DslError(f"expected the scenario kind after the name: one of {', '.join(KINDS)}",
                                   t.col if t else None)
                sc.kind = t.value.upper()
                sc.line = n
                ln.done()
                continue
            if not seen_header:
                raise DslError('the text must start with: scenario "<name>" ES|FS|IS|OES|OAS')
            if w == "capability":
                ln.next()
                sc.capability = ln.string("the capability's name")
                sc.cap_pin = ln.pin()
                if ln.word("at"):
                    t = ln.next()
                    if t is None or t.value.upper() not in LAYERS:
                        raise DslError("expected the layer after 'at': OA, SA, LA or PA", t.col if t else None)
                    sc.layer = t.value.upper()
                ln.done()
            elif w in ("pre", "post"):
                ln.next()
                setattr(sc, w, ln.string(f"the {w}condition"))
                ln.done()
            elif w == "lifeline":
                ln.next()
                t = ln.next()
                if t is None or t.kind not in ("word", "str"):
                    raise DslError("expected the lifeline's short name after 'lifeline'", t.col if t else None)
                if t.kind == "word" and t.value.lower() in KEYWORDS:
                    raise DslError(f"'{t.value}' is a keyword; choose another short name or quote it", t.col)
                alias = t.value
                if not ln.punct(":"):
                    raise DslError("expected ':' and the role after the lifeline's name, e.g. "
                                   'lifeline Pax : actor "Passenger"')
                rt = ln.next()
                roles = sorted({r for rs in ROLES.values() for r in rs})
                if rt is None or rt.kind != "word" or rt.value.lower() not in roles:
                    raise DslError(f"expected the lifeline's role: {', '.join(roles)}", rt.col if rt else None)
                role = rt.value.lower()
                name = ln.opt_string()
                pin = ln.pin()
                ln.done()
                if sc.lifeline(alias) is not None and any(x.alias == alias for x in sc.lifelines):
                    raise DslError(f"lifeline '{alias}' is declared twice")
                if name is None and not (role == "system"):
                    name = alias
                sc.lifelines.append(Lifeline(alias, role, name, pin, n))
            elif w in OPERATORS:
                ln.next()
                guard = _guard(ln, w)
                over = _over(ln, sc)
                ln.done()
                fr = Fragment(w, [Operand(guard, [], n)], over, n)
                body().append(fr)
                stack.append(fr)
            elif w in ("else", "and"):
                ln.next()
                if not stack:
                    raise DslError(f"'{w}' outside a fragment: it separates the branches of alt, par, ...")
                guard = _guard(ln, stack[-1].op)
                ln.done()
                stack[-1].operands.append(Operand(guard, [], n))
            elif w == "end":
                ln.next()
                if ln.peek() is not None:
                    who = ln.ref()
                    ln.done()
                    _known(sc, who)
                    body().append(End(who, n))
                else:
                    if not stack:
                        raise DslError("'end' closes nothing: no fragment is open (to end an execution write "
                                       "'end <lifeline>')")
                    stack.pop().end_line = n
            elif w == "start":
                ln.next()
                who = ln.ref()
                ln.done()
                _known(sc, who)
                body().append(Start(who, n))
            elif w == "ref":
                ln.next()
                name = ln.string("the referenced scenario's name")
                pin = ln.pin()
                over = _over(ln, sc)
                ln.done()
                body().append(Ref(name, pin, over, n))
            elif w in ("does", "state", "mode", "function"):
                # keyword first: state IFE "Offline"
                ln.next()
                who = ln.ref()
                _known(sc, who)
                name = ln.string("the function / state / mode name")
                pin = ln.pin()
                ln.done()
                body().append(State(who, "does" if w == "function" else w, name, pin, n))
            else:
                body().append(_statement(ln, sc, n))
        except DslError as e:
            diags.append(Diagnostic(n, (f"column {e.col}: " if e.col else "") + str(e)))
    if not seen_header:
        diags.append(Diagnostic(0, 'no scenario line: the text must start with scenario "<name>" ES|FS|IS|OES|OAS'))
    for fr in stack:
        diags.append(Diagnostic(fr.line, f"'{fr.op}' opened here is never closed with 'end'"))
    if seen_header and not sc.capability:
        diags.append(Diagnostic(sc.line, 'no capability line: say which capability the scenario belongs to, '
                                         'e.g. capability "Stream Video" at SA'))
    return sc, diags


def _known(sc: Scenario, who: str | None) -> None:
    if who is not None and sc.lifeline(who) is None:
        raise DslError(f"unknown lifeline '{who}' (declare it first: lifeline {who} : <role> \"<element name>\")")


def _guard(ln: _Line, op: str) -> str | None:
    t = ln.peek()
    if t is None or (t.kind == "word" and t.value.lower() == "over"):
        return None
    if t.kind != "str":
        raise DslError(f'put the guard in double quotes: {op} "{t.value} ..."', t.col)
    ln.next()
    return t.value


def _over(ln: _Line, sc: Scenario) -> list[str] | None:
    if not ln.word("over"):
        return None
    out = [ln.ref()]
    while ln.punct(","):
        out.append(ln.ref())
    for who in out:
        _known(sc, who)
    return out


def _statement(ln: _Line, sc: Scenario, n: int) -> Message | State:
    t = ln.next()
    if t.kind == "q":
        src = None
    elif t.kind in ("word", "str"):
        src = t.value
    else:
        raise DslError(f"a line starts with a keyword or a lifeline, not {t.value!r}", t.col)
    nt = ln.peek()
    if nt is not None and nt.kind == "word" and nt.value.lower() in STATE_WORDS and src is not None:
        ln.next()
        _known(sc, src)
        name = ln.string(f"the {nt.value.lower() if nt.value.lower() != 'does' else 'function'} name",
                         f'{src} {nt.value.lower()} "..."')
        pin = ln.pin()
        ln.done()
        return State(src, nt.value.lower(), name, pin, n)
    if nt is None or nt.kind != "arrow":
        if t.kind == "word" and sc.lifeline(src) is None:
            raise DslError(f"'{src}' is neither a keyword nor a declared lifeline")
        raise DslError(f"expected an arrow (-> => --> ->+ ->x ->>) or does/state/mode after '{src}'",
                       nt.col if nt else None)
    ln.next()
    kind = ARROWS[nt.value]
    dt = ln.next()
    if dt is None or dt.kind not in ("word", "str", "q"):
        raise DslError("expected the receiving lifeline after the arrow", dt.col if dt else None)
    dst = None if dt.kind == "q" else dt.value
    if src is None and dst is None:
        raise DslError("a message needs at least one lifeline ('?' stands for outside the scenario)")
    _known(sc, src)
    _known(sc, dst)
    m = Message(src, dst, kind, line=n)
    if ln.punct(":"):
        m.name = ln.string("the message's name", 'A -> B : "Movie Request"')
        m.pin = ln.pin()
    while ln.peek() is not None:
        if ln.word("via"):
            m.via = ln.string("the exchange's name after 'via'")
            m.via_pin = ln.pin()
        elif ln.word("carrying"):
            m.items.append((ln.string("an exchange item's name"), ln.pin()))
            while ln.punct(","):
                m.items.append((ln.string("an exchange item's name"), ln.pin()))
        elif ln.peek().kind == "ellipsis":
            ln.next()
            m.keep_open = True
        elif ln.punct("("):
            flags = []
            while ln.peek() is not None and not (ln.peek().kind == "punct" and ln.peek().value == ")"):
                flags.append(ln.next().value.lower())
            if not ln.punct(")"):
                raise DslError("missing ')'")
            flag = " ".join(flags)
            if flag == "no execution":
                m.no_exec = True
            elif flag == "no exchange":
                m.no_exchange = True
            else:
                raise DslError(f"unknown option ({flag}): known are (no execution) and (no exchange)")
        else:
            t2 = ln.peek()
            if t2.kind == "str" and m.name is None:
                raise DslError(f"write ':' before the message's name: {src or '?'} {ARROW_OF[kind]} {dst or '?'} : "
                               f"{quote(t2.value)}", t2.col)
            raise DslError(f"unexpected {t2.value!r}; after the message come: via \"...\", carrying \"...\", "
                           "..., (no execution)", t2.col)
    if m.name is None and m.kind not in ("reply", "delete") and not m.via:
        raise DslError('a message needs a name: A -> B : "Movie Request"')
    if m.kind == "call" and m.keep_open:
        m.keep_open = False  # a call's execution is open until its reply anyway
    return m


# ------------------------------------------------------------------------------------------------ events


def _lanes_used(sc: Scenario, items: list) -> set[int]:
    out: set[int] = set()
    for it in items:
        if isinstance(it, Message):
            out |= {x for x in (sc.lane(it.src), sc.lane(it.dst)) if x is not None}
        elif isinstance(it, (State, End, Start)):
            x = sc.lane(it.lifeline)
            if x is not None:
                out.add(x)
        elif isinstance(it, Fragment):
            out |= set(_covers(sc, it))
        elif isinstance(it, Ref):
            out |= set(_covers(sc, it))
    return out


def _covers(sc: Scenario, it: Fragment | Ref) -> list[int]:
    """The lifelines a fragment / reference covers: as written ('over'), else the contiguous range of lifelines its
    content uses (Sirius draws a fragment over a contiguous range)."""
    if it.over:
        return sorted({sc.lane(x) for x in it.over if sc.lane(x) is not None})
    used = _lanes_used(sc, [x for op in it.operands for x in op.body]) if isinstance(it, Fragment) else set()
    if not used:
        return list(range(len(sc.lifelines)))
    return list(range(min(used), max(used) + 1))


def events(sc: Scenario) -> tuple[list[dict], list[Diagnostic]]:
    """The scenario as its time-ordered events, the shape of the puppet's /scenario rows (lanes are lifeline
    indices; executions are numbered in the order they open). Execution rule: a message opens an execution on its
    receiver that ends right after the message and the receiver's does/state/mode lines that directly follow it;
    "..." keeps it open until "end <receiver>"; a call (=>) keeps it open until the receiver's reply (-->)."""
    rows: list[dict] = []
    diags: list[Diagnostic] = []
    stacks: dict[int, list[dict]] = {}  # lane -> open executions (innermost last)
    counter = [0]
    pending: list[dict] = []  # the auto-closing execution, while its receiver's state lines follow

    def flush() -> None:
        while pending:
            ex = pending.pop()
            _close(ex)

    def _close(ex: dict) -> None:
        st = stacks.get(ex["lane"], [])
        if ex in st:
            st.remove(ex)
        rows.append({"k": "end", "lifeline": ex["lane"], "exec": ex["n"], "line": ex["line"]})

    def open_exec(lane: int, line: int, mode: str, path: tuple) -> dict:
        counter[0] += 1
        ex = {"n": counter[0], "lane": lane, "line": line, "mode": mode, "path": path}
        stacks.setdefault(lane, []).append(ex)
        return ex

    def walk(items: list, path: tuple) -> None:
        for it in items:
            if pending and not (isinstance(it, State) and sc.lane(it.lifeline) == pending[0]["lane"]):
                flush()
            if isinstance(it, Message):
                src, dst = sc.lane(it.src), sc.lane(it.dst)
                row = {"k": "message", "line": it.line, "kind": it.kind, "from": src, "to": dst, "name": it.name,
                       "exchange": it.exchange, "items": [x[0] for x in it.items], "opens": None, "closes": None,
                       "node": it, "path": path}
                if it.kind == "reply":
                    st = stacks.get(src, []) if src is not None else []
                    if not st:
                        diags.append(Diagnostic(it.line, f"reply from '{it.src}', which has no open execution to "
                                                         "return from (a reply answers a call: A => B, then B --> A; "
                                                         f"an ordinary message is written {it.src} -> {it.dst or '?'})"))
                    else:
                        ex = st.pop()
                        if ex["path"] != path:
                            diags.append(Diagnostic(it.line, f"the execution on '{it.src}' (line {ex['line']}) "
                                                             "crosses a fragment boundary"))
                        row["closes"] = ex["n"]
                rows.append(row)
                if it.kind in OPENS and dst is not None and not it.no_exec:
                    ex = open_exec(dst, it.line, "call" if it.kind == "call" else "open" if it.keep_open
                                   else "auto", path)
                    row["opens"] = ex["n"]
                    if ex["mode"] == "auto":
                        pending.append(ex)
            elif isinstance(it, State):
                rows.append({"k": "state", "line": it.line, "what": it.what, "name": it.name,
                             "lifeline": sc.lane(it.lifeline), "node": it, "path": path})
            elif isinstance(it, Start):
                lane = sc.lane(it.lifeline)
                ex = open_exec(lane, it.line, "open", path)
                rows.append({"k": "start", "lifeline": lane, "exec": ex["n"], "line": it.line})
            elif isinstance(it, End):
                lane = sc.lane(it.lifeline)
                st = stacks.get(lane, [])
                if not st:
                    diags.append(Diagnostic(it.line, f"'end {it.lifeline}': '{it.lifeline}' has no open execution "
                                                     "(a message's execution ends by itself after the receiver's "
                                                     "does/state/mode lines; write '...' after the message to keep "
                                                     f"it open until 'end {it.lifeline}')"))
                    continue
                ex = st[-1]
                if ex["path"] != path:
                    diags.append(Diagnostic(it.line, f"'end {it.lifeline}' ends the execution opened on line "
                                                     f"{ex['line']} outside this fragment branch; an execution "
                                                     "must end in the branch it starts in"))
                ex["line"] = it.line
                _close(ex)
            elif isinstance(it, Fragment):
                covers = _covers(sc, it)
                used = _lanes_used(sc, [x for op in it.operands for x in op.body])
                if it.over and not used <= set(covers):
                    missing = [sc.lifelines[i].alias for i in sorted(used - set(covers))]
                    diags.append(Diagnostic(it.line, f"the {it.op} fragment does not cover {', '.join(missing)}, "
                                                     "which its content uses (add them to 'over')"))
                if it.over and covers and covers != list(range(covers[0], covers[-1] + 1)):
                    diags.append(Diagnostic(it.line, f"the {it.op} fragment covers lifelines that are not side by "
                                                     "side; Capella draws a fragment over a contiguous range",
                                            "warning"))
                if it.op in ("opt", "loop", "neg", "assert", "critical", "ignore", "consider") and len(it.operands) > 1:
                    diags.append(Diagnostic(it.line, f"'{it.op}' has one branch only; 'else'/'and' belong to alt, "
                                                     "par, seq, strict"))
                if it.op == "alt" and any(op.guard is None for op in it.operands):
                    diags.append(Diagnostic(it.line, "an alt branch without a guard: say when it applies, e.g. "
                                                     'alt "link up" ... else "link lost"', "warning"))
                rows.append({"k": "open", "op": it.op, "covers": covers, "line": it.line, "node": it})
                for k, op in enumerate(it.operands):
                    rows.append({"k": "operand", "guard": op.guard, "index": k, "line": op.line, "node": op})
                    walk(op.body, path + (id(op),))
                    flush()
                    for st in stacks.values():
                        for ex in st:
                            if ex["path"] and ex["path"][-1] == id(op):
                                diags.append(Diagnostic(ex["line"], f"the execution on "
                                                        f"'{sc.lifelines[ex['lane']].alias}' opened here is still "
                                                        f"open at the end of the {it.op} branch (line "
                                                        f"{(it.operands[k + 1].line if k + 1 < len(it.operands) else it.end_line) or it.line}); "
                                                        f"add 'end {sc.lifelines[ex['lane']].alias}' inside the branch"))
                                ex["path"] = path  # report once
                rows.append({"k": "close", "line": it.end_line or it.line, "node": it})
            elif isinstance(it, Ref):
                rows.append({"k": "ref", "name": it.name, "covers": _covers(sc, it), "line": it.line, "node": it})
                if not it.over:
                    diags.append(Diagnostic(it.line, "a reference without 'over' covers every lifeline", "warning"))

    walk(sc.body, ())
    flush()
    for st in stacks.values():
        for ex in list(st):
            diags.append(Diagnostic(ex["line"], f"the execution on '{sc.lifelines[ex['lane']].alias}' opened here "
                                                "never ends; it is closed at the end of the scenario", "warning"))
            _close(ex)
    return rows, diags


# ------------------------------------------------------------------------------------------------ exporter

_STATE_WHAT = {"Mode": "mode", "State": "state"}


def _what(kind: str | None) -> str:
    if kind in _STATE_WHAT:
        return _STATE_WHAT[kind]
    if kind and (kind.endswith("Function") or kind.endswith("Activity")):
        return "does"
    return "state"


def alias_of(name: str, taken: set[str]) -> str:
    """A short name for a lifeline: the element's words in CamelCase ("IFE System" -> IFESystem)."""
    words = re.findall(r"[A-Za-z0-9]+", name or "")
    a = "".join(w[:1].upper() + w[1:] for w in words) or "L"
    if a[0].isdigit():
        a = "L" + a
    if a.lower() in KEYWORDS:
        a += "_"
    base, k = a, 2
    while a in taken:
        a = f"{base}{k}"
        k += 1
    taken.add(a)
    return a


def _layer_of_path(path: list[dict] | None) -> str | None:
    for p in path or []:
        if p.get("type") in LAYER_OF:
            return LAYER_OF[p["type"]]
    return None


def _kind_of(outline: dict, layer: str | None) -> str:
    k = outline.get("kind")
    if k == "FUNCTIONAL":
        return "OAS" if layer == "OA" else "FS"
    return {"DATA_FLOW": "ES", "INTERFACE": "IS", "INTERACTION": "OES"}.get(k, "ES")


def from_outline(outline: dict, capability: dict | None = None, layer: str | None = None,
                 actors: set[str] | frozenset[str] = frozenset()) -> tuple[Scenario, list[Diagnostic]]:
    """An existing scenario (the puppet's /scenario JSON) as an AST, original ids attached (orig). capability:
    {id, name}; actors: ids of the lifelines' components that are actors (the outline does not say)."""
    diags: list[Diagnostic] = []
    kind = _kind_of(outline, layer)
    sc = Scenario(name=outline.get("name") or "", kind=kind, layer=layer,
                  capability=(capability or {}).get("name"), pre=outline.get("precondition"),
                  post=outline.get("postcondition"), orig_capability=(capability or {}).get("id"))
    taken: set[str] = set()
    for ll in outline.get("lifelines", []):
        inst, typ = ll.get("instance") or {}, ll.get("type") or {}
        itype = inst.get("type") or ""
        if itype in FUNCTION_TYPES or itype.endswith("Function"):
            role, element = ("activity" if itype == "OperationalActivity" else "function"), inst
        elif typ.get("type") == "Role" or itype == "Role":
            role, element = "role", typ or inst
        else:
            element = typ or inst
            is_actor = element.get("id") in actors
            if kind in ("OES", "OAS"):
                role = "actor" if is_actor else "entity"
            else:
                role = "actor" if is_actor else ("system" if layer == "SA" else "component")
        name = element.get("name") or ll.get("name") or f"lifeline {ll.get('index', 0) + 1}"
        if ll.get("name") and ll["name"] != name:
            diags.append(Diagnostic(0, f"lifeline '{ll['name']}' is named differently from its element '{name}'; "
                                       "the text uses the element's name", "warning"))
        sc.lifelines.append(Lifeline(alias_of(name, taken), role, name, orig=inst.get("id")))

    L = sc.lifelines
    rows = outline.get("rows", [])
    ends: dict[str, int] = {}  # execution id -> row index of its end (or of the reply closing it)
    for j, r in enumerate(rows):
        if r.get("k") == "end":
            ends[r["id"]] = j
        elif r.get("k") == "message":
            for c in r.get("closes") or []:
                ends[c["execution"]] = j
    stack: list[tuple[Fragment, list]] = []
    stacks: dict[int, list[str]] = {}
    explicit: set[int] = set()  # rows that become an explicit "end <lifeline>"

    def body() -> list:
        return stack[-1][0].operands[-1].body if stack else sc.body

    def alias(i: int | None) -> str | None:
        return None if i is None or i >= len(L) else L[i].alias

    for j, r in enumerate(rows):
        k = r.get("k")
        if k == "message":
            ex = r.get("exchange") or {}
            m = Message(alias(r.get("from")), alias(r.get("to")), r.get("kind") or "async", r.get("name"),
                        orig=ex.get("id"), line=j)
            if ex and ex.get("name") != r.get("name"):
                m.via = ex.get("name")
            if not ex:
                m.no_exchange = True
            m.items = [((i or {}).get("name") or "", None) for i in r.get("items") or []]
            m.orig_items = [(i or {}).get("id") for i in r.get("items") or []]
            if m.kind == "unset":
                m.kind = "async"
                diags.append(Diagnostic(0, f"message '{m.name}' has no kind; written as asynchronous", "warning"))
            for c in r.get("closes") or []:
                st = stacks.get(r.get("from"), [])
                if st and st[-1] == c["execution"]:
                    st.pop()
                else:
                    diags.append(Diagnostic(0, f"the reply '{m.name}' does not close its lifeline's innermost "
                                               "execution; the text cannot say that", "warning"))
            opens = r.get("opens") or []
            if len(opens) > 1 or (opens and opens[0].get("lifeline") != r.get("to")):
                diags.append(Diagnostic(0, f"message '{m.name}' opens an execution elsewhere than on its "
                                           "receiver; the text cannot say that", "warning"))
            if not opens and m.kind in OPENS and m.dst is not None:
                m.no_exec = True
            if opens:
                e = opens[0]["execution"]
                lane = opens[0].get("lifeline")
                stacks.setdefault(lane, []).append(e)
                je = ends.get(e)
                between = rows[j + 1:je] if je is not None else None
                after = rows[je + 1] if je is not None and je + 1 < len(rows) else {}
                auto = (m.kind != "call" and je is not None and rows[je].get("k") == "end"
                        and all(x.get("k") == "state" and x.get("lifeline") == lane for x in between)
                        and not (after.get("k") == "state" and after.get("lifeline") == lane))
                if not auto:
                    if m.kind != "call":
                        m.keep_open = True
                    if je is not None and rows[je].get("k") == "end":
                        explicit.add(je)
                else:
                    stacks[lane].pop()
            body().append(m)
        elif k == "state":
            what = r.get("what") or {}
            body().append(State(alias(r.get("lifeline")) or "?", _what(r.get("kind")), what.get("name") or "",
                                orig=what.get("id"), line=j))
        elif k == "start":
            stacks.setdefault(r.get("lifeline"), []).append(r["id"])
            body().append(Start(alias(r.get("lifeline")) or "?", j))
            if ends.get(r["id"]) is not None:
                explicit.add(ends[r["id"]])
        elif k == "end":
            if j in explicit:
                st = stacks.get(r.get("lifeline"), [])
                if st and st[-1] == r["id"]:
                    st.pop()
                elif r["id"] in st:
                    st.remove(r["id"])
                    diags.append(Diagnostic(0, f"on lifeline '{alias(r.get('lifeline'))}' an execution ends before "
                                               "one opened after it; the text nests them", "warning"))
                body().append(End(alias(r.get("lifeline")) or "?", j))
        elif k == "open":
            fr = Fragment(r.get("op") or "unset", [], None, j)
            fr.covers_orig = sorted(set(r.get("covers") or []))  # type: ignore[attr-defined]
            if r.get("name") and r["name"] != "combined fragment":
                diags.append(Diagnostic(0, f"fragment name '{r['name']}' is not kept in the text", "warning"))
            body().append(fr)
            stack.append((fr, []))
        elif k == "operand":
            if not stack:
                continue
            stack[-1][0].operands.append(Operand(r.get("guard"), [], j))
        elif k == "close":
            if stack:
                fr = stack.pop()[0]
                if not fr.operands:
                    fr.operands.append(Operand(None, [], j))
                fr.end_line = j
        elif k == "ref":
            s = r.get("scenario") or {}
            body().append(Ref(s.get("name") or r.get("name") or "", None,
                              [alias(c) for c in sorted(set(r.get("covers") or [])) if alias(c)], j,
                              orig=s.get("id")))
    # 'over' only where the covered lifelines differ from what the text implies
    def fix(items: list) -> None:
        for it in items:
            if isinstance(it, Fragment):
                for op in it.operands:
                    fix(op.body)
                orig = getattr(it, "covers_orig", None)
                if orig is not None and orig != _covers(sc, it):
                    it.over = [L[c].alias for c in orig if c < len(L)]
    fix(sc.body)
    for u in outline.get("unmapped") or []:
        diags.append(Diagnostic(0, f"{u.get('what')} '{u.get('name')}' is not in the outline (not exported)",
                                "warning"))
    return sc, diags


# ------------------------------------------------------------------------------------------------ renderer


def render(sc: Scenario) -> str:
    """AST -> text, canonical form (the parser accepts more)."""
    out = [f"scenario {quote(sc.name)} {sc.kind}"]
    if sc.capability is not None:
        out.append(f"capability {quote(sc.capability)}{_pin(sc.cap_pin)}{f' at {sc.layer}' if sc.layer else ''}")
    if sc.pre:
        out.append(f"pre {quote(sc.pre)}")
    if sc.post:
        out.append(f"post {quote(sc.post)}")
    out.append("")
    w = max([len(_ref(ll.alias)) for ll in sc.lifelines] or [0])
    for ll in sc.lifelines:
        name = "" if ll.name is None or (ll.name == ll.alias and ll.role != "system") else " " + quote(ll.name)
        out.append(f"lifeline {_ref(ll.alias).ljust(w)} : {ll.role}{name}{_pin(ll.pin)}")
    if sc.lifelines:
        out.append("")

    def lines(items: list, depth: int) -> None:
        pad = "  " * depth
        for it in items:
            if isinstance(it, Message):
                s = f"{pad}{_ref(it.src) if it.src else '?'} {ARROW_OF[it.kind]} {_ref(it.dst) if it.dst else '?'}"
                if it.name is not None:
                    s += f" : {quote(it.name)}{_pin(it.pin)}"
                if it.via:
                    s += f" via {quote(it.via)}{_pin(it.via_pin)}"
                if it.items:
                    s += " carrying " + ", ".join(quote(n) + _pin(p) for n, p in it.items)
                if it.keep_open:
                    s += " ..."
                if it.no_exec:
                    s += " (no execution)"
                if it.no_exchange:
                    s += " (no exchange)"
                out.append(s)
            elif isinstance(it, State):
                out.append(f"{pad}{_ref(it.lifeline)} {it.what} {quote(it.name)}{_pin(it.pin)}")
            elif isinstance(it, End):
                out.append(f"{pad}end {_ref(it.lifeline)}")
            elif isinstance(it, Start):
                out.append(f"{pad}start {_ref(it.lifeline)}")
            elif isinstance(it, Fragment):
                for k, op in enumerate(it.operands):
                    word = it.op if k == 0 else ("and" if it.op == "par" else "else")
                    s = f"{pad}{word}{' ' + quote(op.guard) if op.guard is not None else ''}"
                    if k == 0 and it.over:
                        s += " over " + ", ".join(_ref(x) for x in it.over)
                    out.append(s)
                    lines(op.body, depth + 1)
                out.append(f"{pad}end")
            elif isinstance(it, Ref):
                s = f"{pad}ref {quote(it.name)}{_pin(it.pin)}"
                if it.over:
                    s += " over " + ", ".join(_ref(x) for x in it.over)
                out.append(s)

    lines(sc.body, 0)
    while out and out[-1] == "":
        out.pop()
    return "\n".join(out) + "\n"


def _pin(p: str | None) -> str:
    return f" @{p}" if p else ""


def _ref(a: str | None) -> str:
    if a is None:
        return "?"
    return a if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_.]*", a) and a.lower() not in KEYWORDS else quote(a)


# ------------------------------------------------------------------------------------------------ model access


class ModelUnavailable(RuntimeError):
    """The model cannot be read right now (puppet down, timeout): no answer is better than a wrong one."""


class Model:
    """Read access to the model (search, object, scenario outline), cached. Subclasses provide _get."""

    def __init__(self) -> None:
        self._cache: dict[str, Any] = {}

    def _get(self, route: str, **params: Any) -> Any:
        raise NotImplementedError

    def _cached(self, route: str, **params: Any) -> Any:
        key = json.dumps([route, params], sort_keys=True)
        if key not in self._cache:
            try:
                self._cache[key] = self._get(route, **params)
            except Exception as e:  # noqa: BLE001
                status = getattr(e, "code", None) or getattr(e, "status_code", None)
                if status in (400, 404, 422) or isinstance(e, KeyError):
                    self._cache[key] = None  # no such element
                else:
                    raise ModelUnavailable(f"the model cannot be read ({route}): {e}") from e
        return self._cache[key]

    def search(self, q: str, type: str | None = None, limit: int = 100) -> list[dict]:
        params: dict[str, Any] = {"q": q, "limit": limit}
        if type:
            params["type"] = type
        r = self._cached("search", **params)
        return (r or {}).get("results", [])

    def obj(self, id: str | None) -> dict | None:
        return self._cached("object", id=id) if id else None

    def outline(self, uid: str) -> dict:
        return self._get("scenario", uid=uid)

    def diagrams(self) -> list[dict]:
        return self._get("diagrams")


class HttpModel(Model):
    """Through the BenchWrap backend's read routes (/api/search, /api/object, /api/diagram/<uid>/scenario)."""

    def __init__(self, base: str = "http://localhost:8711", timeout: float = 30):
        super().__init__()
        self.base = base.rstrip("/")
        self.timeout = timeout

    def _get(self, route: str, **params: Any) -> Any:
        if route == "object":
            url = f"{self.base}/api/object/{urllib.parse.quote(params['id'], safe='')}"
        elif route == "scenario":
            url = f"{self.base}/api/diagram/{urllib.parse.quote(params['uid'], safe='')}/scenario"
        elif route == "diagrams":
            url = f"{self.base}/api/diagrams"
        else:
            url = f"{self.base}/api/search?" + urllib.parse.urlencode(params)
        with urllib.request.urlopen(url, timeout=self.timeout) as r:  # noqa: S310 - our own backend
            return json.loads(r.read().decode("utf-8"))


class PuppetModel(Model):
    """Inside the backend: the puppet() call (main.puppet or the agent's Puppet)."""

    def __init__(self, puppet: Callable[..., Any]):
        super().__init__()
        self.puppet = puppet

    def _get(self, route: str, **params: Any) -> Any:
        return self.puppet("GET", "/" + route, **params)


def _refs(o: dict | None, name: str) -> list[dict]:
    for r in (o or {}).get("references", []):
        if r.get("name") == name:
            return r.get("targets") or []
    return []


def _attr(o: dict | None, name: str) -> Any:
    for a in (o or {}).get("attributes", []):
        if a.get("name") == name:
            return a.get("value")
    return None


def _path(o: dict | None) -> str:
    return " › ".join(p.get("name") or p.get("type") or "?" for p in (o or {}).get("path", [])[1:-1])


# ------------------------------------------------------------------------------------------------ validation


@dataclass
class Item:
    """One line of the resolution table."""
    line: int
    what: str  # capability | scenario | lifeline | function | state | mode | exchange | item | fragment | ref | ...
    text: str  # what the text says
    status: str  # resolved | create | error | warning
    id: str | None = None
    type: str | None = None
    detail: str = ""
    create: dict | None = None  # for "create": the step that makes it

    def as_dict(self) -> dict:
        return {k: v for k, v in self.__dict__.items() if v not in (None, "")}


@dataclass
class Report:
    items: list[Item] = field(default_factory=list)
    lifelines: dict[str, dict] = field(default_factory=dict)  # alias -> {instance, element, type, ref?}
    rows: list[dict] = field(default_factory=list)
    capability: str | None = None  # id or $ref
    layer: str | None = None

    @property
    def errors(self) -> list[Item]:
        return [i for i in self.items if i.status == "error"]

    @property
    def ok(self) -> bool:
        return not self.errors

    def counts(self) -> dict[str, int]:
        c: dict[str, int] = {}
        for i in self.items:
            c[i.status] = c.get(i.status, 0) + 1
        return c

    def table(self) -> str:
        """The resolution table as plain text, for a human (and the plan card)."""
        mark = {"resolved": "ok", "create": "NEW", "error": "ERR", "warning": "warn"}
        rows = [(str(i.line or ""), mark.get(i.status, i.status), i.what, i.text,
                 (f"{i.type} {i.id}" if i.id and not i.id.startswith("$") else (i.type or "")) +
                 (f" — {i.detail}" if i.detail else "")) for i in self.items]
        hdr = ("line", "", "what", "text", "model element / note")
        w = [max(len(r[k]) for r in rows + [hdr]) for k in range(4)]
        out = ["  ".join(h.ljust(w[k]) if k < 4 else h for k, h in enumerate(hdr))]
        for r in rows:
            out.append("  ".join(x.ljust(w[k]) if k < 4 else x for k, x in enumerate(r)))
        c = self.counts()
        out.append(f"{c.get('resolved', 0)} resolved, {c.get('create', 0)} to create, {c.get('error', 0)} errors, "
                   f"{c.get('warning', 0)} warnings")
        return "\n".join(out)

    def as_dict(self) -> dict:
        return {"ok": self.ok, "counts": self.counts(), "items": [i.as_dict() for i in self.items],
                "table": self.table()}


class _Resolver:
    def __init__(self, sc: Scenario, model: Model):
        self.sc, self.m = sc, model
        self.rep = Report()
        self.n = 0
        self.functions: dict[tuple[str, str], str] = {}  # (lane alias, function name) -> id / $ref
        self.created: dict[tuple, str] = {}  # (what, key) -> $ref, so a thing is created once
        self.regions: dict[int, set[str]] = {}  # lane -> paths of the regions its states resolved in

    # -- helpers
    def item(self, *a: Any, **kw: Any) -> Item:
        it = Item(*a, **kw)
        self.rep.items.append(it)
        return it

    def ref(self, prefix: str) -> str:
        self.n += 1
        return f"{prefix}{self.n}"

    def named(self, name: str, type: str, layer: str | None) -> tuple[list[dict], bool]:
        """Elements of a metaclass (or subtype) with exactly this name in a layer; (hits, exact). Falls back to a
        name equal but for surrounding whitespace or case (exact=False)."""
        rs = [r for r in self.m.search(name.strip(), type) if layer is None or r.get("layer") == LAYERS[layer]]
        hits = [r for r in rs if r.get("name") == name]
        if hits:
            return hits, True
        loose = [r for r in rs if (r.get("name") or "").strip().lower() == name.strip().lower()]
        return loose, False

    def pinned(self, pin: str, types: set[str] | None, what: str, line: int, text: str) -> dict | None:
        o = self.m.obj(pin)
        if o is None:
            self.item(line, what, text, "error", detail=f"@{pin} is no element of the model")
            return None
        if types and o.get("type") not in types:
            self.item(line, what, text, "error", o.get("id"), o.get("type"),
                      f"@{pin} is a {o.get('type')}, not a {' / '.join(sorted(types))}")
            return None
        if o.get("name") != text and text:
            self.item(line, what, text, "warning", o.get("id"), o.get("type"),
                      f"@{pin} is named “{o.get('name')}”")
        return o

    def first_by_path(self, type: str, layer: str, q: str = "") -> dict | None:
        rs = [r for r in self.m.search(q, type) if r.get("layer") == LAYERS[layer]]
        rs.sort(key=lambda r: len(r.get("path") or ""))
        return rs[0] if rs else None

    # -- the scenario and its capability
    def capability(self) -> None:
        sc = self.sc
        if sc.kind not in KINDS:
            return
        layer = sc.layer
        if layer and layer not in KIND_LAYERS[sc.kind]:
            self.item(sc.line, "scenario", sc.kind, "error",
                      detail=f"a {sc.kind} belongs to {' / '.join(KIND_LAYERS[sc.kind])}, not {layer}")
        if not sc.capability:
            return
        types = {CAPABILITY[x] for x in (KIND_LAYERS[sc.kind] if not layer else (layer,))}
        found: list[dict] = []
        if sc.cap_pin:
            o = self.pinned(sc.cap_pin, types, "capability", sc.line, sc.capability)
            found = [o] if o else []
            if o:
                layer = layer or _layer_of_path(o.get("path"))
        else:
            for t in sorted(types):
                hits, exact = self.named(sc.capability, t, layer)
                found += hits
        if len(found) > 1 and not layer:
            layers = sorted({LAYER_OF.get(r.get("layer"), "?") for r in found})
            self.item(sc.line, "capability", sc.capability, "error",
                      detail=f"found in {', '.join(layers)}: say which, e.g. capability \"{sc.capability}\" at "
                             f"{layers[0]}")
            return
        if len(found) > 1:
            self.item(sc.line, "capability", sc.capability, "error",
                      detail="several with this name: pin one with @<id>: " + ", ".join(r["id"] for r in found))
            return
        if found:
            c = found[0]
            layer = layer or LAYER_OF.get(c.get("layer")) or _layer_of_path(c.get("path"))
            self.rep.capability = c["id"]
            self.item(sc.line, "capability", sc.capability, "resolved", c["id"], c.get("type"),
                      c.get("path") if isinstance(c.get("path"), str) else _path(c))
        elif not layer:
            self.item(sc.line, "capability", sc.capability, "error",
                      detail="no capability with this name; to create one say where: capability \"…\" at SA")
            return
        else:
            pkg = self.first_by_path(CAPABILITY_PKG[layer], layer)
            ref = "cap"
            self.rep.capability = "$" + ref
            self.item(sc.line, "capability", sc.capability, "create", "$" + ref, CAPABILITY[layer],
                      f"new, in {pkg.get('name') if pkg else '?'} ({LAYER_NAME[layer]})",
                      create={"op": "create", "ref": ref, "parent": pkg["id"] if pkg else None,
                              "type": LABEL_CAPABILITY[layer], "name": sc.capability})
        self.rep.layer = layer
        if layer and layer not in KIND_LAYERS[sc.kind]:
            self.item(sc.line, "scenario", sc.kind, "error",
                      detail=f"the capability is in {LAYER_NAME[layer]}; a {sc.kind} belongs to "
                             f"{' / '.join(KIND_LAYERS[sc.kind])}")
        # a scenario of this name in this capability already?
        if self.rep.capability and not self.rep.capability.startswith("$"):
            same = [r for r in self.m.search(sc.name, "Scenario") if r.get("name") == sc.name and
                    (r.get("path") or "").endswith(sc.capability)]
            if same:
                self.item(sc.line, "scenario", sc.name, "warning", same[0]["id"], "Scenario",
                          "the capability has a scenario of this name; compiling makes a second one")
        self.item(sc.line, "scenario", sc.name, "create", "$sc", f"Scenario ({sc.kind})",
                  f"new, in “{sc.capability}”")

    # -- lifelines
    def lifeline(self, ll: Lifeline) -> None:
        sc, layer = self.sc, self.rep.layer
        text = ll.name or f"({ll.role})"
        if ll.role not in ROLES.get(sc.kind, ()):
            self.item(ll.line, "lifeline", text, "error",
                      detail=f"a {sc.kind} has lifelines of role {', '.join(ROLES[sc.kind])}, not {ll.role}")
            return
        if layer is None:
            return
        if ll.role == "system" and layer != "SA":
            self.item(ll.line, "lifeline", text, "error",
                      detail="'system' is the System Analysis' system; at LA/PA write 'component'")
            return
        if ll.role in ("function", "activity"):
            types = {FUNCTION[layer]}
            o = self._one(ll, types, FUNCTION[layer], layer)
            if o is False:
                return
            if o is None:
                root = self.first_by_path("AbstractFunction", layer, "Root")
                ref = self.ref("fn")
                self.rep.lifelines[ll.alias] = {"instance": "$" + ref, "element": "$" + ref, "new": True}
                self.functions[(ll.alias, ll.name or "")] = "$" + ref
                self.item(ll.line, "lifeline", text, "create", "$" + ref, FUNCTION[layer],
                          f"new {ll.role}, under {root.get('name') if root else 'the root function'}",
                          create={"op": "create", "ref": ref, "parent": root["id"] if root else None,
                                  "type": LABEL_FUNCTION[layer], "name": ll.name})
                return
            self.rep.lifelines[ll.alias] = {"instance": o["id"], "element": o["id"], "type": o.get("type")}
            self.item(ll.line, "lifeline", text, "resolved", o["id"], o.get("type"), _path(o))
            return
        ctype = "Role" if ll.role == "role" else COMPONENT[layer]
        if ll.role == "system" and ll.name is None and not ll.pin:
            sys_ = [r for r in self.m.search("", "SystemComponent") if r.get("layer") == LAYERS["SA"]]
            sys_ = [r for r in sys_ if _attr(self.m.obj(r["id"]), "actor") != "true"]
            if len(sys_) != 1:
                self.item(ll.line, "lifeline", text, "error", detail="cannot tell which is the system: name it")
                return
            ll.name = sys_[0]["name"]
            text = ll.name
        o = self._one(ll, {ctype, "Part"}, ctype, layer)
        if o is False:
            return
        if o is None:
            actor = ll.role == "actor"
            parent = self.first_by_path(COMPONENT_PKG[layer], layer)
            label = LABEL_ACTOR[layer] if actor else LABEL_COMPONENT.get(layer)
            if ll.role == "role" or label is None:
                self.item(ll.line, "lifeline", text, "error",
                          detail=f"no {ll.role} of this name in {LAYER_NAME[layer]}")
                return
            if not actor and layer in ("LA", "PA"):
                # new components go into the layer's system component
                syscomp = [r for r in self.m.search("", COMPONENT[layer]) if r.get("layer") == LAYERS[layer]]
                syscomp.sort(key=lambda r: len(r.get("path") or ""))
                syscomp = [r for r in syscomp if _attr(self.m.obj(r["id"]), "actor") != "true"][:1]
                parent = syscomp[0] if syscomp else parent
            ref = self.ref("ll")
            self.rep.lifelines[ll.alias] = {"instance": "$" + ref, "element": "$" + ref, "new": True}
            self.item(ll.line, "lifeline", text, "create", "$" + ref, f"{ctype}{' (actor)' if actor else ''}",
                      f"new {ll.role}, in {parent.get('name') if parent else '?'} ({LAYER_NAME[layer]}); "
                      "Capella adds its part",
                      create={"op": "create", "ref": ref, "parent": parent["id"] if parent else None,
                              "type": label, "name": ll.name})
            return
        part, element = (o, None) if o.get("type") == "Part" else (None, o)
        if part is not None:
            t = _refs(part, "abstractType") or _refs(part, "type")
            element = self.m.obj(t[0]["id"]) if t else None
        if element is None:
            self.item(ll.line, "lifeline", text, "error", o["id"], o.get("type"), "a part without a type")
            return
        is_actor = _attr(element, "actor") == "true"
        if layer != "OA" and ll.role in ("actor", "system", "component"):
            if ll.role == "actor" and not is_actor:
                self.item(ll.line, "lifeline", text, "error", element["id"], element.get("type"),
                          f"“{element.get('name')}” is not an actor: write ': {'system' if layer == 'SA' else 'component'}'")
                return
            if ll.role != "actor" and is_actor:
                self.item(ll.line, "lifeline", text, "error", element["id"], element.get("type"),
                          f"“{element.get('name')}” is an actor: write ': actor'")
                return
        elif layer == "OA" and ll.role in ("actor", "entity") and (ll.role == "actor") != is_actor:
            self.item(ll.line, "lifeline", text, "warning", element["id"], element.get("type"),
                      f"“{element.get('name')}” is {'an operational actor' if is_actor else 'an entity'}")
        if part is None:
            parts = _refs(element, "representingParts") or _refs(element, "typedElements")
            if len(parts) > 1:
                self.item(ll.line, "lifeline", text, "error", element["id"], element.get("type"),
                          "several parts: pin the one meant with @<part id>: " + ", ".join(p["id"] for p in parts))
                return
            part = parts[0] if parts else None
        self.rep.lifelines[ll.alias] = {"instance": part["id"] if part else None, "element": element["id"],
                                        "type": element.get("type")}
        self.item(ll.line, "lifeline", text, "resolved", part["id"] if part else element["id"],
                  "Part" if part else element.get("type"),
                  f"{element.get('type')}{' (actor)' if is_actor else ''} {element['id']}" +
                  ("" if part else "; no part yet: the lifeline tool adds one"))

    def involvements(self) -> None:
        """Each lifeline's element involved in the capability (Capella's lifeline tools do not do it): what is not
        involved yet is a relation to create, shown like the others."""
        cap = self.rep.capability
        if not cap:
            return
        have: set[str] = set()
        if not cap.startswith("$"):
            o = self.m.obj(cap) or {}
            have = {t["id"] for r in o.get("references", []) if r.get("name", "").startswith("involved")
                    for t in r.get("targets") or []}
        for ll in self.sc.lifelines:
            info = self.rep.lifelines.get(ll.alias)
            el = (info or {}).get("element")
            if not el or el in have or ("involve", el) in self.created:
                continue
            self.created[("involve", el)] = "1"
            self.item(ll.line, "involvement", f"{self.sc.capability} involves {ll.name or ll.alias}", "create", None,
                      "Involvement", f"involve “{ll.name or ll.alias}” in “{self.sc.capability}”",
                      create={"op": "link", "relation": "involves", "source": cap, "target": el,
                              # a new capability involves the system by itself: then this one is there already
                              "optional": cap.startswith("$")})

    def _one(self, ll: Lifeline, types: set[str], type_: str, layer: str) -> dict | None | bool:
        """The element a lifeline names: dict, None (none: to create) or False (an error was reported)."""
        text = ll.name or ""
        if ll.pin:
            o = self.pinned(ll.pin, types, "lifeline", ll.line, text)
            return o if o else False
        hits, exact = self.named(text, type_, layer)
        if len(hits) > 1:
            if ll.role in ("actor", "system", "component") and layer != "OA":
                want = ll.role == "actor"
                pick = [h for h in hits if (_attr(self.m.obj(h["id"]), "actor") == "true") == want]
                if len(pick) == 1:
                    return self.m.obj(pick[0]["id"])
            self.item(ll.line, "lifeline", text, "error",
                      detail="several elements of this name: pin one with @<id>: " + ", ".join(h["id"] for h in hits))
            return False
        if not hits:
            return None
        if not exact:
            self.item(ll.line, "lifeline", text, "warning", hits[0]["id"], hits[0].get("type"),
                      f"the model spells it “{hits[0]['name']}”")
        return self.m.obj(hits[0]["id"])

    # -- functions on lifelines, states and modes
    def state(self, row: dict) -> None:
        st: State = row["node"]
        layer = self.rep.layer
        if layer is None or row["lifeline"] is None:
            return
        ll = self.sc.lifelines[row["lifeline"]]
        info = self.rep.lifelines.get(ll.alias)
        if st.what == "does":
            types = {FUNCTION[layer]}
            o = None
            if st.pin:
                o = self.pinned(st.pin, types | FUNCTION_TYPES, "function", st.line, st.name)
                if o is None:
                    return
            else:
                hits, exact = self.named(st.name, FUNCTION[layer], layer)
                if len(hits) > 1 and info and not str(info.get("element")).startswith("$"):
                    on = [h for h in hits if info["element"] in
                          {x["id"] for x in _refs(self.m.obj(h["id"]), "allocationBlocks")}]
                    hits = on if len(on) == 1 else hits
                if len(hits) > 1:
                    self.item(st.line, "function", st.name, "error",
                              detail="several functions of this name: pin one with @<id>: " +
                                     ", ".join(h["id"] for h in hits))
                    return
                if hits:
                    o = self.m.obj(hits[0]["id"])
                    if not exact:
                        self.item(st.line, "function", st.name, "warning", o["id"], o.get("type"),
                                  f"the model spells it “{o.get('name')}”")
            key = (ll.alias, st.name)
            if o is None:
                if key not in self.functions:
                    root = self.first_by_path("AbstractFunction", layer, "Root")
                    ref = self.ref("fn")
                    self.functions[key] = "$" + ref
                    self.item(st.line, "function", st.name, "create", "$" + ref, FUNCTION[layer],
                              f"new, under {root.get('name') if root else 'the root function'}",
                              create={"op": "create", "ref": ref, "parent": root["id"] if root else None,
                                      "type": LABEL_FUNCTION[layer], "name": st.name})
                    if info and ll.role not in ("function", "activity"):
                        self._allocate(st, ll, info, "$" + ref)
                row["resolved"] = self.functions[key]
                return
            row["resolved"] = o["id"]
            self.functions.setdefault(key, o["id"])
            if ll.role in ("function", "activity"):
                self.item(st.line, "function", st.name, "warning", o["id"], o.get("type"),
                          "a function on a function's lifeline")
                return
            alloc = {x["id"] for x in _refs(o, "allocationBlocks")}
            if info and info.get("element") in alloc:
                if not any(i.what == "function" and i.id == o["id"] for i in self.rep.items):
                    self.item(st.line, "function", st.name, "resolved", o["id"], o.get("type"),
                              f"allocated to {ll.name}")
            else:
                self.item(st.line, "function", st.name, "resolved", o["id"], o.get("type"),
                          f"not allocated to {ll.name}" + (f" (allocated to {', '.join(x.get('name') or '?' for x in _refs(o, 'allocationBlocks'))})"
                                                           if _refs(o, "allocationBlocks") else ""))
                if info:
                    self._allocate(st, ll, info, o["id"])
            return
        # state / mode
        type_ = "Mode" if st.what == "mode" else "State"
        if st.pin:
            o = self.pinned(st.pin, {"Mode", "State", "FinalState"} | FUNCTION_TYPES, st.what, st.line, st.name)
            if o:
                row["resolved"] = o["id"]
                self.item(st.line, st.what, st.name, "resolved", o["id"], o.get("type"), _path(o))
            return
        hits, exact = self.named(st.name, type_, layer)
        if not hits and type_ == "State":
            hits, exact = self.named(st.name, "AbstractState", layer)
        if len(hits) > 1 and ll.name:
            mine = [h for h in hits if f"› {ll.name} ›" in (h.get("path") or "") + " ›"]
            hits = mine if len(mine) == 1 else (mine or hits)
        if len(hits) > 1 and self.rep.capability and not self.rep.capability.startswith("$"):
            # the states the capability is available in decide (a scenario shows its capability at work)
            avail = {x["id"] for x in _refs(self.m.obj(self.rep.capability), "availableInStates")}
            pick = [h for h in hits if h["id"] in avail]
            hits = pick if len(pick) == 1 else hits
        if len(hits) > 1 and self.regions.get(row["lifeline"]):
            # the region (state machine) of the lifeline's other states in this text
            pick = [h for h in hits if (h.get("path") or "") in self.regions[row["lifeline"]]]
            hits = pick if len(pick) == 1 else hits
        if len(hits) > 1:
            self.item(st.line, st.what, st.name, "error",
                      detail=f"several {type_.lower()}s of this name: pin one with @<id>: " +
                             ", ".join(f"{h['id']} ({h.get('path')})" for h in hits))
            return
        if hits:
            h = hits[0]
            row["resolved"] = h["id"]
            self.regions.setdefault(row["lifeline"], set()).add(h.get("path") or "")
            self.item(st.line, st.what, st.name, "resolved" if exact else "warning", h["id"], h.get("type"),
                      (h.get("path") or "") + ("" if exact else f"; the model spells it “{h.get('name')}”"))
            return
        key = ("state", type_, st.name)
        if key not in self.created:
            region = None
            if ll.name:
                regions = [r for r in self.m.search("", "Region") if r.get("layer") == LAYERS[layer]
                           and f"› {ll.name} ›" in (r.get("path") or "") + " ›"]
                regions.sort(key=lambda r: len(r.get("path") or ""))
                region = regions[0] if regions else None
            ref = self.ref("mode")
            self.created[key] = "$" + ref
            if region:
                self.item(st.line, st.what, st.name, "create", "$" + ref, type_,
                          f"new, in {region.get('path')} › {region.get('name')}",
                          create={"op": "create", "ref": ref, "parent": region["id"], "type": type_,
                                  "name": st.name})
            else:
                self.item(st.line, st.what, st.name, "create", "$" + ref, type_,
                          f"new; {ll.name} has no state machine yet (the modes layer makes one)",
                          create={"op": "create", "ref": ref, "parent": None, "type": type_, "name": st.name})
        row["resolved"] = self.created[key]

    def _allocate(self, st: State, ll: Lifeline, info: dict, fn: str) -> None:
        key = ("alloc", info.get("element"), fn)
        if key in self.created:
            return
        self.created[key] = "1"
        self.item(st.line, "allocation", f"{ll.name} does {st.name}", "create", None, "ComponentFunctionalAllocation",
                  f"allocate “{st.name}” to “{ll.name}”",
                  create={"op": "link", "relation": "allocates", "source": info.get("element"), "target": fn})

    # -- messages
    def message(self, rows: list[dict], j: int) -> None:
        row = rows[j]
        m: Message = row["node"]
        layer = self.rep.layer
        if layer is None:
            return
        src = self.sc.lifelines[row["from"]] if row["from"] is not None else None
        dst = self.sc.lifelines[row["to"]] if row["to"] is not None else None
        si = self.rep.lifelines.get(src.alias) if src else None
        di = self.rep.lifelines.get(dst.alias) if dst else None
        if (src and si is None) or (dst and di is None):
            return  # the lifeline's own error says why
        name = m.exchange
        text = f"{src.alias if src else '?'} {ARROW_OF[m.kind]} {dst.alias if dst else '?'} : {m.name or ''}" + \
               (f" via {m.via}" if m.via else "")
        if name is None:
            if m.kind not in ("reply", "delete", "create", "timer"):
                self.item(m.line, "exchange", text, "warning", detail="a message without an exchange")
            self._items(m, None, text)
            return
        functional = self.sc.kind in ("FS", "OAS")
        types = ["FunctionalExchange"] if functional else ["FunctionalExchange", "ComponentExchange"]
        pin = m.via_pin or m.pin
        cands: list[dict] = []
        if pin:
            o = self.pinned(pin, {"FunctionalExchange", "ComponentExchange", "CommunicationMean",
                                  "ExchangeItemAllocation"}, "exchange", m.line, name)
            if o is None:
                return
            cands = [o]
        else:
            for t in types:
                hits, _ = self.named(name, t, layer)
                cands += [self.m.obj(h["id"]) for h in hits]
            cands = [c for c in cands if c]
        reverse = m.kind == "reply"
        good = [c for c in cands if self._connects(c, si, di, functional, reverse)]
        if len(good) > 1:
            self.item(m.line, "exchange", text, "error",
                      detail="several exchanges of this name connect them: pin one with @<id>: " +
                             ", ".join(c["id"] for c in good))
            return
        if good:
            c = good[0]
            row["resolved"] = c["id"]
            row["exchange_type"] = c.get("type")
            note = ""
            if c.get("type") == "FunctionalExchange" and not functional:
                # the exchange's own functions against the text's does lines around the message
                sf, df = self._ends(rows, j, src, dst, si, di, functional, fallback=False)
                if m.kind == "reply":
                    sf, df = df, sf
                real_s = self._function_of_port((_refs(c, "source") or [None])[0])
                real_d = self._function_of_port((_refs(c, "target") or [None])[0])
                odd = [f"leaves from {self._fname(real_s)}, not {self._fname(sf)}" for _ in [0]
                       if sf and real_s and sf != real_s]
                odd += [f"arrives at {self._fname(real_d)}, not {self._fname(df)}" for _ in [0]
                        if df and real_d and df != real_d]
                note = "; ".join(odd)
            row["resolved"] = c["id"]
            self.item(m.line, "exchange", text, "warning" if note else "resolved", c["id"], c.get("type"),
                      (f"the exchange {note} (the does lines)" if note else _path(c)))
            self._items(m, c, text)
            return
        if pin:
            self.item(m.line, "exchange", text, "error", cands[0]["id"], cands[0].get("type"),
                      f"@{pin} does not connect {src.name if src else '?'} and {dst.name if dst else '?'}")
            return
        # none: a new functional exchange, between the functions the text names
        elsewhere = "" if not cands else f"; “{name}” exists elsewhere ({', '.join(c['id'] for c in cands)}) " \
                                         "but between other parties (pin it with @<id> if it is meant)"
        sf, df = self._ends(rows, j, src, dst, si, di, functional)
        if m.kind == "reply":
            sf, df = df, sf
        key = ("fe", name, sf, df)
        if (src and not sf) or (dst and not df):
            missing = []
            if src and not sf:
                missing.append(f"which function of {src.alias} sends it (a line '{src.alias} does \"…\"' "
                               "before the message)")
            if dst and not df:
                missing.append(f"which function of {dst.alias} receives it (a line '{dst.alias} does \"…\"' "
                               "right after the message)")
            self.item(m.line, "exchange", text, "error",
                      detail=f"no exchange “{name}” between them{elsewhere}; to create one, say " +
                             " and ".join(missing))
            return
        if key not in self.created:
            ref = self.ref("fe")
            self.created[key] = "$" + ref
            self.item(m.line, "exchange", text, "create", "$" + ref, "FunctionalExchange",
                      f"new, from {self._fname(sf)} to {self._fname(df)}{elsewhere}",
                      create={"op": "connect", "kind": "functional_exchange", "ref": ref, "name": name,
                              "source": sf, "target": df})
        else:  # the same new exchange as an earlier message: one exchange, several messages
            first = next((i.line for i in self.rep.items if i.id == self.created[key] and i.status == "create"), None)
            self.item(m.line, "exchange", text, "resolved", self.created[key], "FunctionalExchange",
                      f"the new exchange of line {first}")
        row["resolved"] = self.created[key]
        self._items(m, None, text)

    def _fname(self, fid: str | None) -> str:
        if not fid:
            return "outside"
        if fid.startswith("$"):
            for i in self.rep.items:
                if i.id == fid:
                    return f"“{i.text}” (new)"
            return fid
        o = self.m.obj(fid)
        return f"“{o.get('name')}”" if o else fid

    def _ends(self, rows: list[dict], j: int, src: Lifeline | None, dst: Lifeline | None, si: dict | None,
              di: dict | None, functional: bool, fallback: bool = True) -> tuple[str | None, str | None]:
        """The functions a new exchange connects: on a function's lifeline the function itself; on a component's,
        the last 'does' of the sender before the message, and the receiver's first 'does' after it."""
        if functional:
            return (si or {}).get("instance"), (di or {}).get("instance")
        sf = df = None
        if src is not None:
            lane = self.sc.lifelines.index(src)
            here = rows[j].get("path") or ()
            for r in reversed(rows[:j]):
                p = r.get("path") or ()
                if r["k"] == "state" and here[:len(p)] == p and r["lifeline"] == lane and r["what"] == "does" \
                        and r.get("resolved"):  # earlier on the way here, not in a sibling branch
                    sf = r["resolved"]
                    break
            if sf is None and fallback and si and not str(si.get("element")).startswith("$"):
                alloc = _refs(self.m.obj(si["element"]), "allocatedFunctions")
                if len(alloc) == 1:
                    sf = alloc[0]["id"]
        if dst is not None:
            lane = self.sc.lifelines.index(dst)
            for r in rows[j + 1:]:
                if r["k"] == "state" and r["lifeline"] == lane and r["what"] == "does" and r.get("resolved"):
                    df = r["resolved"]
                    break
                if r["k"] == "end" and r.get("exec") == rows[j].get("opens"):
                    break
                if r["k"] == "message" and lane in (r["from"], r["to"]):
                    break
            if df is None and fallback and di and not str(di.get("element")).startswith("$"):
                alloc = _refs(self.m.obj(di["element"]), "allocatedFunctions")
                if len(alloc) == 1:
                    df = alloc[0]["id"]
        return sf, df

    def _function_of_port(self, port: dict | None) -> str | None:
        if not port:
            return None
        o = self.m.obj(port["id"])
        if o is None:
            return None
        if o.get("type") in FUNCTION_TYPES or (o.get("type") or "").endswith("Function"):
            return o["id"]
        path = o.get("path") or []
        return path[-2]["id"] if len(path) >= 2 else None

    def _component_of_end(self, end: dict | None) -> set[str]:
        if not end:
            return set()
        o = self.m.obj(end["id"])
        if o is None:
            return set()
        if o.get("type") == "Part":
            return {t["id"] for t in _refs(o, "abstractType")} | {o["id"]}
        if "Port" in (o.get("type") or ""):
            path = o.get("path") or []
            return {path[-2]["id"]} if len(path) >= 2 else set()
        return {o["id"]}

    def _connects(self, ex: dict, si: dict | None, di: dict | None, functional: bool, reverse: bool) -> bool:
        if reverse:
            si, di = di, si
        if ex.get("type") == "FunctionalExchange":
            sfn = self._function_of_port((_refs(ex, "source") or [None])[0])
            dfn = self._function_of_port((_refs(ex, "target") or [None])[0])

            def ok(fn: str | None, info: dict | None) -> bool:
                if info is None:
                    return True  # found / lost: outside
                if fn is None or str(info.get("element")).startswith("$"):
                    return False
                if functional:
                    if fn == info["instance"]:
                        return True
                    o = self.m.obj(fn)  # the lifeline's function contains the exchange's end
                    return any(p.get("id") == info["instance"] for p in (o or {}).get("path", []))
                return info["element"] in {x["id"] for x in _refs(self.m.obj(fn), "allocationBlocks")}
            return ok(sfn, si) and ok(dfn, di)
        if ex.get("type") in ("ComponentExchange", "CommunicationMean"):
            a = self._component_of_end((_refs(ex, "source") or [None])[0])
            b = self._component_of_end((_refs(ex, "target") or [None])[0])
            s = {(si or {}).get("element"), (si or {}).get("instance")} - {None}
            d = {(di or {}).get("element"), (di or {}).get("instance")} - {None}
            return bool((a & s and b & d) or (a & d and b & s)) or (not si and bool(b & d)) or (not di and bool(a & s))
        return False

    def _items(self, m: Message, ex: dict | None, text: str) -> None:
        layer = self.rep.layer
        allowed = {x["id"] for x in _refs(ex, "exchangedItems")} if ex else None
        for name, pin in m.items:
            if pin:
                o = self.pinned(pin, {"ExchangeItem"}, "item", m.line, name)
                if o is None:
                    continue
                hits = [o]
            else:
                hits, _ = self.named(name, "ExchangeItem", layer)
            if len(hits) > 1:
                self.item(m.line, "item", name, "error",
                          detail="several exchange items of this name: pin one with @<id>")
            elif hits:
                h = hits[0]
                note = "" if allowed is None or h["id"] in allowed else "not among the exchange's items"
                self.item(m.line, "item", name, "resolved" if not note else "warning", h["id"], "ExchangeItem", note)
            else:
                key = ("item", name)
                if key not in self.created:
                    pkg = self.first_by_path("InterfacePkg" if layer != "OA" else "DataPkg", layer)
                    ref = self.ref("ei")
                    self.created[key] = "$" + ref
                    self.item(m.line, "item", name, "create", "$" + ref, "ExchangeItem",
                              f"new, in {pkg.get('name') if pkg else '?'}",
                              create={"op": "create", "ref": ref, "parent": pkg["id"] if pkg else None,
                                      "type": "Exchange Item", "name": name})

    def scenario_ref(self, row: dict) -> None:
        r: Ref = row["node"]
        if r.pin:
            o = self.pinned(r.pin, {"Scenario"}, "ref", r.line, r.name)
            if o:
                row["resolved"] = o["id"]
                self.item(r.line, "ref", r.name, "resolved", o["id"], "Scenario", _path(o))
            return
        hits, _ = self.named(r.name, "Scenario", self.rep.layer)
        if len(hits) == 1:
            row["resolved"] = hits[0]["id"]
            self.item(r.line, "ref", r.name, "resolved", hits[0]["id"], "Scenario", hits[0].get("path") or "")
        elif hits:
            self.item(r.line, "ref", r.name, "error",
                      detail="several scenarios of this name: pin one with @<id>: " + ", ".join(h["id"] for h in hits))
        else:
            self.item(r.line, "ref", r.name, "error", detail="no scenario of this name (references are not created)")


def validate(sc: Scenario, model: Model, parse_diags: list[Diagnostic] | None = None) -> Report:
    """Resolve every name of the scenario against the model and check the structure. Never changes the model."""
    res = _Resolver(sc, model)
    for d in parse_diags or []:
        res.item(d.line, "syntax", "", "error" if d.severity == "error" else "warning", detail=d.message)
    rows, diags = events(sc)
    res.rep.rows = rows
    for d in diags:
        res.item(d.line, "structure", "", d.severity, detail=d.message)
    res.capability()
    for ll in sc.lifelines:
        res.lifeline(ll)
    res.involvements()
    for j, r in enumerate(rows):
        if r["k"] == "state":
            res.state(r)
    for j, r in enumerate(rows):
        if r["k"] == "message":
            res.message(rows, j)
        elif r["k"] == "ref":
            res.scenario_ref(r)
    used = {x for r in rows for x in (r.get("from"), r.get("to"), r.get("lifeline")) if x is not None}
    used |= {c for r in rows if r["k"] in ("open", "ref") for c in r["covers"]}
    for i, ll in enumerate(sc.lifelines):
        if i not in used:
            res.item(ll.line, "lifeline", ll.name or ll.alias, "warning", detail="declared but not used")
    res.rep.items.sort(key=lambda i: (i.line or 0))
    return res.rep


def check(text: str, model: Model) -> tuple[Scenario, Report]:
    """parse + validate."""
    sc, diags = parse(text)
    return sc, validate(sc, model, diags)


# ------------------------------------------------------------------------------------------------ compiler

#: what one scenario may build (the text may come from a language model; a public sandbox lowers them)
MAX_EVENTS = 120  # messages, states, fragments, operands, references
MAX_CREATES = 40  # model elements and relations created for it
#: what the builder does with Capella's own scenario tools (ES at SA/LA/PA); anything else is refused at compile time
BUILDABLE = ("ES",)
#: the lifeline tools: one lifeline for one existing part, appended at the right (the order of the text)
LIFELINE_TOOL = {"actor": "add.multiple.lifelines.for.an.existing.actor",
                 "system": "add.multiple.lifelines.for.an.existing.component",
                 "component": "add.multiple.lifelines.for.an.existing.component"}
#: operators with their own tool; the others go through "Other Combined Fragment" (operator picked by name)
FRAGMENT_TOOL = {"alt": "alt", "loop": "loop", "par": "par"}
STATE_TOOL = {"does": "allocated.function", "mode": "state.mode", "state": "state.mode"}
MESSAGE_TOOL = {"FunctionalExchange": "functional.exchange", "ComponentExchange": "component.exchange"}


def compile(sc: Scenario, rep: Report, max_events: int = MAX_EVENTS, max_creates: int = MAX_CREATES) -> dict:
    """A validated scenario -> ordered steps that run on the puppet as it is (build()):

    1. model elements and relations: the assistant's step kinds (create: Capella's "Add Capella Element"; link:
       /link allocates / involves; connect: /connect functional_exchange), $refs between them;
    2. the scenario with its diagram (the home screen's activity: /createDiagram activity=, one command), its pre-
       and postcondition (/scenarioCondition);
    3. lifelines left to right (Capella's "add a lifeline for an existing actor / component" tool, appended);
    4. every event in time order through Capella's own sequence tools (/tool with after= the event it follows,
       cover= the lifelines of a fragment, pick= the exchange / function / mode / operator Capella's dialog asks
       for); a message starts from the sender's innermost open execution and lands on the receiver's;
       operand guards with /scenarioCondition.

    Refs: $L_<alias> lifelines, $x<n> executions, $m<k> messages, $s<k> states, $cf<k> fragments (and
    $cf<k>.op<i> operands). "after" is the event the new one follows (None: the start)."""
    if not rep.ok:
        return {"ok": False, "steps": [], "errors": [str(Diagnostic(i.line, i.detail or i.text)) for i in rep.errors]}
    errors: list[str] = []
    if sc.kind not in BUILDABLE:
        errors.append(str(Diagnostic(sc.line, f"building a {sc.kind} is not supported yet (only "
                                              f"{', '.join(BUILDABLE)})")))
    steps: list[dict] = []

    def add(s: dict) -> None:
        steps.append({"n": len(steps) + 1, **s})

    # 1. model elements, then allocations, exchanges, involvements
    order = {"create": 0, "allocates": 1, "connect": 2, "involves": 3}
    creates = [i for i in rep.items if i.status == "create" and i.create]
    creates.sort(key=lambda i: order.get(i.create.get("relation") or i.create["op"], 4))
    for i in creates:
        add({**i.create, "why": f"line {i.line}: {i.what} “{i.text}”", "line": i.line})
    if len(steps) > max_creates:
        errors.append(f"the scenario needs {len(steps)} new elements and relations; at most {max_creates}")
    # 2. the scenario and its diagram
    layer = rep.layer or "SA"
    add({"op": "scenario", "ref": "sc", "capability": rep.capability, "kind": sc.kind, "name": sc.name,
         "activity": SCENARIO_ACTIVITY.get((sc.kind, layer)), "why": f"{sc.kind} “{sc.name}” in “{sc.capability}”",
         "line": sc.line})
    for w in ("pre", "post"):
        if getattr(sc, w):
            add({"op": "condition", "target": "$sc", "which": w, "text": getattr(sc, w)})
    # 3. lifelines, left to right
    lane_ref: dict[int, str] = {}
    for k, ll in enumerate(sc.lifelines):
        info = rep.lifelines.get(ll.alias) or {}
        lane_ref[k] = f"$L_{ll.alias}"
        add({"op": "lifeline", "ref": f"L_{ll.alias}", "lane": k, "role": ll.role, "tool": LIFELINE_TOOL.get(ll.role),
             "instance": info.get("instance"), "element": info.get("element"), "line": ll.line,
             "why": f"lifeline {ll.alias}"})
    # 4. events in time order
    anchor: str | None = None
    stacks: dict[int, list[int]] = {}  # lane -> open executions (innermost last)
    frags: list[str] = []
    events_n = 0

    def top(lane: int | None) -> str | None:
        st = stacks.get(lane) if lane is not None else None
        return f"$x{st[-1]}" if st else None

    for k, r in enumerate(rep.rows, 1):
        kind = r["k"]
        if kind in ("message", "state", "open", "operand", "ref"):
            events_n += 1
        if kind == "message":
            node: Message = r["node"]
            why = None
            if r["kind"] != "async":
                why = f"{r['kind']} messages (only asynchronous ones: ->)"
            elif r["from"] is None or r["to"] is None:
                why = "found and lost messages (? as sender or receiver)"
            elif node.no_exec:
                why = "a message without an execution"
            elif r.get("resolved") is None:
                why = "a message without an exchange"
            elif node.items:
                why = "exchange items on a message (carrying)"
            if why:
                errors.append(str(Diagnostic(r["line"], f"building {why} is not supported yet")))
                continue
            ref = f"m{k}"
            add({"op": "message", "ref": ref, "line": r["line"], "name": r["name"], "via": node.via, "kind": r["kind"],
                 "tool": MESSAGE_TOOL.get(r.get("exchange_type") or "FunctionalExchange", "functional.exchange"),
                 "exchange": r.get("resolved"), "from": lane_ref[r["from"]], "to": lane_ref[r["to"]],
                 "fromExec": top(r["from"]), "toExec": top(r["to"]),
                 "opens": f"x{r['opens']}" if r["opens"] is not None else None, "after": anchor})
            if r["opens"] is not None:
                stacks.setdefault(r["to"], []).append(r["opens"])
            anchor = f"${ref}"
        elif kind == "end":
            st = stacks.get(r["lifeline"], [])
            if r["exec"] in st:
                st.remove(r["exec"])
            anchor = f"$x{r['exec']}"
        elif kind == "start":
            errors.append(str(Diagnostic(r["line"], "building 'start' (an execution without a message) is not "
                                                    "supported yet")))
        elif kind == "state":
            ref = f"s{k}"
            add({"op": "state", "ref": ref, "line": r["line"], "what": r["what"], "name": r["name"],
                 "tool": STATE_TOOL[r["what"]], "element": r.get("resolved"), "lifeline": lane_ref[r["lifeline"]],
                 "on": top(r["lifeline"]), "after": anchor})
            anchor = f"${ref}"
        elif kind == "open":
            ref = f"cf{k}"
            fr: Fragment = r["node"]
            add({"op": "fragment", "ref": ref, "line": r["line"], "operator": r["op"],
                 "tool": FRAGMENT_TOOL.get(r["op"], "other.combined.fragment"),
                 "covers": [lane_ref[c] for c in r["covers"]], "guard": fr.operands[0].guard, "after": anchor})
            frags.append(ref)
        elif kind == "operand":
            ref = f"{frags[-1]}.op{r['index']}"
            if r["index"] > 0:
                add({"op": "operand", "ref": ref, "line": r["line"], "fragment": f"${frags[-1]}",
                     "guard": r["guard"]})
            anchor = f"${ref}"
        elif kind == "close":
            anchor = f"${frags.pop()}"
        elif kind == "ref":
            ref = f"iu{k}"
            add({"op": "ref", "ref": ref, "line": r["line"], "scenario": r.get("resolved"), "tool": "reference",
                 "covers": [lane_ref[c] for c in r["covers"]], "after": anchor})
            anchor = f"${ref}"
    if events_n > max_events:
        errors.append(f"the scenario has {events_n} events; at most {max_events}")
    if errors:
        return {"ok": False, "steps": steps, "errors": errors}
    return {"ok": True, "steps": steps, "missing": [], "applicable": True,
            "counts": {"steps": len(steps), "events": events_n,
                       "creates": sum(1 for x in steps if x["op"] in ("create", "link", "connect"))}}


def steps_text(compiled: dict) -> str:
    """Compiled steps, one line each (for a human: the plan card, the command line)."""
    out = []
    for s in compiled.get("steps", []):
        op = s["op"]
        if op == "create":
            what = f"create {s['type']} “{s['name']}” under {s.get('parent') or '?'}"
        elif op == "link":
            what = f"{s['relation']} {s['source']} → {s['target']}" + (" (if not yet)" if s.get("optional") else "")
        elif op == "connect":
            what = f"{s['kind']} “{s.get('name')}” {s['source']} → {s['target']}"
        elif op == "scenario":
            what = f"new {s['kind']} “{s['name']}” with its diagram in {s['capability']}"
        elif op == "condition":
            what = f"{s['which']}condition “{s['text']}”"
        elif op == "lifeline":
            what = f"lifeline {s['ref'][2:]} for {s.get('instance') or s.get('element')} ({s['role']})"
        elif op == "message":
            what = (f"message “{s['name']}” {s['from']}{'/' + s['fromExec'] if s.get('fromExec') else ''} → "
                    f"{s['to']}{'/' + s['toExec'] if s.get('toExec') else ''} carrying {s['exchange']}"
                    + (f", opens ${s['opens']}" if s.get("opens") else ""))
        elif op == "state":
            what = f"{s['lifeline']}{'/' + s['on'] if s.get('on') else ''} {s['what']} “{s['name']}” ({s['element']})"
        elif op == "fragment":
            what = f"{s['operator']} over {', '.join(s['covers'])}" + (f" [{s['guard']}]" if s.get("guard") else "")
        elif op == "operand":
            what = f"next operand of {s['fragment']}" + (f" [{s['guard']}]" if s.get("guard") else "")
        elif op == "ref":
            what = f"reference to {s['scenario']} over {', '.join(s['covers'])}"
        else:
            what = json.dumps(s, ensure_ascii=False)
        after = f" after {s['after']}" if s.get("after") else (" at the start" if op in (
            "message", "state", "fragment", "ref") else "")
        out.append(f"{s['n']:>3}. {('$' + s['ref'] + ' = ') if s.get('ref') else ''}{what}{after}")
    for e in compiled.get("errors") or []:
        out.append("error: " + e)
    return "\n".join(out)


# ------------------------------------------------------------------------------------------------ builder


class BuildError(RuntimeError):
    """A step failed; .results says how far the build got."""

    def __init__(self, message: str, results: list[dict], uid: str | None = None, scenario: str | None = None):
        super().__init__(message)
        self.results = results
        self.uid, self.scenario = uid, scenario  # what was built before the failure (undo removes it)


def build(compiled: dict, call: Callable[..., Any], create: Callable[[str, str, str], str]) -> dict:
    """Run compiled steps against the puppet, in order, each an ordinary attributed operation (so each is one
    change-feed entry, undone per user; the backend groups them for one undo).

    call(method, route, body=None, **params) -> JSON: a puppet route as the user (body as JSON).
    create(parent, type, name) -> id: Capella's "Add Capella Element" (the tool adapter's create).
    Returns {uid, scenario, refs, results}; raises BuildError at the first step that fails."""
    if not compiled.get("ok"):
        raise BuildError("; ".join(compiled.get("errors") or ["not compiled"]), [])
    refs: dict[str, Any] = {}
    results: list[dict] = []
    st: dict[str, Any] = {"uid": None, "scenario": None}

    def res(x: Any) -> Any:
        if isinstance(x, str) and x.startswith("$"):
            v = refs.get(x[1:])
            if v is None:
                raise RuntimeError(f"{x} is not known (an earlier step did not make it)")
            return v["id"] if isinstance(v, dict) else v
        return x

    def outline() -> dict:
        return call("GET", "/scenario", uid=st["uid"])

    def view(x: str) -> str:
        v = refs.get(x[1:]) if x else None
        if not isinstance(v, dict) or not v.get("view"):
            raise RuntimeError(f"no view of {x} on the diagram")
        return v["view"]

    def tool(**p: Any) -> dict:
        q = {k: (",".join(v) if isinstance(v, list) else v) for k, v in p.items() if v not in (None, [], "")}
        r = call("POST", "/tool", uid=st["uid"], **q)
        if not r.get("executed"):
            asked = [i for i in r.get("interactions") or [] if i.get("type") == "dialog"]
            raise RuntimeError(f"Capella's tool {p.get('tool')} did not run" + (
                f" ({asked[0].get('title')}: {asked[0].get('action')}; offered: "
                f"{', '.join(str(a.get('name')) for a in asked[0].get('available') or [])[:300]})" if asked else ""))
        return r

    def new_rows(before: set[str], kinds: tuple[str, ...]) -> list[dict]:
        return [x for x in outline().get("rows", []) if x.get("k") in kinds and x.get("id") not in before]

    def row_ids() -> set[str]:
        return {x.get("id") for x in outline().get("rows", [])}

    for s in compiled["steps"]:
        op = s["op"]
        out: dict[str, Any] = {"n": s["n"], "op": op, "ok": True}
        try:
            if op == "create":
                new = create(res(s["parent"]), s["type"], s["name"])
                refs[s["ref"]] = new
                out["id"] = new
            elif op == "link":
                try:
                    r = call("POST", "/link", {"relation": s["relation"], "source": res(s["source"]),
                                               "target": res(s["target"])})
                    out["id"] = r.get("link")
                except Exception as e:  # noqa: BLE001
                    if not (s.get("optional") and getattr(e, "status_code", None) == 409):
                        raise
                    out["skipped"] = "there already"
            elif op == "connect":
                r = call("POST", "/connect", {"kind": s["kind"], "source": res(s["source"]),
                                              "target": res(s["target"]), "name": s.get("name")})
                refs[s["ref"]] = r["id"]
                out["id"] = r["id"]
            elif op == "scenario":
                r = call("POST", "/createDiagram", activity=s["activity"], id=res(s["capability"]), name=s["name"])
                st["uid"] = r["uid"]
                o = outline()
                st["scenario"] = o["id"]
                refs["sc"] = o["id"]
                out.update(id=o["id"], diagram=r["uid"])
                # Capella puts the system's lifeline on a new exchange scenario; the text decides the lanes, so it
                # goes (the lifeline steps append each lifeline in the text's order)
                for ll in o.get("lifelines") or []:
                    call("POST", "/delete", uid=st["uid"], element=ll["views"][0], fromModel="true")
            elif op == "condition":
                call("POST", "/scenarioCondition", {"id": res(s["target"]), "which": s["which"], "text": s["text"]})
                out["id"] = res(s["target"])
            elif op == "lifeline":
                inst = s.get("instance")
                if not inst or inst.startswith("$"):
                    el = res(s["element"])  # a new component or actor: Capella made its part with it
                    o = call("GET", "/object", id=el)
                    parts = [t["id"] for r in o.get("references", []) if r["name"] in ("representingParts",
                                                                                       "typedElements")
                             for t in r.get("targets") or []]
                    if not parts:
                        raise RuntimeError(f"{o.get('name')} has no part to show as a lifeline")
                    inst = parts[0]
                tool(tool=s["tool"], pick=[inst])
                lls = outline().get("lifelines") or []
                mine = lls[s["lane"]] if s["lane"] < len(lls) else None
                if mine is None or (mine.get("instance") or {}).get("id") != inst:
                    raise RuntimeError(f"the lifeline did not land as lane {s['lane'] + 1}")
                refs[s["ref"]] = {"id": mine["id"], "view": mine["views"][1]}
                out["id"] = mine["id"]
            elif op == "message":
                before = row_ids()
                src = view(s["fromExec"]) if s.get("fromExec") else view(s["from"])
                tgt = view(s["toExec"]) if s.get("toExec") else view(s["to"])
                tool(tool=s["tool"], source=src, target=tgt, pick=[res(s["exchange"])], after=res(s.get("after")))
                new = new_rows(before, ("message",))
                if len(new) != 1:
                    raise RuntimeError(f"expected one new message, found {len(new)}")
                m = new[0]
                if (m.get("exchange") or {}).get("id") != res(s["exchange"]):
                    raise RuntimeError(f"the message carries {(m.get('exchange') or {}).get('name')}, not the exchange "
                                       "meant")
                refs[s["ref"]] = m["id"]
                if s.get("name") and m.get("name") != s["name"]:  # Capella names it after the exchange ("via")
                    call("POST", "/set", {"id": m["id"], "feature": "name", "value": s["name"], "force": True})
                if s.get("opens"):
                    ex = (m.get("opens") or [None])[0]
                    if not ex:
                        raise RuntimeError("Capella opened no execution for the message")
                    refs[s["opens"]] = {"id": ex["execution"], "view": (ex.get("views") or [None])[0]}
                out["id"] = m["id"]
            elif op == "state":
                before = row_ids()
                on = view(s["on"]) if s.get("on") else view(s["lifeline"])
                tool(tool=s["tool"], container=on, pick=[res(s["element"])], after=res(s.get("after")))
                new = new_rows(before, ("state",))
                if len(new) != 1:
                    raise RuntimeError(f"expected one new state fragment, found {len(new)}")
                refs[s["ref"]] = new[0]["id"]
                out["id"] = new[0]["id"]
            elif op == "fragment":
                covers = [res(c) for c in s["covers"]]
                r = tool(tool=s["tool"], cover=covers, after=res(s.get("after")),
                         pick=[s["operator"].upper()] if s["tool"] == "other.combined.fragment" else None)
                cf = next((a["targetId"] for a in r.get("added", []) if a.get("targetType") == "CombinedFragment"),
                          None)
                op0 = next((a["targetId"] for a in r.get("added", []) if a.get("targetType") == "InteractionOperand"),
                           None)
                if not cf or not op0:
                    raise RuntimeError("Capella made no combined fragment with an operand")
                cview = next((x.get("views") or [None])[0] for x in outline().get("rows", [])
                             if x.get("k") == "open" and x.get("id") == cf)
                refs[s["ref"]] = {"id": cf, "view": cview}
                refs[s["ref"] + ".op0"] = op0
                if s.get("guard") is not None:
                    call("POST", "/scenarioCondition", {"id": op0, "which": "guard", "text": s["guard"]})
                out["id"] = cf
            elif op == "operand":
                r = tool(tool="operand", container=view(s["fragment"]))
                new = next((a["targetId"] for a in r.get("added", []) if a.get("targetType") == "InteractionOperand"),
                           None)
                if not new:
                    raise RuntimeError("Capella made no operand")
                refs[s["ref"]] = new
                if s.get("guard") is not None:
                    call("POST", "/scenarioCondition", {"id": new, "which": "guard", "text": s["guard"]})
                out["id"] = new
            elif op == "ref":
                r = tool(tool=s["tool"], cover=[res(c) for c in s["covers"]], pick=[res(s["scenario"])],
                         after=res(s.get("after")))
                iu = next((a["targetId"] for a in r.get("added", []) if a.get("targetType") == "InteractionUse"),
                          None)
                if not iu:
                    raise RuntimeError("Capella made no reference")
                refs[s["ref"]] = iu
                out["id"] = iu
            else:
                raise RuntimeError(f"unknown step {op}")
        except Exception as e:  # noqa: BLE001 - reported with the step
            out.update(ok=False, error=(getattr(e, "detail", None) or str(e))[:400])
            results.append(out)
            raise BuildError(f"step {s['n']} ({op}{', line ' + str(s['line']) if s.get('line') else ''}): "
                             f"{out['error']}", results, st["uid"], st["scenario"]) from e
        results.append(out)
    if st["uid"]:
        _tidy(call, st["uid"])
    return {"uid": st["uid"], "scenario": st["scenario"],
            "refs": {k: (v["id"] if isinstance(v, dict) else v) for k, v in refs.items()}, "results": results}


def _tidy(call: Callable[..., Any], uid: str) -> None:
    """Capella puts the pre- and postcondition boxes on top of each other in the corner, over the first lifeline:
    move them right of the lifelines, the precondition at the top, the postcondition at the bottom. Cosmetic: a
    failure is ignored."""
    try:
        m = call("GET", "/svgmap", uid=uid)
        ox, oy = (m.get("origin") or [0, 0])[:2]
        els = [e for e in m.get("elements", []) if e.get("box")]
        lanes = [e["box"] for e in els if e.get("type") == "InstanceRole" and e.get("depth") == 0]
        conds = [e for e in els if e.get("type") == "Constraint" and e.get("depth") == 0
                 and str(e.get("name") or "").startswith(("pre:", "post:"))]
        if not lanes or not conds:
            return
        right = max(b[0] + b[2] for b in lanes) + 30
        top = min(b[1] for b in lanes)
        bottom = max(e["box"][1] + e["box"][3] for e in els)
        nodes = {}
        for e in conds:
            y = top if e["name"].startswith("pre:") else max(top + 80, bottom - 60)
            nodes[e["uid"]] = {"x": right + ox, "y": y + oy, "w": 200, "h": 60}
        call("POST", "/move", {"nodes": nodes}, uid=uid)
    except Exception:  # noqa: BLE001 - the scenario is built; this is only where two boxes stand
        pass


def canonical(sc: Scenario, aliases: list[str] | None = None, layer: str | None = None) -> str:
    """A scenario's text without what does not change its meaning: pins, comments, layout, the lifelines' short
    names (aliases: the other text's, by lane), an 'over' that says what the text implies anyway, and at SA
    'component' for the system (System Analysis has one non-actor component: the system)."""
    import copy
    c = copy.deepcopy(sc)
    if (layer or c.layer) == "SA":
        for ll in c.lifelines:
            if ll.role == "component":
                ll.role = "system"
    rename = {}
    if aliases and len(aliases) == len(c.lifelines):
        rename = {ll.alias: a for ll, a in zip(c.lifelines, aliases)}
        for ll in c.lifelines:
            ll.alias = rename[ll.alias]
    c.cap_pin = None
    for ll in c.lifelines:
        ll.pin = None

    def fix(items: list) -> None:
        for it in items:
            if isinstance(it, Message):
                it.pin = it.via_pin = None
                it.src = rename.get(it.src, it.src) if it.src else None
                it.dst = rename.get(it.dst, it.dst) if it.dst else None
                it.items = [(n, None) for n, _ in it.items]
            elif isinstance(it, (State, End, Start)):
                it.lifeline = rename.get(it.lifeline, it.lifeline)
                if isinstance(it, State):
                    it.pin = None
            elif isinstance(it, Ref):
                it.pin = None
                it.over = [rename.get(x, x) for x in it.over] if it.over else it.over
            elif isinstance(it, Fragment):
                for op in it.operands:
                    fix(op.body)
                if it.over:
                    it.over = [rename.get(x, x) for x in it.over]
                    implied = Fragment(it.op, it.operands, None)
                    if _covers(c, it) == _covers(c, implied):
                        it.over = None
    fix(c.body)
    return render(c)


def verify(model: Model, uid: str, text: str) -> dict:
    """The scenario now in the model (export) against the text it was built from: the same scenario when both
    read the same but for pins, comments, layout and short names. {ok, identical, same_events, diffs, exported}."""
    ex = export(model, uid, "none")
    src, sd = parse(text)
    got, gd = parse(ex["text"])
    rep = validate(src, model, sd)  # resolves names (e.g. the unnamed system) as the build did
    want = canonical(src, layer=rep.layer)
    have = canonical(got, [ll.alias for ll in src.lifelines], rep.layer)
    lines_w, lines_h = want.splitlines(), have.splitlines()
    diffs = [f"line {i + 1}: text {a!r} / model {b!r}" for i, (a, b) in enumerate(zip(lines_w, lines_h)) if a != b]
    if len(lines_w) != len(lines_h):
        diffs.append(f"the text has {len(lines_w)} lines, the model's {len(lines_h)}")
    ev = diff_events(normalize_outline(ex["outline"]), normalize_events(rep.rows))
    return {"ok": not diffs and not ev, "identical": not diffs, "same_events": not ev, "diffs": diffs[:12],
            "event_diffs": ev, "exported": ex["text"], "notes": ex["diagnostics"]}


# ------------------------------------------------------------------------------------------------ round trip


def normalize_outline(outline: dict, kind_of_state: Callable[[str | None], str] = _what) -> list[tuple]:
    """The puppet's /scenario rows as comparable tuples (names, lanes, execution pairing; no ids or views)."""
    out: list[tuple] = []
    num: dict[str, int] = {}

    def n(e: str) -> int:
        if e not in num:
            num[e] = len(num) + 1
        return num[e]

    for r in outline.get("rows", []):
        k = r.get("k")
        if k == "message":
            ex = r.get("exchange") or {}
            opens = r.get("opens") or []
            closes = r.get("closes") or []
            kind = r.get("kind") if r.get("kind") != "unset" else "async"
            out.append(("message", kind, r.get("from"), r.get("to"), r.get("name"), ex.get("name"),
                        tuple((i or {}).get("name") for i in r.get("items") or []),
                        n(opens[0]["execution"]) if opens else None, n(closes[0]["execution"]) if closes else None))
        elif k == "state":
            out.append(("state", kind_of_state(r.get("kind")), (r.get("what") or {}).get("name"), r.get("lifeline")))
        elif k == "end":
            out.append(("end", r.get("lifeline"), n(r["id"])))
        elif k == "start":
            out.append(("start", r.get("lifeline"), n(r["id"])))
        elif k == "open":
            out.append(("open", r.get("op"), tuple(sorted(set(r.get("covers") or [])))))
        elif k == "operand":
            out.append(("operand", r.get("guard")))
        elif k == "close":
            out.append(("close",))
        elif k == "ref":
            out.append(("ref", (r.get("scenario") or {}).get("name"), tuple(sorted(set(r.get("covers") or [])))))
    return out


def normalize_events(rows: list[dict]) -> list[tuple]:
    out: list[tuple] = []
    num: dict[int, int] = {}

    def n(e: int) -> int:
        if e not in num:
            num[e] = len(num) + 1
        return num[e]

    for r in rows:
        k = r["k"]
        if k == "message":
            out.append(("message", r["kind"], r["from"], r["to"], r["name"], r["exchange"], tuple(r["items"]),
                        n(r["opens"]) if r["opens"] is not None else None,
                        n(r["closes"]) if r["closes"] is not None else None))
        elif k == "state":
            out.append(("state", r["what"], r["name"], r["lifeline"]))
        elif k == "end":
            out.append(("end", r["lifeline"], n(r["exec"])))
        elif k == "start":
            out.append(("start", r["lifeline"], n(r["exec"])))
        elif k == "open":
            out.append(("open", r["op"], tuple(r["covers"])))
        elif k == "operand":
            out.append(("operand", r["guard"]))
        elif k == "close":
            out.append(("close",))
        elif k == "ref":
            out.append(("ref", r["name"], tuple(r["covers"])))
    return out


def diff_events(a: list[tuple], b: list[tuple]) -> list[str]:
    """Where two event lists differ (empty: the same scenario)."""
    out = []
    for i in range(max(len(a), len(b))):
        x = a[i] if i < len(a) else None
        y = b[i] if i < len(b) else None
        if x != y:
            out.append(f"event {i + 1}: model {x} / text {y}")
            if len(out) >= 10:
                out.append("…")
                break
    return out


def export(model: Model, uid: str, pins: str = "auto") -> dict:
    """An existing scenario diagram as text. pins: "auto" pins (@id) only what its name would not resolve to,
    "all" pins every element, "none" none. Returns {text, diagnostics, report?}."""
    outline = model.outline(uid)
    so = model.obj(outline.get("id")) or {}
    path = so.get("path") or []
    layer = _layer_of_path(path)
    cap = path[-2] if len(path) >= 2 else None
    actors = set()
    for ll in outline.get("lifelines", []):
        t = (ll.get("type") or {}).get("id")
        if t and _attr(model.obj(t), "actor") == "true":
            actors.add(t)
    sc, diags = from_outline(outline, cap, layer, actors)
    if pins in ("auto", "all"):
        _pin_ids(sc, model, pins == "all")
    text = render(sc)
    parsed, pdiags = parse(text)  # the report's line numbers are the text's
    return {"text": text, "diagnostics": [str(d) for d in diags], "outline": outline, "ast": sc,
            "report": validate(parsed, model, pdiags) if pins in ("auto", "all") else None}


def _pin_ids(sc: Scenario, model: Model, everything: bool) -> None:
    """Pin the elements whose names do not resolve to them (in context), by resolving the unpinned text."""
    if everything:
        sc.cap_pin = sc.orig_capability
        for ll in sc.lifelines:
            ll.pin = ll.orig
        for it in _walk(sc.body):
            if isinstance(it, Message):
                if it.via:
                    it.via_pin = it.orig
                else:
                    it.pin = it.orig
                it.items = [(n, p or o) for (n, p), o in zip(it.items, it.orig_items)]
            elif isinstance(it, (State, Ref)):
                it.pin = it.orig
        return
    rep = validate(sc, model)
    if sc.orig_capability and rep.capability != sc.orig_capability:
        sc.cap_pin = sc.orig_capability
    for ll in sc.lifelines:
        got = rep.lifelines.get(ll.alias) or {}
        if ll.orig and ll.orig not in (got.get("instance"), got.get("element")):
            ll.pin = ll.orig
    if any(ll.pin for ll in sc.lifelines) or sc.cap_pin:
        rep = validate(sc, model)  # names in context (allocations) depend on the lifelines
    for r in rep.rows:
        node = r.get("node")
        if isinstance(node, Message) and node.orig and r.get("resolved") != node.orig:
            if node.via:
                node.via_pin = node.orig
            else:
                node.pin = node.orig
        elif isinstance(node, (State, Ref)) and node.orig and r.get("resolved") != node.orig:
            node.pin = node.orig


def _walk(items: list):
    for it in items:
        yield it
        if isinstance(it, Fragment):
            for op in it.operands:
                yield from _walk(op.body)


def round_trip(model: Model, uid: str, pins: str = "auto") -> dict:
    """export -> parse -> validate -> re-render, and compare with the model's own event list."""
    ex = export(model, uid, pins)
    text = ex["text"]
    sc, diags = parse(text)
    rep = validate(sc, model, diags)
    rows = rep.rows
    again = render(sc)
    diffs = diff_events(normalize_outline(ex["outline"]), normalize_events(rows))
    # every element resolved to the one the scenario uses
    wrong = []
    orig_rows = [r for r in rows]
    oa, _ = from_outline(ex["outline"])  # ids in the same order as the parsed rows
    o_rows, _ = events(oa)
    for r, o in zip(orig_rows, o_rows):
        node = o.get("node")
        if isinstance(node, (Message, State, Ref)) and node.orig and r.get("resolved") \
                and r.get("resolved") != node.orig:
            wrong.append(f"line {r['line']}: resolved to {r.get('resolved')}, the scenario uses {node.orig}")
    for ll, oll in zip(sc.lifelines, oa.lifelines):
        got = rep.lifelines.get(ll.alias) or {}
        if oll.orig and oll.orig not in (got.get("instance"), got.get("element")):
            wrong.append(f"lifeline {ll.alias}: resolved to {got.get('instance')}, the scenario uses {oll.orig}")
    return {"uid": uid, "name": ex["outline"].get("name"), "text": text, "identical": again == text,
            "same_events": not diffs, "diffs": diffs, "ok": rep.ok, "errors": [i.as_dict() for i in rep.errors],
            "creates": [i.as_dict() for i in rep.items if i.status == "create" and i.what != "scenario"],
            "wrong": wrong, "export_notes": ex["diagnostics"], "counts": rep.counts()}


# ------------------------------------------------------------------------------------------------ command line


def main(argv: list[str] | None = None) -> int:
    """python -m benchwrap.scenario_dsl [--base URL] export <uid> | check <file> | roundtrip [uid...]"""
    import argparse
    import sys
    ap = argparse.ArgumentParser(prog="scenario_dsl")
    ap.add_argument("--base", default="http://localhost:8711")
    ap.add_argument("--pins", default="auto", choices=("auto", "all", "none"))
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("export").add_argument("uid")
    c = sub.add_parser("check")
    c.add_argument("file")
    c.add_argument("--steps", action="store_true")
    sub.add_parser("roundtrip").add_argument("uids", nargs="*")
    a = ap.parse_args(argv)
    m = HttpModel(a.base)
    if a.cmd == "export":
        ex = export(m, a.uid, a.pins)
        sys.stdout.write(ex["text"])
        for d in ex["diagnostics"]:
            print("# note:", d, file=sys.stderr)
        return 0
    if a.cmd == "check":
        text = sys.stdin.read() if a.file == "-" else open(a.file, encoding="utf-8").read()
        sc, rep = check(text, m)
        print(rep.table())
        if a.steps:
            print(steps_text(compile(sc, rep)))
        return 0 if rep.ok else 1
    uids = a.uids or [d["uid"] for d in m.diagrams() if re.search("scenario", d.get("kind") or "", re.I)]
    bad = 0
    for uid in uids:
        r = round_trip(m, uid, a.pins)
        good = r["identical"] and r["same_events"] and r["ok"] and not r["wrong"]
        bad += not good
        print(f"{'OK  ' if good else 'FAIL'} {uid} {r['name']}: identical={r['identical']} "
              f"same_events={r['same_events']} resolved={r['ok']} {r['counts']}")
        for x in r["diffs"] + [f"{e.get('line')}: {e.get('detail')}" for e in r["errors"]] + r["wrong"]:
            print("     ", x)
        for x in r["export_notes"]:
            print("      note:", x)
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
