#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
#
# SPDX-License-Identifier: Apache-2.0
"""Stress test: many state machine and sequence diagrams built in one Papyrus puppet session.

Writes a synthetic UML project (--write DIR): state machines with states, transitions, guards and effects, and
Interactions with lifelines, messages and a combined fragment, all in the model and none on a diagram yet. Then, in
one puppet session, it builds a diagram for each, the way a client that lays out diagrams from another tool's geometry
does: state machine diagrams through /createDiagram, /drop, /layout (positions, label wrap widths), /route,
/stmTexts, /svg and /save, then sequence diagrams through /createDiagram, /sequenceViews (views placed in the same request) and /save.
Every request's UI-thread time (X-Puppet-Ui-Work-Ms, X-Puppet-Ui-Queue-Ms) is recorded. The test fails if a request
took longer than --max-ms on the UI thread, answered with a 5xx, if the UI-thread time per diagram grows with the
number of diagrams already built (the median of a phase's last quarter over its first quarter, without the first
diagram, above --max-growth), or if the container log (--log-cmd) shows an exception since the start.

Before the fix of Papyrus' sequence diagram grid policy (SequenceGrid), the UI thread timed out (60 s) after a handful
of sequence diagrams, and then /save did: Sirius reloaded every file the puppet saved (ModelService.write). With
this synthetic model and the grid policy left alone, no single request is slow, but the UI-thread time per sequence
diagram triples over the 40 diagrams: the growth check is what catches it.

    # the puppet sees the directory (e.g. a volume mounted at /models):
    tools/papyrus/scripts/stress_sequence.py --write models/papyrus/StressModel --puppet http://localhost:8650 \\
        --import /models/StressModel --log-cmd 'podman logs --since {since} <container>'
    # a puppet on another host: write the project, copy it there, then run against it
    tools/papyrus/scripts/stress_sequence.py --write /tmp/StressModel
    rsync -a /tmp/StressModel/ <host>:<models>/StressModel/
    tools/papyrus/scripts/stress_sequence.py --puppet http://<host>:<port> --import /models/StressModel \\
        --log-cmd 'ssh <host> podman logs --since {since} <container>'

Sizes: --state-machines (8) x --states (12), --interactions (40) x --lifelines (4) x --messages (6). Writes the
per-request timings as JSON lines to --record (optional). Stdlib only.
"""

from __future__ import annotations

import argparse
import datetime
import json
import re
import shlex
import statistics
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

NAME = "StressModel"


