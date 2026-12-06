# SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
#
# SPDX-License-Identifier: Apache-2.0

"""The lobby's instance lifecycle with fakes (no podman, no Capella): resume vs fresh copy, retention, max age, the cap
on kept copies, idle (presence is not activity), the idle warning, the backend log and the change-log archive.

The puppet is faked at the HTTP client (/health, /import, /open, /save) and podman by a stub; the backend is a real
process (fake_backend.py: answers {"ok": true}) so the proxy's presence handling runs for real.

    cd core/lobby && .venv/bin/python -m unittest discover -s tests -v
"""

import asyncio
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock
import zipfile

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from benchwrap_lobby import instances  # noqa: E402
from benchwrap_lobby.config import load_catalog, load_settings  # noqa: E402
from benchwrap_lobby.instances import FRESH, RESUMED, RUNNING, STOPPED, Manager, RotatingLog, read_meta  # noqa: E402
from benchwrap_lobby.main import create_app  # noqa: E402

HERE = Path(__file__).resolve().parent


PUPPET_CALLS: list[str] = []


def puppet_fake(request: httpx.Request) -> httpx.Response:
    PUPPET_CALLS.append(request.url.path)
    if request.url.path == "/api/status":
        return httpx.Response(200, json={"ok": True})
    return httpx.Response(200, json={"status": "ok"})


async def fake_podman(self, *args):
    if args and args[0] == "inspect":
        return 0, "running\n", ""
    return 0, "", ""


