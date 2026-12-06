# SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
#
# SPDX-License-Identifier: Apache-2.0

"""Importers (benchwrap/importers.py) and the model download (benchwrap/download.py), with a fake importer and a fake
puppet: parameters, the job's events and states, the project landing in the import directory, the switch, post_open
with the puppet client, failures, cancellation; what a download contains.

    cd core/app/backend && python3 -m unittest discover -s tests -v
"""

from pathlib import Path
import shutil
import sys
import tempfile
import threading
import time
import unittest
import zipfile

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from benchwrap import download, importers  # noqa: E402


class FakeImporter:
    id = "fake"
    label = "Fake source"
    tool = "papyrus"
    description = "for the tests"
    params = [
        {"id": "kind", "type": "choice", "label": "Kind", "required": True,
         "choices": [{"value": "a", "label": "A"}, {"value": "b", "label": "B"}]},
        {"id": "doc", "type": "file", "label": "Document"},
        {"id": "note", "type": "text", "label": "Note", "default": "hello"},
    ]

    def __init__(self, fail_at=None, wait=None):
        self.fail_at, self.wait, self.seen = fail_at, wait, {}

    def run(self, params, ctx):
        self.seen["params"] = params
        yield {"stage": "Read", "status": "running"}
        if self.wait:
            self.wait.wait(5)
            ctx.check()
        yield {"stage": "Read", "status": "done", "counts": {"rows": 3, "kind": params["kind"]}}
        if self.fail_at == "run":
            yield {"stage": "Check", "status": "failed", "message": "2 problems"}
        name = ctx.free_project_name("Demo")
        d = Path(ctx.work_dir) / name
        d.mkdir()
        (d / ".project").write_text(f"<projectDescription><name>{name}</name></projectDescription>")
        (d / f"{name}.di").write_text("<di/>")
        (d / f"{name}.uml").write_text("<uml/>")
        (d / "NOTICE").write_text("derived from …")
        ctx.state["name"] = name
        ctx.meta.update({"title": "  Demo   model ", "source": "a document", "who": "not shown"})
        return d

    def post_open(self, ctx):
        r = ctx.puppet.post("/createDiagram", id="x", kind="k", name="D1")
        self.seen["post"] = (ctx.model, r, ctx.state["name"])
        yield {"stage": "Diagram D1", "status": "done", "counts": {"vertices": 2}}


class FakePuppet:
    def __init__(self):
        self.calls: list[tuple[str, str, dict, dict]] = []
        self.projects: list[str] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        q = dict(request.url.params)
        self.calls.append((request.method, request.url.path, q, dict(request.headers)))
        if request.url.path == "/import":
            name = q["path"].rsplit("/", 1)[-1]
            self.projects.append(name)
            return httpx.Response(200, json={"project": name, "models": [f"/{name}/{name}.di"]})
        if request.url.path == "/createDiagram":
            return httpx.Response(200, json={"uid": "u1", "name": q.get("name")})
        return httpx.Response(200, json={})


class Adapter:
    tool = "papyrus"

    def __init__(self, puppet):
        self.puppet = puppet

    def handle_params(self, model):
        return {"model": model}

    def root_models(self, http):
        return [{"model": f"/{p}/{p}.di", "project": p} for p in self.puppet.projects]