# ----------------------------------------------------------------------------------------------- the synthetic model
def model_xml(sms: int, states: int, inters: int, lifelines: int, messages: int) -> str:
    """The .uml: a Model with a context class per state machine and one owning the Interactions."""
    out = ['<?xml version="1.0" encoding="UTF-8"?>',
           ('<uml:Model xmi:version="20131001" xmlns:xmi="http://www.omg.org/spec/XMI/20131001" '
            'xmlns:uml="http://www.eclipse.org/uml2/5.0.0/UML" xmi:id="_m" name="Stress Model">')]
    for i in range(1, sms + 1):
        sm = f"_sm{i}"
        out.append(f' <packagedElement xmi:type="uml:Class" xmi:id="_c{i}" name="Context{i}" '
                   f'classifierBehavior="{sm}">')
        out.append(f'  <ownedBehavior xmi:type="uml:StateMachine" xmi:id="{sm}" name="Machine{i}">')
        out.append(f'   <region xmi:id="{sm}_r" name="Region">')
        out.append(f'    <subvertex xmi:type="uml:Pseudostate" xmi:id="{sm}_init" name="Initial"/>')
        for j in range(1, states + 1):
            out.append(f'    <subvertex xmi:type="uml:State" xmi:id="{sm}_s{j}" name="STATE_{i}_{j}"/>')
        for n, (a, b) in enumerate(edge_list(states)):
            src = f"{sm}_init" if a == "init" else f"{sm}_s{a}"
            t = f"{sm}_t{n}"
            guard = "" if a == "init" else f' guard="{t}_g"'
            out.append(f'    <transition xmi:id="{t}" source="{src}" target="{sm}_s{b}"{guard}>')
            if a != "init":
                guard = f'signal_{a} = "Aspect {b}" AND enabled_{i} = TRUE'
                out.append(f'     <ownedRule xmi:type="uml:Constraint" xmi:id="{t}_g" constrainedElement="{t}">')
                out.append(f'      <specification xmi:type="uml:OpaqueExpression" xmi:id="{t}_ge">'
                           f'<language>EULYNX</language><body>{esc(guard)}</body></specification>')
                out.append('     </ownedRule>')
                out.append(f'     <effect xmi:type="uml:OpaqueBehavior" xmi:id="{t}_e" name="effect">'
                           f'<language>EULYNX</language><body>{esc(f"lamp_{b} := TRUE")}</body></effect>')
            out.append('    </transition>')
        out.append('   </region>')
        out.append('  </ownedBehavior>')
        out.append(' </packagedElement>')
    out.append(' <packagedElement xmi:type="uml:Class" xmi:id="_scen" name="Scenarios">')
    for k in range(1, inters + 1):
        it = f"_i{k}"
        out.append(f'  <ownedBehavior xmi:type="uml:Interaction" xmi:id="{it}" name="SD_{k}">')
        ls = [f"{it}_l{a}" for a in range(1, lifelines + 1)]
        frags: list[str] = []
        covered: dict[str, list[str]] = {l: [] for l in ls}
        msgs = []
        for m in range(1, messages + 1):
            a, b = (m - 1) % lifelines, m % lifelines
            msg = f"{it}_m{m}"
            snd, rcv = f"{msg}_s", f"{msg}_r"
            covered[ls[a]].append(snd)
            covered[ls[b]].append(rcv)
            msgs.append(f'   <message xmi:id="{msg}" name="Msg_{k}_{m}" messageSort="asynchCall" '
                        f'sendEvent="{snd}" receiveEvent="{rcv}"/>')
            frags.append(f'<fragment xmi:type="uml:MessageOccurrenceSpecification" xmi:id="{snd}" '
                         f'covered="{ls[a]}" message="{msg}"/>')
            frags.append(f'<fragment xmi:type="uml:MessageOccurrenceSpecification" xmi:id="{rcv}" '
                         f'covered="{ls[b]}" message="{msg}"/>')
        for a, l in enumerate(ls):
            out.append(f'   <lifeline xmi:id="{l}" name="Part{a + 1}"/>')
        # the last two messages' events go into the two operands of an alt fragment over all lifelines
        plain, alt = frags[:-4], frags[-4:]
        out += ["   " + f for f in plain]
        cf = f"{it}_cf"
        out.append(f'   <fragment xmi:type="uml:CombinedFragment" xmi:id="{cf}" interactionOperator="alt" '
                   f'covered="{" ".join(ls)}">')
        for o in (0, 1):
            op = f"{cf}_o{o}"
            out.append(f'    <operand xmi:id="{op}" covered="{" ".join(ls)}">')
            out.append(f'     <guard xmi:id="{op}_g"><specification xmi:type="uml:LiteralString" xmi:id="{op}_gs" '
                       f'value="{"ok" if o == 0 else "else"}"/></guard>')
            out += ["     " + f for f in alt[2 * o:2 * o + 2]]
            out.append('    </operand>')
        out.append('   </fragment>')
        out += msgs
        out.append('  </ownedBehavior>')
    out.append(' </packagedElement>')
    out.append('</uml:Model>')
    return "\n".join(out) + "\n"


def edge_list(states: int) -> list:
    """The transitions of a state machine: from the initial state, a ring through all states, every third one back."""
    return [("init", 1)] + [(j, j % states + 1) for j in range(1, states + 1)] + \
        [(j, j - 2) for j in range(3, states + 1, 3)]


def transitions(states: int) -> int:
    return len(edge_list(states))


def esc(s: str) -> str:
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")


def write_project(d: Path, a: argparse.Namespace) -> None:
    d.mkdir(parents=True, exist_ok=True)
    uml = model_xml(a.state_machines, a.states, a.interactions, a.lifelines, a.messages)
    (d / f"{NAME}.uml").write_text(uml, encoding="utf-8")
    (d / f"{NAME}.notation").write_text('<?xml version="1.0" encoding="UTF-8"?>\n'
                                        '<xmi:XMI xmi:version="2.0" xmlns:xmi="http://www.omg.org/XMI"/>\n',
                                        encoding="utf-8")
    (d / f"{NAME}.di").write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n<architecture:ArchitectureDescription xmi:version="2.0" '
        'xmlns:xmi="http://www.omg.org/XMI" '
        'xmlns:architecture="http://www.eclipse.org/papyrus/infra/core/architecture" '
        'contextId="org.eclipse.papyrus.sysml.architecture.SysML16"/>\n', encoding="utf-8")
    (d / ".project").write_text(f'<?xml version="1.0" encoding="UTF-8"?>\n<projectDescription>\n <name>{NAME}</name>\n'
                                ' <comment></comment>\n <projects></projects>\n <buildSpec></buildSpec>\n'
                                ' <natures></natures>\n</projectDescription>\n', encoding="utf-8")


