# SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
#
# SPDX-License-Identifier: Apache-2.0

"""Run contextdiagrams' auto_layout pipeline on a Sirius diagram; dump ELK input + output JSON.

usage: uv run --with capellambse-context-diagrams python tools/capella/scripts/elk_pab.py [aird] [diagram name] [outdir]
(capellambse is not a backend dependency; this spike script brings its own)
"""
import json, sys, time, pathlib, warnings
warnings.filterwarnings("ignore")
import capellambse
from capellambse_context_diagrams import context, _elkjs

model_path = sys.argv[1] if len(sys.argv) > 1 else "models/In-Flight Entertainment System/In-Flight Entertainment System.aird"
name = sys.argv[2] if len(sys.argv) > 2 else "[PAB] Implementation and Behaviour Components"
out = pathlib.Path(sys.argv[3] if len(sys.argv) > 3 else "out/elk")
out.mkdir(parents=True, exist_ok=True)
m = capellambse.MelodyModel(model_path)
d = m.diagrams.by_name(name)
al = d.auto_layout
params = dict(al._default_render_parameters) if hasattr(al, "_default_render_parameters") else {}
data = al.elk_input_data(params)
t = time.time()
layout = context.try_to_layout(data)
print("elk", round(time.time() - t, 2), "s")
(out / "input.json").write_text(data.model_dump_json(indent=1, exclude_defaults=True))
(out / "output.json").write_text(layout.model_dump_json(indent=1, exclude_defaults=True))
(out / "auto_layout.svg").write_text(al.render("svg"))
print("wrote", out)