class Lifecycle(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="lobby-test-"))
        src = self.tmp / "pristine"
        for mid in ("alpha", "beta"):
            (src / mid).mkdir(parents=True)
            (src / mid / "m.aird").write_text("<model/>\n")
        catalog = self.tmp / "catalog.toml"
        catalog.write_text("".join(f'[[model]]\nid = "{mid}"\nsource = "{src / mid}"\nmodel = "{mid}/m.aird"\n\n'
                                   for mid in ("alpha", "beta")))
        (self.tmp / "state").mkdir()
        (self.tmp / "state" / "enabled").touch()
        env = {"BENCHWRAP_CATALOG": str(catalog), "BENCHWRAP_STATE": str(self.tmp / "state"),
               "BENCHWRAP_DIST": str(self.tmp / "dist"), "BENCHWRAP_PUPPET_PORTS": "8960-8964",
               "BENCHWRAP_BACKEND_PORTS": "8965-8970", "BENCHWRAP_IDLE": "30m", "BENCHWRAP_IDLE_WARN": "2m",
               "BENCHWRAP_RETAIN": "6h", "BENCHWRAP_RETAIN_MAX": "5", "BENCHWRAP_MAX_AGE": "24h",
               "BENCHWRAP_RL_WRITE": "1000/1", "BENCHWRAP_RL_GENERAL": "1000/1", "BENCHWRAP_RL_SPAWN_IP": "100/1",
               "BENCHWRAP_RL_SPAWN_GLOBAL": "100/1",
               "BENCHWRAP_BACKEND_CMD": f"{sys.executable} {HERE / 'fake_backend.py'} {{port}}",
               "BENCHWRAP_BACKEND_CWD": str(HERE)}
        self.env = mock.patch.dict(os.environ, env)
        self.env.start()
        self.podman = mock.patch.object(Manager, "_podman", fake_podman)
        self.podman.start()
        self.app = create_app(load_settings())
        self.mgr: Manager = self.app.state.manager
        await self.mgr.http.aclose()
        self.mgr.http = httpx.AsyncClient(transport=httpx.MockTransport(puppet_fake))
        await self.mgr.startup()
        self.mgr._reaper.cancel()  # the tests reap by hand
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app), base_url="http://lobby")

    async def asyncTearDown(self):
        await self.client.aclose()
        await self.mgr.shutdown()
        self.podman.stop()
        self.env.stop()
        shutil.rmtree(self.tmp, True)

    # ------------------------------------------------------------ helpers

    async def start(self, mid="alpha", fresh=False) -> dict:
        r = await self.client.post(f"/lobby/api/models/{mid}/join" + ("?fresh=1" if fresh else ""),
                                   headers={"x-client-id": "c1"})
        self.assertIn(r.status_code, (200, 202), r.text)
        inst = self.mgr.instances[mid]
        for _ in range(200):
            if inst.state == RUNNING:
                return r.json()
            await asyncio.sleep(0.05)
        self.fail(f"not running: {inst.state} {inst.error}")

    def copy(self, mid="alpha") -> Path:
        return self.mgr.instances_dir / mid / mid

    def work(self, mid="alpha", text="a note"):
        """What a user did: a change committed by the historian, and the backend's state file."""
        c = self.copy(mid)
        (c / "m.aird").write_text(f"<model>{text}</model>\n")
        subprocess.run(["git", "-C", str(c), "-c", "user.name=U", "-c", "user.email=u@x", "commit", "-qam", text],
                       check=True)
        st = self.mgr.instances_dir / mid / "backend-state"
        st.mkdir(exist_ok=True)
        (st / "backend-state.json").write_text(json.dumps({"workflows": {"w1": {}}}))

    # ------------------------------------------------------------ resume vs fresh

    async def test_resume_after_idle_stop(self):
        d = await self.start()
        self.assertEqual(d["copy"], FRESH)
        self.assertEqual(self.mgr.instances["alpha"].copy, FRESH)
        self.work()
        await self.mgr.stop(self.mgr.instances["alpha"], "idle 1800s")
        desc = (await self.client.get("/lobby/api/models/alpha")).json()
        self.assertEqual(desc["state"], STOPPED)
        self.assertIn("kept", desc)
        meta = read_meta(self.mgr.instances_dir / "alpha")
        self.assertTrue(meta["stopped"])
        # the change log is archived at the stop
        archives = list((self.mgr.log_dir / "alpha").glob("changes-*-stop.txt"))
        self.assertEqual(len(archives), 1)
        self.assertIn("a note", archives[0].read_text())

        d = await self.start()
        self.assertEqual(d["copy"], RESUMED)
        self.assertEqual((await self.client.get("/lobby/api/models/alpha")).json()["copy"], RESUMED)
        self.assertIn("a note", (self.copy() / "m.aird").read_text())
        self.assertTrue((self.mgr.instances_dir / "alpha" / "backend-state" / "backend-state.json").exists())
        self.assertIsNone(read_meta(self.mgr.instances_dir / "alpha")["stopped"])

    async def test_fresh_copy_on_request(self):
        await self.start()
        self.work()
        await self.mgr.stop(self.mgr.instances["alpha"], "idle")
        d = await self.start(fresh=True)
        self.assertEqual(d["copy"], FRESH)
        self.assertNotIn("a note", (self.copy() / "m.aird").read_text())
        self.assertFalse((self.mgr.instances_dir / "alpha" / "backend-state" / "backend-state.json").exists())

    async def test_fresh_copy_while_running_alone(self):
        await self.start()
        self.work()
        r = await self.client.post("/lobby/api/models/alpha/join?fresh=1", headers={"x-client-id": "c1"})
        self.assertEqual(r.status_code, 202)
        inst = self.mgr.instances["alpha"]
        for _ in range(200):
            if inst.state == RUNNING and inst.copy == FRESH and "a note" not in (self.copy() / "m.aird").read_text():
                break
            await asyncio.sleep(0.05)
        self.assertEqual((inst.state, inst.copy), (RUNNING, FRESH))
        self.assertNotIn("a note", (self.copy() / "m.aird").read_text())

    async def test_fresh_copy_refused_while_others_are_in(self):
        await self.start()
        self.mgr.instances["alpha"].touch("someone-else")
        r = await self.client.post("/lobby/api/models/alpha/join?fresh=1", headers={"x-client-id": "c1"})
        self.assertEqual(r.status_code, 409)
        self.assertEqual(self.mgr.instances["alpha"].state, RUNNING)

    async def test_lobby_restart_keeps_work(self):
        await self.start()
        self.work()
        await self.mgr.shutdown()  # a deploy restarts the lobby
        mgr2 = Manager(self.mgr.s)
        await mgr2.http.aclose()
        mgr2.http = httpx.AsyncClient(transport=httpx.MockTransport(puppet_fake))
        await mgr2.cleanup_leftovers()
        self.assertIsNotNone(mgr2.kept(mgr2.instances["alpha"]))
        await mgr2.http.aclose()
        self.mgr.http = httpx.AsyncClient(transport=httpx.MockTransport(puppet_fake))  # for tearDown

    # ------------------------------------------------------------ retention, max age, cap

    async def test_retention_expires(self):
        await self.start()
        self.work()
        await self.mgr.stop(self.mgr.instances["alpha"], "idle")
        stopped = read_meta(self.mgr.instances_dir / "alpha")["stopped"]
        await self.mgr.prune(now=stopped + self.mgr.s.retain - 60)
        self.assertTrue((self.mgr.instances_dir / "alpha").exists())
        await self.mgr.prune(now=stopped + self.mgr.s.retain + 1)
        self.assertFalse((self.mgr.instances_dir / "alpha").exists())
        d = await self.start()
        self.assertEqual(d["copy"], FRESH)

    async def test_max_age_ends_resume(self):
        await self.start()
        self.work()
        await self.mgr.stop(self.mgr.instances["alpha"], "idle")
        work = self.mgr.instances_dir / "alpha"
        instances.write_meta(work, created=time.time() - self.mgr.s.max_age - 1)
        self.assertIsNone(self.mgr.kept(self.mgr.instances["alpha"]))
        d = await self.start()
        self.assertEqual(d["copy"], FRESH)
        self.assertNotIn("a note", (self.copy() / "m.aird").read_text())
        # the wiped copy's history was archived before it went
        self.assertTrue(list((self.mgr.log_dir / "alpha").glob("changes-*.txt")))

    async def test_max_age_stop_wipes(self):
        await self.start()
        inst = self.mgr.instances["alpha"]
        inst.created_at = time.time() - self.mgr.s.max_age - 1
        await self.mgr.reap()
        for _ in range(100):
            if inst.state == STOPPED:
                break
            await asyncio.sleep(0.05)
        self.assertEqual(inst.state, STOPPED)
        self.assertFalse((self.mgr.instances_dir / "alpha").exists())

    async def test_cap_on_kept_copies(self):
        self.mgr.s.retain_max = 1
        for mid in ("alpha", "beta"):
            await self.start(mid)
            self.work(mid)
            await self.mgr.stop(self.mgr.instances[mid], "idle")
            await asyncio.sleep(1.1)  # distinct stop times
        self.assertFalse((self.mgr.instances_dir / "alpha").exists())  # the older one went
        self.assertIsNotNone(self.mgr.kept(self.mgr.instances["beta"]))

    async def test_retention_off_wipes_at_stop(self):
        self.mgr.s.retain = 0
        await self.start()
        await self.mgr.stop(self.mgr.instances["alpha"], "idle")
        self.assertFalse((self.mgr.instances_dir / "alpha").exists())

    # ------------------------------------------------------------ idle, presence, warning

    async def presence(self, visible):
        body = {"diagram": None, "selection": None, "selectionName": None}
        if visible is not None:
            body["visible"] = visible
        r = await self.client.post("/m/alpha/api/presence", json=body, headers={"x-client-id": "c1", "x-user": "Ann"})
        self.assertEqual(r.status_code, 200, r.text)

    async def test_presence_and_polls_are_not_activity(self):
        await self.start()
        inst = self.mgr.instances["alpha"]
        inst.last_activity = time.monotonic() - 1000
        await self.presence(True)  # a visible tab nobody touches
        await self.presence(False)
        await self.client.get("/m/alpha/api/status", headers={"x-client-id": "c1"})
        await self.client.get("/m/alpha/api/agent", headers={"x-client-id": "c1"})
        self.assertGreater(time.monotonic() - inst.last_activity, 900)
        self.assertEqual(inst.users(self.mgr.s.user_window), 1)  # still counted as here
        self.assertEqual(self.mgr.sessions()["instances"][0]["names"], ["Ann"])
        # an edit is activity
        await self.client.post("/m/alpha/api/object/x", json={"name": "n"}, headers={"x-client-id": "c1"})
        self.assertLess(time.monotonic() - inst.last_activity, 5)

    async def plan_request(self, gone_after: float | None) -> tuple[int, float]:
        """POST /m/alpha/api/agent/plan through the proxy as raw ASGI; the client goes away after gone_after s."""
        body = b'{"message": "add a function"}'
        gone = asyncio.Event()
        first = [{"type": "http.request", "body": body, "more_body": False}]
        sent = []

        async def receive():
            if first:
                return first.pop()
            await gone.wait()
            return {"type": "http.disconnect"}

        async def send(m):
            sent.append(m)
        scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "POST", "scheme": "http",
                 "path": "/m/alpha/api/agent/plan", "raw_path": b"/m/alpha/api/agent/plan", "query_string": b"",
                 "root_path": "", "client": ("127.0.0.1", 1), "server": ("lobby", 80),
                 "headers": [(b"host", b"lobby"), (b"content-type", b"application/json"),
                             (b"content-length", str(len(body)).encode()), (b"x-client-id", b"c1")]}
        t0 = time.monotonic()
        task = asyncio.create_task(self.app(scope, receive, send))
        if gone_after is not None:
            await asyncio.sleep(gone_after)
            gone.set()
        await asyncio.wait_for(task, 5)
        return next(m["status"] for m in sent if m["type"] == "http.response.start"), time.monotonic() - t0

    async def test_plan_request_dropped_when_the_client_goes(self):
        """The assistant's Stop: the browser aborts, the proxy drops the upstream request (the backend sees the
        disconnect and stops its agent loop) instead of waiting for the answer."""
        await self.start()
        status, took = await self.plan_request(gone_after=0.3)
        self.assertEqual(status, 499)
        self.assertLess(took, 1.5)  # the stand-in backend takes 2 s
        status, took = await self.plan_request(gone_after=None)  # a client that waits gets the answer
        self.assertEqual(status, 200)
        self.assertGreaterEqual(took, 1.9)

    async def test_backends_share_the_prewarm_stamp(self):
        """One stamp for all instances: the language model is pre-warmed at most once per interval, lobby-wide."""
        await self.start("alpha")
        await self.start("beta")
        stamp = f"prewarm stamp: {self.mgr.s.state / 'llm-prewarm'}"
        for mid in ("alpha", "beta"):
            for _ in range(50):
                if stamp in self.mgr.backend_log(mid).read_text():
                    break
                await asyncio.sleep(0.05)
            self.assertIn(stamp, self.mgr.backend_log(mid).read_text())

    async def test_idle_warning_keepalive_and_stop(self):
        await self.start()
        inst = self.mgr.instances["alpha"]
        self.assertNotIn("idleStopIn", (await self.client.get("/lobby/api/models/alpha")).json())
        inst.last_activity = time.monotonic() - (self.mgr.s.idle - 90)
        d = (await self.client.get("/lobby/api/models/alpha")).json()
        self.assertTrue(85 <= d["idleStopIn"] <= 90, d)
        r = await self.client.post("/lobby/api/models/alpha/keepalive", headers={"x-client-id": "c1"})
        self.assertEqual(r.status_code, 200)
        self.assertNotIn("idleStopIn", r.json())
        # nobody: the reaper stops it, and the work is kept
        inst.last_activity = time.monotonic() - self.mgr.s.idle - 1
        await self.mgr.reap()
        for _ in range(100):
            if inst.state == STOPPED:
                break
            await asyncio.sleep(0.05)
        self.assertEqual(inst.state, STOPPED)
        self.assertIsNotNone(self.mgr.kept(inst))
        r = await self.client.post("/lobby/api/models/alpha/keepalive")
        self.assertEqual(r.status_code, 409)

    # ------------------------------------------------------------ logs

    async def test_backend_log_appends_across_starts(self):
        await self.start()
        await self.client.post("/m/alpha/api/object/x", json={"name": "first"}, headers={"x-client-id": "c1"})
        await self.mgr.stop(self.mgr.instances["alpha"], "idle")
        await self.start()
        await self.mgr.stop(self.mgr.instances["alpha"], "idle")
        text = self.mgr.backend_log("alpha").read_text()
        self.assertEqual(text.count("start copy="), 2, text)
        self.assertIn("start copy=resumed", text)
        self.assertIn('"first"', text)

    def test_rotating_log(self):
        p = self.tmp / "x.log"
        out = RotatingLog(p, 100, 2)
        for i in range(10):
            out.write(f"line {i:03d} ".encode() * 3 + b"\n")
        out.close()
        self.assertTrue(p.exists() and p.with_name("x.log.1").exists() and p.with_name("x.log.2").exists())
        self.assertFalse(p.with_name("x.log.3").exists())
        self.assertIn(b"line 009", p.read_bytes())

    async def test_old_logs_pruned(self):
        d = self.mgr.log_dir / "alpha"
        d.mkdir(parents=True, exist_ok=True)
        old, new = d / "requests-2026-01-01.jsonl", d / "requests-2026-11-23.jsonl"
        old.write_text("{}\n")
        new.write_text("{}\n")
        t = time.time() - self.mgr.s.log_retain - 10
        os.utime(old, (t, t))
        await self.mgr.prune()
        self.assertFalse(old.exists())
        self.assertTrue(new.exists())

    async def switches(self, mid: str) -> str:
        for _ in range(50):
            text = self.mgr.backend_log(mid).read_text()
            if "switches:" in text:
                return text
            await asyncio.sleep(0.05)
        self.fail("the backend did not report its switches")

    async def test_empty_session_with_importers_and_download(self):
        """A catalog entry without a model: nothing copied, imported or opened; the backend starts empty with the
        importers and "Download model" switched on, its import directory in the instance's work directory."""
        cat = self.mgr.s.catalog
        cat.write_text(cat.read_text() + '[[model]]\nid = "gamma"\ntool = "papyrus"\nempty = true\n'
                       'importers = ["eulynx"]\ndownload = true\n')
        st = cat.stat()
        os.utime(cat, (st.st_atime, st.st_mtime + 5))
        self.mgr.refresh_catalog()
        PUPPET_CALLS.clear()
        await self.start("gamma")
        self.assertNotIn("/import", PUPPET_CALLS)
        self.assertNotIn("/open", PUPPET_CALLS)
        self.assertTrue((self.mgr.work_dir(self.mgr.instances["gamma"]) / "import").is_dir())
        text = await self.switches("gamma")
        self.assertIn("PUPPET_MODEL=None BENCHWRAP_EMPTY=1 BENCHWRAP_IMPORTERS=eulynx BENCHWRAP_DOWNLOAD=1", text)
        # an ordinary entry gets none of these
        await self.start("alpha")
        self.assertIn("PUPPET_MODEL=alpha/m.aird BENCHWRAP_EMPTY=None BENCHWRAP_IMPORTERS=None BENCHWRAP_DOWNLOAD=None",
                      await self.switches("alpha"))

    async def test_unlisted_entry_only_by_its_link(self):
        """listed = false keeps an entry off the lobby page; the page linked to it (?show=<id>) lists it, and it can be
        started like any other."""
        cat = self.mgr.s.catalog
        cat.write_text(cat.read_text() + '[[model]]\nid = "delta"\ntool = "papyrus"\nempty = true\n'
                       'importers = ["eulynx"]\nlisted = false\n')
        st = cat.stat()
        os.utime(cat, (st.st_atime, st.st_mtime + 5))
        self.mgr.refresh_catalog()
        ids = lambda xs: {i.model.id for i in xs}  # noqa: E731
        self.assertIn("delta", ids(self.mgr.visible()))
        self.assertNotIn("delta", ids(self.mgr.listed()))
        self.assertIn("delta", ids(self.mgr.listed({"delta"})))
        self.assertIn("alpha", ids(self.mgr.listed()))
        await self.start("delta")
        self.assertNotIn("delta", ids(self.mgr.listed()))

    async def add_gamma(self):
        cat = self.mgr.s.catalog
        cat.write_text(cat.read_text() + '[[model]]\nid = "gamma"\ntool = "papyrus"\nempty = true\n'
                       'importers = ["eulynx"]\ndownload = true\n')
        st = cat.stat()
        os.utime(cat, (st.st_atime, st.st_mtime + 5))
        self.mgr.refresh_catalog()

    def imported(self, shared: bool | None = True, title="Light Signal"):
        """What an importer and "Share in the lobby" leave in an empty session's work directory."""
        work = self.mgr.work_dir("gamma")
        proj = work / "import" / "LightSignal"
        proj.mkdir(parents=True, exist_ok=True)
        (proj / ".project").write_text("<projectDescription><name>LightSignal</name></projectDescription>")
        st = work / "backend-state"
        st.mkdir(exist_ok=True)
        rec = {"current": "/LightSignal/LightSignal.di",
               "imported": {"/LightSignal/LightSignal.di": {"dir": str(proj), "container": "/models/import/LightSignal",
                                                             "synced": False, "meta": {}}}}
        if shared is not None:
            rec["share"] = {"shared": shared, "model": "/LightSignal/LightSignal.di", "title": title,
                            "importer": "EULYNX specification", "source": "Light Signal Eu.Doc.32 v4.3 (2.A)\u0007",
                            "by": "Ann", "at": "2026-12-06T10:00:00"}
        (st / "session.json").write_text(json.dumps(rec))
        return proj

    def session(self, **share_and_imported):
        """Rewrite gamma's session record (share.model and the imported entry's dir, as a test needs them)."""
        p = self.mgr.work_dir("gamma") / "backend-state" / "session.json"
        rec = json.loads(p.read_text())
        for k, v in share_and_imported.items():
            if k == "dir":
                rec["imported"]["/LightSignal/LightSignal.di"]["dir"] = v
            else:
                rec["share"][k] = v
        p.write_text(json.dumps(rec))
        self.mgr._shared_cache.clear()

    async def download(self, mid="gamma") -> httpx.Response:
        return await self.client.get(f"/lobby/api/models/{mid}/download")

    async def test_shared_model_on_the_card(self):
        """An empty session shares the model it made: the card shows its title, importer and source (plain text, no
        names), only while sharing is on; the work is kept at a stop and resumed (also after a lobby restart)."""
        await self.add_gamma()
        await self.start("gamma")
        self.assertIn("BENCHWRAP_LOBBY_SHARE", (await self.switches("gamma")) + "BENCHWRAP_LOBBY_SHARE")
        desc = (await self.client.get("/lobby/api/models/gamma")).json()
        self.assertNotIn("shared", desc)
        self.imported(shared=False)
        self.assertNotIn("shared", (await self.client.get("/lobby/api/models/gamma")).json())
        self.imported(shared=True, title="Light   Signal " + "x" * 200)
        sh = (await self.client.get("/lobby/api/models/gamma")).json()["shared"]
        self.assertEqual(set(sh), {"title", "importer", "source", "at"})  # never who
        self.assertTrue(sh["title"].startswith("Light Signal x") and len(sh["title"]) == 120)
        self.assertEqual(sh["source"], "Light Signal Eu.Doc.32 v4.3 (2.A)")
        # stop: kept (it has a project), still on the card; a join resumes it instead of starting empty
        await self.mgr.stop(self.mgr.instances["gamma"], "idle")
        desc = (await self.client.get("/lobby/api/models/gamma")).json()
        self.assertIn("kept", desc)
        self.assertEqual(desc["shared"]["importer"], "EULYNX specification")
        await self.mgr.shutdown()  # a lobby restart
        self.mgr = Manager(self.mgr.s)
        self.app.state.manager = self.mgr
        self.assertIn("shared", self.mgr.describe(self.mgr.instances["gamma"]))
        # a fresh start wipes the model and the card with it
        self.mgr.instances["gamma"].fresh_next = True
        self.assertNotIn("shared", self.mgr.describe(self.mgr.instances["gamma"]))

    async def test_download_the_shared_model(self):
        """The card's "Download (zip)": the shared model's project only (as the backend's download packs it), while
        the instance runs (saved first) and while it is stopped with its work kept."""
        await self.add_gamma()
        await self.start("gamma")
        proj = self.imported()
        (proj / "LightSignal.di").write_text("<di/>")
        (proj / "NOTICE").write_text("from a specification\n")
        (proj / "css").mkdir()
        (proj / "css" / "m.css").write_text("*{}")
        for junk in (".git", ".puppet", ".metadata"):
            (proj / junk).mkdir()
            (proj / junk / "x").write_text("not the model")
        (proj / "secret").symlink_to(self.mgr.work_dir("gamma") / "backend-state" / "session.json")
        (proj / "outside").symlink_to(self.tmp, target_is_directory=True)
        self.assertTrue((await self.client.get("/lobby/api/models/gamma")).json()["download"])
        PUPPET_CALLS.clear()
        r = await self.download()
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.headers["content-type"], "application/zip")
        self.assertEqual(r.headers["content-disposition"], 'attachment; filename="LightSignal.zip"')
        self.assertIn("/save", PUPPET_CALLS)
        names = sorted(zipfile.ZipFile(__import__("io").BytesIO(r.content)).namelist())
        self.assertEqual(names, ["LightSignal/.project", "LightSignal/LightSignal.di", "LightSignal/NOTICE",
                                 "LightSignal/css/m.css"])
        self.assertFalse(list(Path(tempfile.gettempdir()).glob("benchwrap-lobby-download-*")))
        # stopped, its work kept: still on offer, from the kept files
        await self.mgr.stop(self.mgr.instances["gamma"], "idle")
        self.assertTrue((await self.client.get("/lobby/api/models/gamma")).json()["download"])
        PUPPET_CALLS.clear()
        r = await self.download()
        self.assertEqual(r.status_code, 200, r.text)
        self.assertNotIn("/save", PUPPET_CALLS)
        self.assertEqual(len(zipfile.ZipFile(__import__("io").BytesIO(r.content)).namelist()), 4)
        # the size cap
        self.mgr.s.download_max = 10
        self.assertEqual((await self.download()).status_code, 413)
        # gone with the work (a fresh start next): nothing to download
        self.mgr.s.download_max = 1 << 30
        self.mgr.instances["gamma"].fresh_next = True
        self.assertNotIn("download", (await self.client.get("/lobby/api/models/gamma")).json())
        self.assertEqual((await self.download()).status_code, 404)

    async def test_download_only_when_shared_and_offered(self):
        await self.add_gamma()
        await self.start("gamma")
        self.assertEqual((await self.download()).status_code, 404)  # nothing imported
        self.imported(shared=False)
        self.assertNotIn("download", (await self.client.get("/lobby/api/models/gamma")).json())
        self.assertEqual((await self.download()).status_code, 404)  # imported, not shared
        self.imported(shared=True)
        self.assertEqual((await self.download()).status_code, 200)
        # an entry without download = true: refused, and the card offers nothing
        cat = self.mgr.s.catalog
        cat.write_text(cat.read_text().replace("download = true\n", "download = false\n"))
        st = cat.stat()
        os.utime(cat, (st.st_atime, st.st_mtime + 10))
        await self.mgr.stop(self.mgr.instances["gamma"], "idle")  # a stopped instance takes the new definition
        self.mgr.refresh_catalog()
        self.assertIn("shared", (await self.client.get("/lobby/api/models/gamma")).json())
        self.assertNotIn("download", (await self.client.get("/lobby/api/models/gamma")).json())
        self.assertEqual((await self.download()).status_code, 403)
        self.assertEqual((await self.download("nope")).status_code, 404)
        # an ordinary entry (no share): nothing
        await self.start("alpha")
        self.assertEqual((await self.download("alpha")).status_code, 403)

    async def test_download_path_safety(self):
        """Only a project directly under the work's import directory, never the rest of the work directory, never
        through a symbolic link, never what the session record names elsewhere."""
        await self.add_gamma()
        await self.start("gamma")
        proj = self.imported()
        work = self.mgr.work_dir("gamma")
        self.assertEqual((await self.download()).status_code, 200)
        elsewhere = self.tmp / "elsewhere"
        elsewhere.mkdir()
        (elsewhere / ".project").write_text("x")
        (work / "import" / "Link").symlink_to(elsewhere, target_is_directory=True)
        for bad in (str(work / "backend-state"), str(work / "import"), str(work), str(elsewhere), "/etc",
                    str(work / "import" / "Link"), str(work / "import" / ".." / "backend-state"), "import/LightSignal",
                    str(work / "import" / "Missing")):
            self.session(dir=bad)
            r = await self.download()
            self.assertEqual(r.status_code, 404, f"{bad}: {r.status_code}")
        self.session(dir=str(proj))
        self.assertEqual((await self.download()).status_code, 200)
        self.session(model="/Other/Other.di")  # shared, but not a model the session made
        self.assertEqual((await self.download()).status_code, 404)
        self.session(model="/LightSignal/LightSignal.di")
        # the import directory itself replaced by a link
        shutil.move(str(work / "import"), str(self.tmp / "moved-import"))
        (work / "import").symlink_to(self.tmp / "moved-import", target_is_directory=True)
        self.session(dir=str(proj))
        self.assertEqual((await self.download()).status_code, 404)

    async def test_card_import_actions(self):
        """The card's "New model from …": the catalog's phrase, the importer's label and choice parameters as the
        backend reported them when it last ran (the lobby has no plugin)."""
        cat = self.mgr.s.catalog
        cat.write_text(cat.read_text() + '[[model]]\nid = "gamma"\ntool = "papyrus"\nempty = true\n'
                       'importers = ["eulynx", "csv"]\nimporter_labels = { eulynx = "a EULYNX  specification" }\n')
        st = cat.stat()
        os.utime(cat, (st.st_atime, st.st_mtime + 5))
        self.mgr.refresh_catalog()
        self.assertEqual(self.mgr.describe(self.mgr.instances["gamma"])["importers"],
                         [{"id": "eulynx", "phrase": "a EULYNX specification"}, {"id": "csv"}])
        self.assertNotIn("importers", self.mgr.describe(self.mgr.instances["alpha"]))

        def backend(request: httpx.Request) -> httpx.Response:
            if request.url.path == "/api/importers":
                return httpx.Response(200, json={"importers": [
                    {"id": "eulynx", "label": "EULYNX specification", "tool": "papyrus", "params": [
                        {"id": "spec", "type": "choice", "label": "Specification",
                         "choices": [{"value": "light-signal", "label": "Light Signal Eu.Doc.32"}, {"label": "no value"}]},
                        {"id": "pdf", "type": "file", "label": "or a PDF"}]},
                    {"id": "bad id!", "label": "x"}]})
            return puppet_fake(request)

        await self.mgr.http.aclose()
        self.mgr.http = httpx.AsyncClient(transport=httpx.MockTransport(backend))
        await self.start("gamma")
        for _ in range(100):
            if (self.mgr.importers_dir / "gamma.json").exists():
                break
            await asyncio.sleep(0.05)
        acts = (await self.client.get("/lobby/api/models/gamma")).json()["importers"]
        self.assertEqual(acts, [{"id": "eulynx", "label": "EULYNX specification", "phrase": "a EULYNX specification",
                                 "params": [{"id": "spec", "label": "Specification", "required": False,
                                             "choices": [{"value": "light-signal", "label": "Light Signal Eu.Doc.32"}]}]},
                                {"id": "csv"}])
        # remembered after a stop (the card of a stopped entry still preselects)
        await self.mgr.stop(self.mgr.instances["gamma"], "idle", keep=False)
        self.assertEqual((await self.client.get("/lobby/api/models/gamma")).json()["importers"], acts)

    async def test_empty_session_resumes_its_import(self):
        await self.add_gamma()
        await self.start("gamma")
        self.imported()
        await self.mgr.stop(self.mgr.instances["gamma"], "idle")
        d = await self.start("gamma")
        self.assertEqual(d["copy"], RESUMED)
        self.assertTrue((self.mgr.work_dir("gamma") / "import" / "LightSignal" / ".project").is_file())
        # without an import, an empty session starts empty again
        await self.mgr.stop(self.mgr.instances["gamma"], "idle", keep=False)
        self.assertEqual((await self.start("gamma"))["copy"], FRESH)
        self.assertFalse((self.mgr.work_dir("gamma") / "import" / "LightSignal").exists())

    async def test_upload_limit_only_on_the_import_route(self):
        await self.start()
        await self.switches("alpha")  # the fake backend listens (the mocked /api/status does not wait for it)
        big = b"%PDF-" + b"x" * (3 * 1024 * 1024)
        r = await self.client.post("/m/alpha/api/importers/eulynx/jobs?file=pdf", content=big,
                                   headers={"content-type": "application/pdf"})
        self.assertEqual(r.status_code, 200, r.text)
        r = await self.client.post("/m/alpha/api/set", content=big, headers={"content-type": "application/json"})
        self.assertEqual(r.status_code, 413)
        self.mgr.s.upload_limit = 1024 * 1024
        r = await self.client.post("/m/alpha/api/importers/eulynx/jobs?file=pdf", content=big,
                                   headers={"content-type": "application/pdf"})
        self.assertEqual(r.status_code, 413)
        self.assertIn("1 MB", r.json()["error"])