# ------------------------------------------------------------------------------------------------------- the client
class Puppet:
    def __init__(self, base: str, model: str) -> None:
        self.base, self.model = base.rstrip("/"), model
        self.records: list[dict] = []
        self.phase = ""
        self.diagram = 0

    def raw(self, route: str, **q) -> bytes:
        return self(route, raw=True, **q)

    def __call__(self, route: str, body=None, method: str | None = None, record: bool = True, raw: bool = False,
                 **q):
        q = {"model": self.model, **q}
        data = None if body is None else json.dumps(body).encode()
        req = urllib.request.Request(f"{self.base}{route}?{urllib.parse.urlencode(q)}", data=data,
                                     method=method or ("POST" if body is not None else "GET"))
        req.add_header("X-Puppet-User", "stress test")
        req.add_header("Content-Type", "application/json")
        t0 = time.monotonic()
        try:
            with urllib.request.urlopen(req, timeout=600) as r:
                status, headers, payload = r.status, r.headers, r.read()
        except urllib.error.HTTPError as e:
            status, headers, payload = e.code, e.headers, e.read()
        if record:
            self.records.append({"n": len(self.records), "phase": self.phase, "diagram": self.diagram,
                                 "method": req.get_method(),
                                 "route": route, "status": status,
                                 "wallMs": round((time.monotonic() - t0) * 1000),
                                 "uiWorkMs": int(headers.get("X-Puppet-Ui-Work-Ms") or 0),
                                 "uiQueueMs": int(headers.get("X-Puppet-Ui-Queue-Ms") or 0)})
        if raw:
            if status >= 400:
                raise RuntimeError(f"{route} {q}: {status} {payload[:300]!r}")
            return payload
        if status >= 400:
            raise RuntimeError(f"{route} {q}: {status} {payload[:300]!r}")
        return json.loads(payload.decode(), strict=False) if payload else None


def node(n: dict, view_type: str) -> dict:
    return next(x for x in n["nodes"] if x["viewType"] == view_type)


def build_state_machine(p: Puppet, i: int, states: int) -> None:
    sm = f"_sm{i}"
    d = p("/createDiagram", method="POST", id=sm, kind="StateMachine", name=f"Machine{i}")
    uid = d["uid"]
    n = p("/notation", uid=uid)
    frame, region = node(n, "StateMachine_Shape"), node(n, "Region_Shape")
    cols = 4
    w, h, gx, gy = 140, 60, 220, 130
    x0, y0 = int(region["abs"][0]) + 40, int(region["abs"][1]) + 90
    # the frame first, big enough for the grid, then the vertices one by one, then the transitions
    rows = (states + cols - 1) // cols
    p("/layout", {"nodes": {frame["uid"]: {"x": frame["abs"][0], "y": frame["abs"][1],
                                           "w": cols * gx + 80, "h": rows * gy + 160}}}, uid=uid)
    region = node(p("/notation", uid=uid), "Region_Shape")
    p("/drop", method="POST", uid=uid, id=f"{sm}_init", target=region["uid"], x=x0, y=y0 - 60)
    for j in range(1, states + 1):
        r, c = divmod(j - 1, cols)
        p("/drop", method="POST", uid=uid, id=f"{sm}_s{j}", target=region["uid"], x=x0 + c * gx, y=y0 + r * gy)
    ts = [f"{sm}_t{n}" for n in range(transitions(states))]
    p("/drop", method="POST", uid=uid, id=",".join(ts), target=region["uid"], x=x0, y=y0)
    n = p("/notation", uid=uid)
    nodes = {}
    for v in n["nodes"]:
        m = re.fullmatch(rf"{sm}_s(\d+)", str(v.get("targetId")))
        if m and v["viewType"] == "State_Shape":
            r, c = divmod(int(m.group(1)) - 1, cols)
            nodes[v["uid"]] = {"x": x0 + c * gx, "y": y0 + r * gy, "w": w, "h": h}
    labels = {lb["id"]: {"w": 120} for lb in n["labels"] if lb["viewType"] == "Transition_GuardLabel"}
    p("/layout", {"nodes": nodes, "labels": labels}, uid=uid)
    edges = {e["uid"]: {"routing": "rectilinear"} for e in n["edges"]}
    p("/route", {"edges": edges}, uid=uid)
    t = p("/stmTexts", id=f"{sm}_t1")
    p("/stmTexts", {"guard": {"text": t["guard"]["text"] + " OR override", "refs": []}}, id=f"{sm}_t1")
    p.raw("/svg", uid=uid)  # rendered, as a browser watching the build would
    p("/save", method="POST")


