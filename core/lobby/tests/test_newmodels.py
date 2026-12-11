# SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
#
# SPDX-License-Identifier: Apache-2.0

""""New model" (newmodels.py, POST /lobby/api/new): made models with fakes (no podman, no tool): a project archive
and a PDF made into their own instances, the upload handed to the backend's importer and its stages mirrored into the
steps; persisted across a lobby restart, kept until deleted (no retention), deleted by the owner only (and by the
operator's request file); the caps (stored models, disk, instances, creation rate); the refusals (no tool image,
malicious and mistyped files, oversized uploads) with the quarantine left empty and the audit log written; a failed
making leaves no half-made model; an interrupted one is made again after a restart.

    cd core/lobby && uv run python -m unittest discover -s tests -v
"""

import asyncio
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import time
import unittest
from unittest import mock
import urllib.parse

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from benchwrap_lobby import newmodels  # noqa: E402
from benchwrap_lobby.config import load_settings  # noqa: E402
from benchwrap_lobby.instances import RUNNING, STOPPED, Manager  # noqa: E402
from benchwrap_lobby.main import create_app  # noqa: E402
from test_archive import capella_project, make_zip  # noqa: E402

HERE = Path(__file__).resolve().parent

CATALOG = '''
[[model]]
id = "ife"
source = "{src}"
model = "/IFE/IFE.aird"

[[tool]]
id = "capella-7"
tool = "capella"
label = "Capella 7.0.1"
tool_version = "7.0.1"
versions = ["7.0.*"]
migrates = [">=5.0, <7.0"]
image = "capella-puppet:latest"
mode = "workbench"

[[tool]]
id = "papyrus-7"
tool = "papyrus"
label = "Papyrus 7.1.0"
tool_version = "7.1.0"
versions = ["5.*"]
profiles = ["SysML 1.6"]
image = "papyrus-puppet:latest"

[[template]]
id = "project"
kind = "project"

[[template]]
id = "eulynx"
importer = "eulynx"
tool = "papyrus"
accept = [".pdf"]
label = "From a EULYNX specification"
'''

LISTING = {"importers": [{"id": "eulynx", "label": "EULYNX specification", "tool": "papyrus", "params": [
    {"id": "spec", "type": "choice", "label": "Specification",
     "choices": [{"value": "light-signal", "label": "Light Signal Eu.Doc.32"}], "default": "light-signal"},
    {"id": "pdf", "type": "file", "label": "or a PDF", "accept": ".pdf"}]}]}


class Backend:
    """The puppet and the backend's importer routes, at the lobby's HTTP client."""

    def __init__(self):
        self.jobs: list[dict] = []  # what the lobby handed over
        self.polls = 0
        self.fail = False

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/api/status":
            return httpx.Response(200, json={"ok": True})
        if path == "/api/importers":
            return httpx.Response(200, json={"importers": [
                {"id": "project-archive", "params": [{"id": "archive", "type": "file"}]}, *LISTING["importers"]]})
        if path.startswith("/api/importers/") and path.endswith("/jobs"):
            self.jobs.append({"importer": path.split("/")[3], "params": dict(request.url.params),
                              "headers": dict(request.headers), "body": request.content})
            return httpx.Response(200, json={"job": {"id": "j1", "state": "running"}})
        if path == "/api/importers/job":
            self.polls += 1
            ev = [{"stage": "Check the archive", "status": "done", "phase": "run", "counts": {"files": 4}}]
            if self.polls < 2:
                return httpx.Response(200, json={"job": {"state": "running", "events": ev, "finished": None}})
            if self.fail:
                ev.append({"stage": "Tool and version", "status": "failed", "phase": "run", "message": "no"})
                return httpx.Response(200, json={"job": {"state": "failed", "events": ev, "error": "Tool and version: no",
                                                         "finished": 1}})
            ev += [{"stage": "Open in the modelling tool", "status": "done", "phase": "open"},
                   {"stage": "Diagrams", "status": "done", "phase": "post", "message": "3 diagrams"},
                   {"stage": "State machine A", "status": "done", "phase": "post", "counts": {"states": 9}},
                   {"stage": "Block diagrams", "status": "done", "phase": "post", "counts": {"diagrams": 1}}]
            if self.polls < 3:  # the model is open, the diagrams are being built: not ready yet
                ev[-1] = {**ev[-1], "status": "running"}
                return httpx.Response(200, json={"job": {"state": "post", "events": ev, "finished": None}})
            return httpx.Response(200, json={"job": {"state": "done", "events": ev, "finished": 2,
                                                     "model": "/IFE/IFE.aird", "meta": {"title": "IFE from the zip"}}})
        if path == "/api/diagrams":
            return httpx.Response(200, json=[{"uid": "a", "diagram": True}, {"uid": "b", "diagram": True},
                                             {"uid": "c", "diagram": True}, {"uid": "t", "diagram": False}])
        return httpx.Response(200, json={"status": "ok"})


