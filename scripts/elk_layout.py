# SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
#
# SPDX-License-Identifier: Apache-2.0

"""Spike 3: ELK layout for a Sirius diagram, structured 1:1 like the Sirius notation.

The ELK graph is built from the puppet's /notation dump (so every ELK node/port/edge id IS a Sirius diagram element
uid), laid out with contextdiagrams' elkjs runtime and its default layered options, and converted into the
puppet's /layout body (absolute diagram coordinates).

usage: elk_layout.py <notation.json> <out-layout.json> [--elk-in f] [--elk-out f]
"""

import argparse
import json
import pathlib
import warnings

warnings.filterwarnings("ignore")
from capellambse import helpers  # noqa: E402
from capellambse_context_diagrams import _elkjs  # noqa: E402

LABEL_PAD = 12
CONTAINER_PAD = "[top=30.0,left=12.0,bottom=12.0,right=12.0]"


def text(label: str) -> tuple[float, float]:
    w, h = helpers.get_text_extent(label or " ")
    return float(w), float(h)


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
        "layoutOptions": dict(_elkjs.get_global_layered_layout_options()),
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
    nodes: dict[str, dict] = {}
    edges: dict[str, dict] = {}
    labels: dict[str, dict] = {}

    def walk(n, ox, oy, depth):
        for ch in n.get("children", []):
            t = ch.get("type")
            if t in ("node", "port"):
                x, y = ox + ch["position"]["x"], oy + ch["position"]["y"]
                r = {"x": round(x), "y": round(y)}  # Sirius stores ints; snap in absolute space so nesting can't drift
                if t == "node":
                    r.update(w=round(ch["size"]["width"]), h=round(ch["size"]["height"]))
                nodes[ch["id"]] = r
                if t == "port":
                    for lab in ch.get("children", []):
                        if lab.get("type") == "label" and ":" in lab["id"]:
                            labels[lab["id"]] = {"x": round(x + lab["position"]["x"]), "y": round(y + lab["position"]["y"])}
                walk(ch, x, y, depth + 1)
            elif t == "edge":
                # json.edgeCoords=ROOT: routing points are relative to the root, wherever the edge is listed
                edges[ch["id"]] = {"points": [[round(margin + p["x"]), round(margin + p["y"])] for p in ch["routingPoints"]]}
                for lab in ch.get("children", []):  # edge labels follow the edge coordinates (root)
                    if lab.get("type") == "label" and ":" in lab["id"]:
                        labels[lab["id"]] = {"x": round(margin + lab["position"]["x"]), "y": round(margin + lab["position"]["y"])}

    walk(out, margin, margin, 0)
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
    data = _elkjs.ELKInputData.model_validate(graph)
    out = _elkjs.elk_manager.call_elkjs(data).model_dump(exclude_defaults=True)
    if a.elk_in:
        pathlib.Path(a.elk_in).write_text(json.dumps(graph, indent=1))
    if a.elk_out:
        pathlib.Path(a.elk_out).write_text(json.dumps(out, indent=1))
    layout = to_layout(out)
    pathlib.Path(a.layout).write_text(json.dumps(layout))
    print(f"elk: {len(layout['nodes'])} nodes/ports, {len(layout['edges'])} edges, {len(layout['labels'])} labels -> {a.layout}")


if __name__ == "__main__":
    main()