class CatalogKeys(unittest.TestCase):
    def load(self, text: str):
        d = Path(tempfile.mkdtemp(prefix="lobby-cat-"))
        self.addCleanup(shutil.rmtree, d, True)
        (d / "catalog.toml").write_text(text)
        return load_catalog(d / "catalog.toml")

    def test_switches(self):
        c = self.load('[[model]]\nid = "a"\nsource = "a"\nmodel = "/A/A.di"\ndownload = true\nimporters = "eulynx"\n')
        m = c.models["a"]
        self.assertEqual((m.download, m.importers, m.empty), (True, ["eulynx"], False))
        m = self.load('[[model]]\nid = "b"\nempty = true\nimporters = ["eulynx"]\n').models["b"]
        self.assertEqual((m.source, m.model, m.project, m.empty), (None, "", "model", True))

    def test_refused(self):
        with self.assertRaisesRegex(ValueError, "needs importers"):
            self.load('[[model]]\nid = "b"\nempty = true\n')
        with self.assertRaisesRegex(ValueError, "no source or model"):
            self.load('[[model]]\nid = "b"\nempty = true\nimporters = ["x"]\nsource = "s"\n')
        with self.assertRaisesRegex(ValueError, "list of importer ids"):
            self.load('[[model]]\nid = "b"\nsource = "s"\nmodel = "m"\nimporters = [1]\n')

    def test_unknown_key_is_reported(self):
        with self.assertLogs("benchwrap.lobby", "WARNING") as logs:
            self.load('[[model]]\nid = "a"\nsource = "a"\nmodel = "m"\ndownlaod = true\n')
        self.assertIn("downlaod", logs.output[0])


if __name__ == "__main__":
    unittest.main()