class Jobs(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="importers-test-"))
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.fake = FakePuppet()
        self.http = httpx.Client(base_url="http://puppet", transport=httpx.MockTransport(self.fake))
        self.events: list[dict] = []
        self.switched: list[tuple] = []
        self.metas: list = []
        ad = Adapter(self.fake)
        self.runner = importers.Runner(importers.Host(
            http=self.http, tool=lambda: ad, broadcast=self.events.append,
            switch_to=lambda m, d, c, meta=None: (self.switched.append((m, d, c)), self.metas.append(meta)) and {}, save=lambda: None,
            import_host=self.dir / "import", import_container="/models/import"))

    def wait(self, job):
        for _ in range(200):
            if job.finished is not None:
                return job
            time.sleep(0.02)
        self.fail(f"job still {job.state}")

    def test_describe_and_params(self):
        d = importers.describe(FakeImporter())
        self.assertEqual([p["id"] for p in d["params"]], ["kind", "doc", "note"])
        self.assertTrue(d["postOpen"])
        imp = FakeImporter()
        self.assertEqual(importers.check_params(imp, {"kind": "b"}, False), {"kind": "b", "note": "hello"})
        for bad, msg in (({}, "required"), ({"kind": "c"}, "not one of"), ({"kind": "a", "x": "1"}, "unknown"),
                         ({"kind": 3}, "text value")):
            with self.assertRaisesRegex(importers.ImportFailed, msg):
                importers.check_params(imp, bad, False)

    def test_job_runs_installs_switches_and_post_opens(self):
        imp = FakeImporter()
        job = self.wait(self.runner.start(imp, {"kind": "a"}, "Ann Müller", "c1"))
        self.assertEqual(job.state, "done", job.error)
        self.assertEqual(job.model, "/Demo/Demo.di")
        dest = self.dir / "import" / "Demo"
        self.assertTrue((dest / "NOTICE").is_file())
        self.assertTrue((dest / ".git").is_dir())  # history for the historian
        self.assertEqual(self.switched, [("/Demo/Demo.di", dest, "/models/import/Demo")])
        # ctx.meta: plain short text, known keys only, with the importer's label (for "Share in the lobby")
        self.assertEqual(self.metas, [{"title": "Demo model", "source": "a document", "importer": "Fake source"}])
        self.assertIn(("POST", "/import", {"path": "/models/import/Demo"}), [c[:3] for c in self.fake.calls])
        # post_open went through the puppet client: the model handle, the user as author, the job as client
        create = next(c for c in self.fake.calls if c[1] == "/createDiagram")
        self.assertEqual(create[2]["model"], "/Demo/Demo.di")
        self.assertEqual(create[3]["x-puppet-user"], "Ann%20M%C3%BCller")
        self.assertTrue(create[3]["x-puppet-client"].startswith("importer-"))
        self.assertEqual(imp.seen["post"][0], "/Demo/Demo.di")
        stages = [(e["phase"], e["stage"], e["status"]) for e in job.events]
        self.assertEqual(stages, [("run", "Read", "done"), ("open", "Open in the modelling tool", "done"),
                                  ("post", "Diagram D1", "done")])
        self.assertEqual(job.events[0]["counts"], {"rows": 3, "kind": "a"})
        self.assertEqual(self.events[-1]["job"]["state"], "done")
        # a second import gets a free project name
        job2 = self.wait(self.runner.start(FakeImporter(), {"kind": "a"}, None, None))
        self.assertEqual((job2.state, job2.project), ("done", "Demo-2"))

    def test_failed_event_fails_the_job(self):
        job = self.wait(self.runner.start(FakeImporter(fail_at="run"), {"kind": "a"}, None, None))
        self.assertEqual(job.state, "failed")
        self.assertIn("Check: 2 problems", job.error)
        self.assertFalse((self.dir / "import").exists())
        self.assertFalse(self.switched)

    def test_one_job_at_a_time_and_cancel(self):
        gate = threading.Event()
        job = self.runner.start(FakeImporter(wait=gate), {"kind": "a"}, None, None)
        with self.assertRaisesRegex(importers.ImportFailed, "already running"):
            self.runner.start(FakeImporter(), {"kind": "a"}, None, None)
        job.cancel.set()
        gate.set()
        self.wait(job)
        self.assertEqual(job.state, "cancelled")
        self.assertTrue(all(e["status"] != "running" for e in job.events))

    def test_free_project_name(self):
        ctx = importers.ImportContext(work_dir=self.dir, log=None, tool="papyrus", _taken=lambda: {"Demo", "demo-2"})
        self.assertEqual(ctx.free_project_name("Demo"), "Demo-3")
        self.assertEqual(ctx.free_project_name("Light Signal!"), "LightSignal")


class Download(unittest.TestCase):
    def test_zip_has_the_project_not_the_internals(self):
        d = Path(tempfile.mkdtemp(prefix="download-test-"))
        self.addCleanup(shutil.rmtree, d, True)
        p = d / "P"
        for f in (".project", "P.di", "P.uml", "P.notation", "NOTICE", "images/a.png", ".git/HEAD", ".gitattributes",
                  ".puppet/journal.jsonl", ".benchwrap-state/x.json"):
            (p / f).parent.mkdir(parents=True, exist_ok=True)
            (p / f).write_text("x")
        (p / "link").symlink_to("/etc/hosts")
        info = download.write_zip(p, d / "out.zip", "P", 10_000)
        names = sorted(zipfile.ZipFile(d / "out.zip").namelist())
        self.assertEqual(names, ["P/.project", "P/NOTICE", "P/P.di", "P/P.notation", "P/P.uml", "P/images/a.png"])
        self.assertEqual(info["files"], 6)
        with self.assertRaises(download.TooLarge):
            download.write_zip(p, d / "out2.zip", "P", 3)


ROUTES = r"""
import json, sys
from fastapi.testclient import TestClient
from benchwrap import main
c = TestClient(main.app)  # no startup: the puppet is never asked
out = {"importers": c.get("/api/importers").json()["importers"],
       "start": c.post("/api/importers/fake/jobs", json={"params": {}}).status_code,
       "upload": c.post("/api/importers/fake/jobs?file=doc", content=b"%PDF-" + b"x" * 300000,
                        headers={"content-type": "application/pdf"}).status_code,
       "download": c.get("/api/model/download").status_code}
print(json.dumps(out))
"""


class Routes(unittest.TestCase):
    """The switches, each in a fresh backend process (they are read at import)."""

    def run_backend(self, **env):
        import json
        import os
        import subprocess

        base = {k: v for k, v in os.environ.items() if not k.startswith(("BENCHWRAP_", "PUPPET_"))}
        r = subprocess.run([sys.executable, "-c", ROUTES], capture_output=True, text=True, timeout=60,
                           cwd=Path(__file__).resolve().parents[1],
                           env={**base, "PUPPET_URL": "http://127.0.0.1:9", "PUPPET_MODEL_DIR": "/nonexistent/m",
                                **env})
        self.assertEqual(r.returncode, 0, r.stderr[-2000:])
        return json.loads(r.stdout.strip().splitlines()[-1])

    def test_off_by_default(self):
        out = self.run_backend()
        self.assertEqual(out["importers"], [])
        self.assertEqual(out["start"], 404)
        self.assertEqual(out["download"], 403)

    def test_public_upload_refused_by_the_guard_only_as_json(self):
        # in public, a file body skips the JSON guard (the route caps it): here it reaches the route (no importer: 404)
        out = self.run_backend(BENCHWRAP_PUBLIC="1", BENCHWRAP_IMPORTERS="on")
        self.assertEqual(out["upload"], 404)
        self.assertEqual(out["download"], 403)


if __name__ == "__main__":
    unittest.main()