async def fake_podman(self, *args):
    if args and args[0] == "inspect":
        return 0, "running\n", ""
    return 0, "", ""


class NewModels(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="lobby-new-test-"))
        src = self.tmp / "pristine" / "IFE"
        src.mkdir(parents=True)
        (src / "IFE.aird").write_text("<a/>")
        self.catalog = self.tmp / "catalog.toml"
        self.catalog.write_text(CATALOG.format(src=src))
        (self.tmp / "state").mkdir()
        (self.tmp / "state" / "enabled").touch()
        listing = self.tmp / "listing.py"
        listing.write_text(f"import json\nprint('loading a plugin')\nprint(json.dumps({LISTING!r}))\n")
        env = {"BENCHWRAP_CATALOG": str(self.catalog), "BENCHWRAP_STATE": str(self.tmp / "state"),
               "BENCHWRAP_DIST": str(self.tmp / "dist"), "BENCHWRAP_PUPPET_PORTS": "8971-8979",
               "BENCHWRAP_BACKEND_PORTS": "8980-8989", "BENCHWRAP_RETAIN": "1s", "BENCHWRAP_RETAIN_MAX": "0",
               "BENCHWRAP_MAX_AGE": "60s", "BENCHWRAP_RL_WRITE": "1000/1", "BENCHWRAP_RL_GENERAL": "1000/1",
               "BENCHWRAP_RL_SPAWN_IP": "100/1", "BENCHWRAP_RL_SPAWN_GLOBAL": "100/1", "BENCHWRAP_RL_CREATE": "100/1",
               "BENCHWRAP_MAX_INSTANCES": "5", "BENCHWRAP_MODELS_MAX": "5",
               "BENCHWRAP_IMPORTERS_CMD": f"{sys.executable} {listing}",
               "BENCHWRAP_BACKEND_CMD": f"{sys.executable} {HERE / 'fake_backend.py'} {{port}}",
               "BENCHWRAP_BACKEND_CWD": str(HERE)}
        self.env = mock.patch.dict(os.environ, env)
        self.env.start()
        self.podman = mock.patch.object(Manager, "_podman", fake_podman)
        self.podman.start()
        self.backend = Backend()
        await self.boot()

    async def boot(self):
        self.app = create_app(load_settings())
        self.mgr: Manager = self.app.state.manager
        await self.mgr.http.aclose()
        self.mgr.http = httpx.AsyncClient(transport=httpx.MockTransport(self.backend))
        await self.mgr.startup()
        self.mgr._reaper.cancel()
        await self.mgr._discovery
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app), base_url="http://lobby")

    async def restart(self):
        await self.client.aclose()
        await self.mgr.shutdown()
        await self.boot()

    async def asyncTearDown(self):
        await self.client.aclose()
        await self.mgr.shutdown()
        self.podman.stop()
        self.env.stop()
        shutil.rmtree(self.tmp, True)

    # ------------------------------------------------------------ helpers

    def zip(self, **kw) -> bytes:
        p = make_zip(self.tmp / f"up-{time.monotonic_ns()}.zip", capella_project(**kw))
        return p.read_bytes()

    async def new(self, body: bytes | dict, template="project", client="client-one-1234", name="Ann",
                  file="IFE.zip", title=None) -> httpx.Response:
        headers = {"x-client-id": client, "x-user": urllib.parse.quote(name)}
        url = f"/lobby/api/new?template={template}" + (f"&title={urllib.parse.quote(title)}" if title else "")
        if isinstance(body, dict):
            return await self.client.post(url, json=body, headers=headers)
        headers.update({"content-type": "application/octet-stream", "x-upload-name": urllib.parse.quote(file)})
        return await self.client.post(url, content=body, headers=headers)

    async def made(self, mid, state="ready", timeout=10) -> dict:
        for _ in range(int(timeout / 0.05)):
            c = (self.mgr.records.get(mid) or {}).get("creation") or {}
            if c.get("state") == state:
                return self.mgr.records[mid]
            await asyncio.sleep(0.05)
        self.fail(f"{mid}: {(self.mgr.records.get(mid) or {}).get('creation')}")

    def audit(self) -> list[dict]:
        p = self.mgr.log_dir / newmodels.AUDIT
        return [json.loads(x) for x in p.read_text().splitlines()] if p.exists() else []

    def quarantine_empty(self):
        q = self.mgr.quarantine.root
        self.assertEqual(list(q.iterdir()) if q.exists() else [], [])

    # ------------------------------------------------------------ making

    async def test_project_archive_becomes_its_own_model(self):
        r = await self.new(self.zip())
        self.assertEqual(r.status_code, 201, r.text)
        d = r.json()
        mid = d["model"]["id"]
        self.assertTrue(mid.startswith("in-flight-entertainment-sys"))
        self.assertEqual(d["detected"]["label"], "Capella 7.0.1")
        self.assertEqual((d["model"]["dynamic"], d["model"]["mine"], d["model"]["owner"]), (True, True, "Ann"))
        self.assertEqual(d["model"]["creation"]["state"], "creating")
        steps = {s["id"]: s for s in d["model"]["creation"]["steps"]}
        self.assertEqual(steps["detect"]["message"], "Capella 7.0.1 project → Capella 7.0.1")
        self.assertEqual(steps["upload"]["status"], "done")
        # everyone sees it at once; only its maker gets "mine"
        other = (await self.client.get("/lobby/api/models", headers={"x-client-id": "someone-else-99"})).json()
        entry = next(m for m in other["models"] if m["id"] == mid)
        self.assertFalse(entry["mine"])
        self.assertEqual((entry["tool"], entry["toolVersion"]), ("capella", "7.0.1"))
        # while the importer builds the diagrams (the job's post phase), the model is still being made
        for _ in range(200):
            steps = {s["id"]: s for s in self.mgr.records[mid]["creation"]["steps"]}
            if steps["diagrams"]["status"] == "running":
                break
            await asyncio.sleep(0.02)
        self.assertEqual(self.mgr.records[mid]["creation"]["state"], "creating")
        self.assertEqual(steps["diagrams"]["message"], "Block diagrams · 2 of 3 done")
        self.assertNotIn("counts", steps["diagrams"])
        rec = await self.made(mid)
        # the final count: the model's diagrams as the backend lists them, not the last stage's own counts
        diagrams = next(s for s in rec["creation"]["steps"] if s["id"] == "diagrams")
        self.assertEqual((diagrams["counts"], diagrams["message"]), ({"diagrams": 3, "tables": 1}, "3 diagrams, 1 table"))
        # the hand-off: the file to the built-in importer's file parameter, its name, the maker's name
        job = self.backend.jobs[0]
        self.assertEqual((job["importer"], job["params"]["file"]), ("project-archive", "archive"))
        self.assertEqual(job["headers"]["x-upload-name"], "IFE.zip")
        self.assertEqual(job["headers"]["x-user"], "Ann")
        self.assertTrue(job["body"].startswith(b"PK"))
        self.assertEqual(rec["title"], "IFE from the zip")  # the importer's title
        self.assertEqual([s["status"] for s in rec["creation"]["steps"]], ["done"] * 7)
        self.assertEqual(rec["creation"]["upload"], None)
        self.assertEqual(list(self.mgr.uploads_dir.iterdir()), [])
        self.quarantine_empty()
        inst = self.mgr.instances[mid]
        self.assertEqual(inst.state, RUNNING)
        self.assertEqual(inst.model.image, "capella-puppet:latest")
        self.assertEqual(inst.model.importers, ["project-archive"])
        self.assertEqual(inst.model.mode, "workbench")
        events = [a["event"] for a in self.audit()]
        self.assertEqual(events, ["accepted", "model-ready"])
        acc = self.audit()[0]
        self.assertEqual((acc["size"], acc["sniffed"], len(acc["sha256"]), acc["detected"]),
                         (len(job["body"]), "zip", 64, "Capella 7.0.1"))
        self.assertNotIn("client-one-1234", json.dumps(self.audit()))  # the client id is kept hashed only

    async def test_pdf_and_choice(self):
        pdf = b"%PDF-1.7\n" + b"x" * 5000
        r = await self.new(pdf, template="eulynx", file="20260320 Light Signal Eu.Doc.32.pdf")
        self.assertEqual(r.status_code, 201, r.text)
        mid = r.json()["model"]["id"]
        await self.made(mid)
        job = self.backend.jobs[-1]
        self.assertEqual((job["importer"], job["params"]["file"], job["body"]), ("eulynx", "pdf", pdf))
        self.assertEqual(self.mgr.instances[mid].model.image, "papyrus-puppet:latest")
        # the choice (a published document), checked against what the backend's listing offers
        info = (await self.client.get("/lobby/api/models")).json()["new"]
        eul = next(t for t in info["templates"] if t["id"] == "eulynx")
        self.assertEqual(eul["params"][0]["choices"][0]["value"], "light-signal")
        self.assertEqual(eul["accept"], [".pdf"])
        r = await self.new({"params": {"spec": "nope"}}, template="eulynx")
        self.assertEqual(r.status_code, 400)
        r = await self.new({"params": {"spec": "light-signal"}}, template="eulynx")
        self.assertEqual(r.status_code, 201, r.text)
        self.assertEqual(r.json()["model"]["title"], "Light Signal Eu.Doc.32")
        await self.made(r.json()["model"]["id"])
        self.assertEqual(json.loads(self.backend.jobs[-1]["body"]), {"params": {"spec": "light-signal"}})

    async def test_template_without_choices_takes_files_only(self):
        """choices = false: the dialog gets no choice parameters (no published documents to pick), a choice is refused,
        a dropped file still works."""
        self.catalog.write_text(self.catalog.read_text().replace(
            'label = "From a EULYNX specification"', 'label = "From a specification (PDF)"\nchoices = false'))
        st = self.catalog.stat()
        os.utime(self.catalog, (st.st_atime, st.st_mtime + 5))
        self.mgr.refresh_catalog()
        info = (await self.client.get("/lobby/api/models")).json()["new"]
        eul = next(t for t in info["templates"] if t["id"] == "eulynx")
        self.assertNotIn("params", eul)
        self.assertEqual(eul["label"], "From a specification (PDF)")
        r = await self.new({"params": {"spec": "light-signal"}}, template="eulynx")
        self.assertEqual((r.status_code, r.json()["error"]), (400, "params"))
        r = await self.new(b"%PDF-1.7\n" + b"x" * 5000, template="eulynx", file="spec.pdf")
        self.assertEqual(r.status_code, 201, r.text)

    async def test_refusals(self):
        r = await self.new(self.zip(ns="6.0.0", comment="6.0.1"))
        self.assertEqual(r.status_code, 422)
        d = r.json()
        self.assertEqual(d["error"], "no-image")
        self.assertIn("This is a Capella 6.0.1 project. This sandbox has Capella 7.0.1: ask an administrator to "
                      "install a Capella 6.0.1 tool image, or migrate the model to Capella 7.0.1", d["message"])
        self.assertEqual(d["migrate"], "Capella 7.0.1")
        evil = make_zip(self.tmp / "evil.zip", {**capella_project(name="P"), "../../etc/cron.d/x": "x"}).read_bytes()
        r = await self.new(evil)
        self.assertEqual((r.status_code, r.json()["error"]), (422, "unsafe"))
        r = await self.new(b"%PDF-1.4 not a zip", file="model.zip")
        self.assertEqual((r.status_code, r.json()["error"]), (415, "type"))
        r = await self.new(b"PK\x03\x04" + b"x" * 50, template="eulynx", file="spec.pdf")
        self.assertEqual(r.status_code, 415)
        r = await self.new(b"", file="x.zip")
        self.assertEqual(r.status_code, 400)
        r = await self.new(self.zip(), client="")
        self.assertEqual((r.status_code, r.json()["error"]), (400, "client"))
        r = await self.new(self.zip(), template="nope")
        self.assertEqual(r.status_code, 404)
        self.mgr.s.upload_limit = 1000
        r = await self.new(self.zip() + b"\0" * 2000)
        self.assertEqual(r.status_code, 413)
        self.assertEqual(self.mgr.records, {})
        self.quarantine_empty()
        reasons = [a["reason"] for a in self.audit() if a["event"] == "refused"]
        self.assertEqual(reasons[:5], ["no-image", "unsafe", "type", "type", "empty"])

    async def test_worker_timeout_is_a_refusal(self):
        self.mgr.s.worker_wall = 0.001
        r = await self.new(self.zip())
        self.assertEqual((r.status_code, r.json()["error"]), (422, "timeout"))
        self.quarantine_empty()

    async def test_caps(self):
        self.mgr.s.models_max = 1
        self.assertEqual((await self.new(self.zip())).status_code, 201)
        r = await self.new(self.zip())
        self.assertEqual((r.status_code, r.json()["error"]), (507, "models"))
        self.assertEqual((await self.client.get("/lobby/api/models")).json()["new"]["reason"], "models")
        self.mgr.s.models_max = 10
        self.mgr.s.models_disk_max = 1
        r = await self.new(self.zip())
        self.assertEqual((r.status_code, r.json()["error"]), (507, "disk"))
        self.mgr.s.models_disk_max = 0
        self.mgr.s.max_instances = 1  # the ife entry is stopped; the made model's instance is the one
        r = await self.new(self.zip())
        self.assertEqual((r.status_code, r.json().get("error")), (503, "capacity"), r.text)
        self.assertEqual((await self.client.get("/lobby/api/models")).json()["new"]["reason"], "capacity")

    async def test_creation_rate_per_client(self):
        from benchwrap_lobby.config import Rate
        self.mgr.s.rl_create = Rate.parse("2/3600")
        app = create_app(self.mgr.s)  # the buckets are made with the app
        client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://lobby")
        mgr2 = app.state.manager
        await mgr2.http.aclose()
        mgr2.http = httpx.AsyncClient(transport=httpx.MockTransport(self.backend))
        try:
            codes = []
            for _ in range(3):
                r = await client.post("/lobby/api/new?template=project", content=self.zip(),
                                      headers={"x-client-id": "rate-client-123", "content-type": "application/zip"})
                codes.append(r.status_code)
            self.assertEqual(codes, [201, 201, 429])
        finally:
            for t in list(mgr2._creating.values()):
                t.cancel()
            await client.aclose()
            await mgr2.shutdown()

    # ------------------------------------------------------------ lasting, deleting

    async def test_persisted_kept_and_restart(self):
        mid = (await self.new(self.zip())).json()["model"]["id"]
        await self.made(mid)
        await self.mgr.stop(self.mgr.instances[mid], "idle")
        await self.restart()
        self.assertIn(mid, self.mgr.records)
        inst = self.mgr.instances[mid]
        self.assertEqual((inst.state, inst.model.dynamic, inst.model.title), (STOPPED, True, "IFE from the zip"))
        # an imported project in its work: kept (no retention, no cap on kept copies, no max age), resumed on join
        work = self.mgr.work_dir(mid)
        (work / "import" / "IFE").mkdir(parents=True)
        (work / "import" / "IFE" / ".project").write_text("<projectDescription><name>IFE</name></projectDescription>")
        await asyncio.sleep(1.1)
        await self.mgr.prune(now=time.time() + 30 * 86400)
        self.assertTrue(work.exists())
        kept = self.mgr.kept(inst)
        self.assertIsNone(kept["until"])
        desc = (await self.client.get(f"/lobby/api/models/{mid}")).json()
        self.assertIsNone(desc["kept"]["until"])
        self.assertEqual(desc["creation"], {"state": "ready"})
        r = await self.client.post(f"/lobby/api/models/{mid}/join?fresh=1", headers={"x-client-id": "x"})
        self.assertEqual(r.status_code, 409)
        r = await self.client.post(f"/lobby/api/models/{mid}/join", headers={"x-client-id": "x"})
        self.assertEqual((r.status_code, r.json()["copy"]), (202, "resumed"))

    async def test_delete_owner_only(self):
        mid = (await self.new(self.zip())).json()["model"]["id"]
        await self.made(mid)
        r = await self.client.delete(f"/lobby/api/models/{mid}", headers={"x-client-id": "someone-else-99"})
        self.assertEqual(r.status_code, 403)
        r = await self.client.delete(f"/lobby/api/models/{mid}")
        self.assertEqual(r.status_code, 403)
        r = await self.client.delete("/lobby/api/models/ife", headers={"x-client-id": "client-one-1234"})
        self.assertEqual(r.status_code, 403)  # a catalog entry
        self.assertIn(mid, self.mgr.records)
        work = self.mgr.work_dir(mid)
        r = await self.client.delete(f"/lobby/api/models/{mid}", headers={"x-client-id": "client-one-1234"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertNotIn(mid, self.mgr.records)
        self.assertNotIn(mid, self.mgr.instances)
        self.assertFalse(work.exists())
        self.assertNotIn(mid, json.loads((self.mgr.s.state / "models.json").read_text())["models"])
        self.assertEqual((await self.client.get(f"/lobby/api/models/{mid}")).status_code, 404)
        events = [a["event"] for a in self.audit()]
        self.assertIn("delete-refused", events)
        self.assertEqual(events[-1], "delete")

    async def test_operator_delete(self):
        mid = (await self.new(self.zip())).json()["model"]["id"]
        await self.made(mid)
        self.mgr.requests_dir.mkdir(parents=True, exist_ok=True)
        (self.mgr.requests_dir / f"delete-{mid}").write_text("")
        await self.mgr.operator_requests()
        self.assertNotIn(mid, self.mgr.records)
        self.assertEqual(list(self.mgr.requests_dir.iterdir()), [])
        self.assertEqual(self.audit()[-1]["by"], "operator")

    async def test_failed_making_leaves_nothing(self):
        self.backend.fail = True
        mid = (await self.new(self.zip())).json()["model"]["id"]
        rec = await self.made(mid, "failed")
        self.assertIn("Tool and version: no", rec["creation"]["error"])
        inst = self.mgr.instances[mid]
        self.assertEqual(inst.state, STOPPED)
        self.assertFalse(self.mgr.work_dir(mid).exists())
        self.assertEqual(list(self.mgr.uploads_dir.iterdir()), [])
        d = (await self.client.get(f"/lobby/api/models/{mid}")).json()
        self.assertEqual(d["creation"]["state"], "failed")
        self.assertEqual((await self.client.post(f"/lobby/api/models/{mid}/join")).status_code, 409)
        self.assertEqual(self.mgr.made_count(), 0)  # a failed card counts toward no cap
        await self.mgr.expire_failed(now=time.time() + newmodels.FAILED_KEEP + 1)
        self.assertNotIn(mid, self.mgr.records)

    async def test_interrupted_making_resumes_after_restart(self):
        self.backend.polls = -10**9  # the job never finishes before the restart
        mid = (await self.new(self.zip())).json()["model"]["id"]
        for _ in range(100):
            if self.mgr.records[mid]["creation"]["steps"][3]["status"] == "done":
                break
            await asyncio.sleep(0.05)
        rec = self.mgr.records[mid]
        rec["creation"]["handedOff"] = False  # as if the lobby died before the hand-off
        self.mgr._creating[mid].cancel()
        self.mgr.save_records()
        upload = self.mgr.uploads_dir / rec["creation"]["upload"]
        self.assertTrue(upload.is_file())
        self.backend.polls = 0
        await self.restart()
        await self.made(mid)
        self.assertFalse(upload.exists())


if __name__ == "__main__":
    unittest.main()
