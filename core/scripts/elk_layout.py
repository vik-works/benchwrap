# SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
#
# SPDX-License-Identifier: Apache-2.0

"""Spike 3: ELK layout for a Sirius diagram, structured 1:1 like the Sirius notation.

The ELK graph is built from the puppet's /notation dump (so every ELK node/port/edge id IS a Sirius diagram element
uid), laid out with elkjs (core/app/router/elk.mjs, a warm node process) and layered options, and converted into the
puppet's /layout body (absolute diagram coordinates).

usage: elk_layout.py <notation.json> <out-layout.json> [--elk-in f] [--elk-out f]
"""

import argparse
import functools
import json
import pathlib
import subprocess
import threading

from PIL import ImageFont

ELK_JS = pathlib.Path(__file__).resolve().parents[1] / "app" / "router" / "elk.mjs"

# ELK layered defaults (the well-tested set capellambse-context-diagrams uses for its context diagrams)
LAYERED_OPTIONS = {
    "algorithm": "layered",
    "edgeRouting": "ORTHOGONAL",
    "elk.direction": "RIGHT",
    "hierarchyHandling": "INCLUDE_CHILDREN",
    "layered.edgeLabels.sideSelection": "ALWAYS_DOWN",
    "layered.nodePlacement.strategy": "BRANDES_KOEPF",
    "spacing.labelNode": "0.0",
    "spacing.edgeNode": 10,
    "spacing.edgeEdge": 10,
    "spacing.nodeNodeBetweenLayers": 5,
    "spacing.edgeNodeBetweenLayers": 5,
    "spacing.edgeEdgeBetweenLayers": 5,
}

LABEL_PAD = 12
CONTAINER_PAD = "[top=30.0,left=12.0,bottom=12.0,right=12.0]"


FONT_SIZE = 10
WIDTH_PAD, HEIGHT_PAD = 1.15, 10 / 7  # room around a label's text, as in capellambse's text extents


@functools.cache
def _font() -> ImageFont.ImageFont:
    """Open Sans if installed, else whatever fontconfig substitutes (Noto Sans: same metrics), else Pillow's own."""
    for name in ("OpenSans-Regular.ttf", "OpenSans-Regular", "Open Sans"):
        try:
            return ImageFont.truetype(name, FONT_SIZE)
        except OSError:
            pass
    try:
        path = subprocess.run(["fc-match", "-f", "%{file}", "Open Sans"], capture_output=True, text=True,
                              timeout=5).stdout.strip()
        if path:
            return ImageFont.truetype(path, FONT_SIZE)
    except (OSError, subprocess.SubprocessError):
        pass
    return ImageFont.load_default(FONT_SIZE)


@functools.lru_cache(maxsize=4096)
def text(label: str) -> tuple[float, float]:
    """Size of a label's box: the widest line by the tallest line times the line count, padded.
    Whitespace inside a line collapses to single spaces (as a label renders)."""
    font = _font()
    raw = (label or " ").splitlines() or [" "]
    lines = [" ".join(line.split()) or line for line in raw]
    lines[0] = raw[0][: len(raw[0]) - len(raw[0].lstrip())] + lines[0].lstrip() if lines[0].strip() else lines[0]
    sizes = [font.font.getsize(line)[0] for line in lines]
    w = max(s[0] for s in sizes)
    h = max(s[1] for s in sizes) * len(sizes)
    return float(w) * WIDTH_PAD, float(h) * HEIGHT_PAD