def build_interaction(p: Puppet, k: int, lifelines: int, messages: int) -> None:
    it = f"_i{k}"
    d = p("/createDiagram", method="POST", id=it, kind="Sequence", name=f"SD_{k}")
    uid = d["uid"]
    frame = node(p("/notation", uid=uid), "Interaction_Shape")
    fx, fy = int(frame["abs"][0]), int(frame["abs"][1])
    gx, top, step = 180, fy + 50, 40
    height = 120 + step * (messages + 2)
    ls = [f"{it}_l{a}" for a in range(1, lifelines + 1)]
    cx = {l: fx + 40 + a * gx + 50 for a, l in enumerate(ls)}
    nodes: dict = {frame["uid"]: {"x": fx, "y": fy, "w": 80 + lifelines * gx, "h": height + 80}}
    for l in ls:
        nodes[l] = {"x": cx[l] - 50, "y": top, "w": 100, "h": height}
    edges, labels = {}, {}
    plain = messages - 2
    for m in range(1, messages + 1):
        a, b = (m - 1) % lifelines, m % lifelines
        y = top + 60 + step * (m if m <= plain else m + 1)
        msg = f"{it}_m{m}"
        edges[msg] = {"points": [[cx[ls[a]], y], [cx[ls[b]], y]]}
        labels[f"{msg}:Message_AsynchNameLabel"] = {"x": min(cx[ls[a]], cx[ls[b]]) + 10, "y": y - 16, "w": 110}
    cf = f"{it}_cf"
    ytop = top + 60 + step * (plain + 1) - 25
    nodes[cf] = {"x": fx + 30, "y": ytop, "w": lifelines * gx, "h": step * 2 + 40}
    nodes[f"{cf}_o0"] = {"x": fx + 30, "y": ytop + 15, "w": lifelines * gx, "h": step + 10}
    nodes[f"{cf}_o1"] = {"x": fx + 30, "y": ytop + 25 + step, "w": lifelines * gx, "h": step}
    elements = ls + [cf, f"{cf}_o0", f"{cf}_o1"] + [f"{it}_m{m}" for m in range(1, messages + 1)]
    r = p("/sequenceViews", {"elements": elements, "nodes": nodes, "edges": edges, "labels": labels}, uid=uid)
    if r.get("refused"):
        raise RuntimeError(f"/sequenceViews refused {r['refused']}")
    p("/save", method="POST")


