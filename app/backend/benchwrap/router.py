# SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
#
# SPDX-License-Identifier: Apache-2.0

"""Edge routing around fixed boxes: libavoid (via libavoid-js) in a long-lived node process, line protocol.

"No manual edge routing": people place, pin, and size boxes; edges are computed. After a gesture only the edges
attached to what moved are re-routed; the rest of the diagram (hand-made routes included) stays as it was.
"""

from __future__ import annotations

import json
import subprocess
import threading
from pathlib import Path

ROUTER_DIR = Path(__file__).resolve().parents[2] / "router"


class Router:
    def __init__(self) -> None:
        self.proc: subprocess.Popen | None = None
        self.lock = threading.Lock()

    def _ensure(self) -> subprocess.Popen:
        if self.proc is None or self.proc.poll() is not None:
            self.proc = subprocess.Popen(["node", str(ROUTER_DIR / "route.mjs")], stdin=subprocess.PIPE,
                                         stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, bufsize=1)
        return self.proc

    def route(self, request: dict) -> dict:
        with self.lock:
            p = self._ensure()
            p.stdin.write(json.dumps(request) + "\n")
            p.stdin.flush()
            line = p.stdout.readline()
        if not line:
            raise RuntimeError("router process died")
        out = json.loads(line)
        if "error" in out:
            raise RuntimeError(out["error"])
        return out


router = Router()


def router_input(notation: dict, boxes: dict[str, list[float]] | None = None) -> dict:
    """Notation dump -> router request. `boxes` overrides absolute boxes (e.g. a layout about to be applied)."""
    nodes = []
    for n in notation["nodes"]:
        box = (boxes or {}).get(n["uid"]) or n.get("abs")
        if box:
            nodes.append({"id": n["uid"], "box": box, "border": bool(n.get("border")), "parent": n.get("parent")})
    edges = [{"id": e["uid"], "source": e["source"], "target": e["target"]} for e in notation["edges"]
             if e.get("visible", True) and e.get("source") and e.get("target")]
    return {"nodes": nodes, "edges": edges}


def subtree(notation: dict, roots: set[str]) -> set[str]:
    """The given views and everything inside them (children, ports)."""
    children: dict[str, list[str]] = {}
    for n in notation["nodes"]:
        if n.get("parent"):
            children.setdefault(n["parent"], []).append(n["uid"])
    out, todo = set(), list(roots)
    while todo:
        u = todo.pop()
        if u not in out:
            out.add(u)
            todo += children.get(u, [])
    return out


def affected_edges(notation: dict, touched: set[str]) -> list[str]:
    """Edges to re-route after a gesture: the touched edges themselves and every edge with an end inside a touched
    box (moving a container moves its ports and children)."""
    inside = subtree(notation, touched)
    return [e["uid"] for e in notation["edges"]
            if e["uid"] in touched or e.get("source") in inside or e.get("target") in inside]