class _Elk:
    """One warm elkjs process; requests are serialised (line protocol)."""

    def __init__(self) -> None:
        self.proc: subprocess.Popen | None = None
        self.lock = threading.Lock()

    def layout(self, graph: dict) -> dict:
        with self.lock:
            if self.proc is None or self.proc.poll() is not None:
                self.proc = subprocess.Popen(["node", str(ELK_JS)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                             stderr=subprocess.DEVNULL, text=True, bufsize=1)
            self.proc.stdin.write(json.dumps(graph) + "\n")
            self.proc.stdin.flush()
            line = self.proc.stdout.readline()
        if not line:
            raise RuntimeError("elk process died")
        out = json.loads(line)
        if "error" in out:
            raise RuntimeError(f"elk: {out['error']}")
        return out


_elk = _Elk()


def layout(graph: dict) -> dict:
    """Lay out an ELK JSON graph (as built by build()); returns ELK's laid-out graph."""
    return _elk.layout(graph)


def build(notation: dict, edge_label_suffix: str | None = ":6001", sirius_ports: bool = True) -> dict:
    """edge_label_suffix: which of an edge's labels is its name label (Sirius: GMF visual ID 6001); None = all.
    sirius_ports: Sirius' border-node placement rule (10px port 2px outside); else ports sit centred on the border."""
    nodes = {n["uid"]: n for n in notation["nodes"]}

    def visible(uid):  # an element is shown only if it and all its ancestors are visible
        while uid:
            n = nodes.get(uid)
            if n is None or not n["visible"]:
                return False
            uid = n["parent"]
        return True

    elk: dict[str, dict] = {}
    root = {
        "id": "root",
        "layoutOptions": dict(LAYERED_OPTIONS),
        "children": [],
        "edges": [],
    }
    root["layoutOptions"]["hierarchyHandling"] = "INCLUDE_CHILDREN"
    # ELK writes edge points relative to the edge's (computed) container, the LCA of its ends; ask for root coordinates.
    root["layoutOptions"]["json.edgeCoords"] = "ROOT"
    shown = [n for n in notation["nodes"] if visible(n["uid"]) and "abs" in n]
    for n in shown:
        if n["border"]:
            continue
        w, h = text(n["name"])
        elk[n["uid"]] = {
            "id": n["uid"],
            "labels": [{"text": n["name"], "width": w, "height": h,
                        "layoutOptions": {"nodeLabels.placement": "INSIDE, V_TOP, H_CENTER"}}],
            "width": max(w + 2 * LABEL_PAD, 100.0),
            "height": max(h + 2 * LABEL_PAD, 40.0),
            "layoutOptions": {
                "nodeSize.constraints": "[NODE_LABELS, PORTS, MINIMUM_SIZE]",
                "nodeSize.minimum": f"({max(w + 2 * LABEL_PAD, 100.0)}, {max(h + 2 * LABEL_PAD, 40.0)})",
                "portConstraints": "FREE",
            },
            "children": [],
            "ports": [],
            "edges": [],
        }
    for n in shown:
        if n["border"]:
            parent = elk.get(n["parent"])
            if parent is None:
                continue
            pw, ph = n["abs"][2], n["abs"][3]
            # Sirius puts a 10px port 2px outside the border (Bounds -2); 1px component ports sit 1px inside.
            offset = (-(pw - 2) if pw >= 4 else -2) if sirius_ports else -pw / 2
            parent["ports"].append({"id": n["uid"], "width": pw, "height": ph,
                                    "layoutOptions": {"borderOffset": offset}})
        else:
            (elk[n["parent"]]["children"] if n["parent"] in elk else root["children"]).append(elk[n["uid"]])
    for c in elk.values():
        if c["children"]:
            c["labels"][0]["layoutOptions"]["nodeLabels.placement"] = "INSIDE, V_TOP, H_CENTER"
            c["layoutOptions"]["padding"] = CONTAINER_PAD
        else:
            c["labels"][0]["layoutOptions"]["nodeLabels.placement"] = "INSIDE, V_CENTER, H_CENTER"
    # external labels with their *drawn* size (from the figures, so fonts match what Sirius renders)
    labels_by_owner: dict[str, list] = {}
    for lab in notation.get("labels", []):
        labels_by_owner.setdefault(lab["owner"], []).append(
            {"id": lab["id"], "text": lab["text"], "width": lab["abs"][2], "height": lab["abs"][3]})
    for n in shown:
        if n["border"] and n["uid"] in labels_by_owner:
            port = next((p for c in elk.values() for p in c["ports"] if p["id"] == n["uid"]), None)
            if port is not None:
                port["labels"] = labels_by_owner[n["uid"]]
                elk[n["parent"]]["layoutOptions"]["portLabels.placement"] = "[OUTSIDE]"
    ids = {n["uid"] for n in shown}
    for e in notation["edges"]:
        if e["visible"] and e["source"] in ids and e["target"] in ids:
            edge = {"id": e["uid"], "sources": [e["source"]], "targets": [e["target"]]}
            labs = [dict(l, layoutOptions={"edgeLabels.placement": "CENTER"}) for l in labels_by_owner.get(e["uid"], [])
                    if edge_label_suffix is None or l["id"].endswith(edge_label_suffix)]
            if labs:
                edge["labels"] = labs
            root["edges"].append(edge)
    return root


def to_layout(out: dict, margin: float = 20.0) -> dict:
    """ELK's laid-out graph (plain ELK JSON, as elkjs returns it) -> the puppet's /layout body, absolute coordinates.
    Nodes and ports are relative to their parent; edges (json.edgeCoords=ROOT) and their labels to the root."""
    nodes: dict[str, dict] = {}
    edges: dict[str, dict] = {}
    labels: dict[str, dict] = {}

    def edge(e):
        points = []
        for sec in e.get("sections", []):
            points += [sec["startPoint"], *sec.get("bendPoints", []), sec["endPoint"]]
        edges[e["id"]] = {"points": [[round(margin + p["x"]), round(margin + p["y"])] for p in points]}
        for lab in e.get("labels", []):
            if ":" in lab.get("id", ""):
                labels[lab["id"]] = {"x": round(margin + lab["x"]), "y": round(margin + lab["y"])}

    def walk(n, ox, oy):
        for ch in n.get("children", []):
            x, y = ox + ch["x"], oy + ch["y"]
            # Sirius stores ints; snap in absolute space so nesting can't drift
            nodes[ch["id"]] = {"x": round(x), "y": round(y), "w": round(ch["width"]), "h": round(ch["height"])}
            walk(ch, x, y)
        for port in n.get("ports", []):
            x, y = ox + port["x"], oy + port["y"]
            nodes[port["id"]] = {"x": round(x), "y": round(y)}
            for lab in port.get("labels", []):
                if ":" in lab.get("id", ""):
                    labels[lab["id"]] = {"x": round(x + lab["x"]), "y": round(y + lab["y"])}
        for e in n.get("edges", []):
            edge(e)

    walk(out, margin, margin)
    return {"nodes": nodes, "edges": edges, "labels": labels}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("notation")
    ap.add_argument("layout")
    ap.add_argument("--elk-in")
    ap.add_argument("--elk-out")
    a = ap.parse_args()
    notation = json.loads(pathlib.Path(a.notation).read_text())
    graph = build(notation)
    out = layout(graph)
    if a.elk_in:
        pathlib.Path(a.elk_in).write_text(json.dumps(graph, indent=1))
    if a.elk_out:
        pathlib.Path(a.elk_out).write_text(json.dumps(out, indent=1))
    layout = to_layout(out)
    pathlib.Path(a.layout).write_text(json.dumps(layout))
    print(f"elk: {len(layout['nodes'])} nodes/ports, {len(layout['edges'])} edges, {len(layout['labels'])} labels -> {a.layout}")


if __name__ == "__main__":
    main()