def growth(records: list[dict]) -> float | None:
    """UI-thread time (work + queue) per diagram: median of the last quarter over the median of the first quarter
    (the first diagram left out: warm-up). None for fewer than 9 diagrams or a last quarter under 100 ms per diagram
    (noise)."""
    per: dict[int, int] = {}
    for r in records:
        per[r["diagram"]] = per.get(r["diagram"], 0) + r["uiWorkMs"] + r["uiQueueMs"]
    ms = [per[k] for k in sorted(per)][1:]
    q = len(ms) // 4
    if q < 2:
        return None
    first, last = statistics.median(ms[:q]), statistics.median(ms[-q:])
    if last < 100:
        return None
    return round(last / max(first, 1), 2)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0],
                                 formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__)
    ap.add_argument("--write", metavar="DIR", help="write the synthetic project into this directory")
    ap.add_argument("--puppet", help="the puppet's URL, e.g. http://localhost:8650 (without it: only --write)")
    ap.add_argument("--import", dest="imp", metavar="PATH",
                    help="the project directory as the puppet sees it: imported and opened first")
    ap.add_argument("--model", default=f"/{NAME}/{NAME}.di")
    ap.add_argument("--state-machines", type=int, default=8)
    ap.add_argument("--states", type=int, default=12)
    ap.add_argument("--interactions", type=int, default=40)
    ap.add_argument("--lifelines", type=int, default=4)
    ap.add_argument("--messages", type=int, default=6, help="per Interaction (at least 4: two go into an alt fragment)")
    ap.add_argument("--log-cmd", help="prints the container log since {since} (RFC 3339), e.g. "
                                      "'podman logs --since {since} <container>'")
    ap.add_argument("--max-ms", type=int, default=5000, help="largest UI-thread time allowed for one request")
    ap.add_argument("--max-growth", type=float, default=2.0,
                    help="largest ratio of a phase's UI-thread time per diagram, last quarter over first quarter")
    ap.add_argument("--record", help="write every request's timings here (JSON lines)")
    a = ap.parse_args()
    if a.messages < 4 or a.lifelines < 2 or a.states < 3:
        ap.error("--messages >= 4, --lifelines >= 2, --states >= 3")
    if a.write:
        write_project(Path(a.write), a)
        print(f"wrote {a.write}: {a.state_machines} state machines x {a.states} states, "
              f"{a.interactions} interactions x {a.lifelines} lifelines x {a.messages} messages")
    if not a.puppet:
        return 0

    since = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    p = Puppet(a.puppet, a.model)
    if a.imp:
        p("/import", method="POST", record=False, path=a.imp)
        p("/open", method="POST", record=False)
    phases, error = [], None
    for name, n, build in (("state machines", a.state_machines, lambda i: build_state_machine(p, i, a.states)),
                           ("sequence diagrams", a.interactions,
                            lambda k: build_interaction(p, k, a.lifelines, a.messages))):
        p.phase, start, t0, built = name, len(p.records), time.monotonic(), 0
        try:
            for i in range(1, n + 1):
                p.diagram = i
                build(i)
                built += 1
        except Exception as e:  # noqa: BLE001 - reported, the run fails
            error = f"{name} #{built + 1}: {e}"
        ph = p.records[start:]
        phases.append({"phase": name, "diagrams": built, "requests": len(ph),
                       "seconds": round(time.monotonic() - t0, 1),
                       "maxUiWorkMs": max((r["uiWorkMs"] for r in ph), default=0),
                       "maxUiQueueMs": max((r["uiQueueMs"] for r in ph), default=0),
                       "growth": growth(ph)})
        print(json.dumps(phases[-1]), flush=True)
        if error:
            print("failed: " + error, file=sys.stderr)
            break
    if a.record:
        with open(a.record, "w") as f:
            for r in p.records:
                f.write(json.dumps(r) + "\n")
    # a request the UI thread did not finish in time answers 504 without timings
    slow = [r for r in p.records if r["uiWorkMs"] > a.max_ms or r["status"] >= 500]
    worst = sorted(p.records, key=lambda r: -r["uiWorkMs"])[:5]
    print("slowest:", json.dumps([{k: r[k] for k in ("n", "route", "uiWorkMs", "uiQueueMs")} for r in worst]))
    exceptions: list[str] = []
    if a.log_cmd:
        log = subprocess.run(shlex.split(a.log_cmd.format(since=since)), capture_output=True, text=True)
        text = log.stdout + log.stderr
        exceptions = [line for line in text.splitlines() if re.search(r"Exception|\bat org\.eclipse", line)]
        print(f"container log: {len(text.splitlines())} lines, {len(exceptions)} with exceptions")
        for line in exceptions[:20]:
            print("  " + line[:200])
    grown = [ph for ph in phases if ph["growth"] is not None and ph["growth"] > a.max_growth]
    for ph in grown:
        print(f"  UI-thread time per diagram grew {ph['growth']}x over the {ph['phase']} (--max-growth {a.max_growth})")
    ok = not error and not slow and not exceptions and not grown
    for r in slow[:10]:
        print("  too slow or failed: " + json.dumps(r))
    print(json.dumps({"ok": ok, "requests": len(p.records), "overMaxMs": len(slow),
                      "growth": {ph["phase"]: ph["growth"] for ph in phases},
                      "maxWallMs": max((r["wallMs"] for r in p.records), default=0),
                      "maxUiWorkMs": max((r["uiWorkMs"] for r in p.records), default=0),
                      "exceptions": len(exceptions)}))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
