# SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
#
# SPDX-License-Identifier: Apache-2.0

"""The built-in project-archive importer (importers.ProjectArchive) and the sandbox split (prepare in a job of
benchwrap_jobs' SubprocessRunner, apply in the backend): a Papyrus or Capella project zip checked, unpacked and opened;
the wrong tool and a malicious archive refused; no secrets in the job's environment, the plugin's prints kept out of
the protocol, plan.json for apply(), a cancel that kills it, the memory, time and output limits, a project outside the
output directory or with a link refused, a crash without its trace; a run()-only importer runs unsandboxed with a
warning.

    cd core/app/backend && uv run python -m unittest discover -s tests -v
"""

import os
from pathlib import Path
import shutil
import sys
import tempfile
import time
import unittest
from unittest import mock
import zipfile

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from benchwrap import importers  # noqa: E402
from benchwrap_jobs.runner import JobLimits, SubprocessRunner  # noqa: E402
import isolated_importers  # noqa: E402

PROJECT = "<projectDescription><name>{}</name></projectDescription>"
UML = ('<?xml version="1.0"?><xmi:XMI xmlns:xmi="http://www.omg.org/spec/XMI/20131001" '
       'xmlns:uml="http://www.eclipse.org/uml2/5.0.0/UML" '
       'xmlns:Blocks="http://www.eclipse.org/papyrus/sysml/1.6/SysML/Blocks"><uml:Model name="M"/></xmi:XMI>')
CAPELLA = ('<?xml version="1.0"?><org.polarsys.capella.core.data.capellamodeller:Project xmlns:org.polarsys.capella.core.'
           'data.capellamodeller="http://www.polarsys.org/capella/core/modeller/7.0.0" name="S"/>')


def zip_of(path: Path, files: dict) -> Path:
    with zipfile.ZipFile(path, "w") as z:
        for n, v in files.items():
            z.writestr(n, v)
    return path


def papyrus_zip(path: Path, name="Fleet Demo") -> Path:
    return zip_of(path, {f"{name}/.project": PROJECT.format(name), f"{name}/{name}.di": "<di/>",
                         f"{name}/{name}.uml": UML, f"{name}/{name}.notation": "<n/>",
                         f"{name}/.git/hooks/post-commit": "#!/bin/sh\ntouch /tmp/pwned\n"})


class Puppet:
    def __init__(self):
        self.projects: list[str] = []
        self.calls: list[str] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(request.url.path)
        q = dict(request.url.params)
        if request.url.path == "/import":
            name = q["path"].rsplit("/", 1)[-1]
            self.projects.append(name)
            return httpx.Response(200, json={"project": name, "models": [f"/{name}/{name}.di"]})
        if request.url.path == "/diagrams":
            return httpx.Response(200, json=[{"uid": "a", "diagram": True}, {"uid": "b", "diagram": True},
                                             {"uid": "t", "diagram": False}])
        return httpx.Response(200, json={})


class Tool:
    def __init__(self, puppet, tool="papyrus"):
        self.puppet, self.tool = puppet, tool

    def handle_params(self, model):
        return {"model": model}

    def root_models(self, http):
        return [{"model": f"/{p}/{p}.di", "project": p} for p in self.puppet.projects]


class Base(unittest.TestCase):
    tool = "papyrus"
    limits = JobLimits(memory_mb=1024, cpu_s=60, wall_s=60, output_mb=64, files=1000)

    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="project-archive-test-"))
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.puppet = Puppet()
        http = httpx.Client(base_url="http://puppet", transport=httpx.MockTransport(self.puppet))
        ad = Tool(self.puppet, self.tool)
        self.switched = []
        self.runner = importers.Runner(importers.Host(
            http=http, tool=lambda: ad, broadcast=lambda e: None,
            switch_to=lambda m, d, c, meta=None: self.switched.append((m, d, meta)) or {}, save=lambda: None,
            import_host=self.dir / "import", import_container="/models/import", limits=self.limits,
            runner=SubprocessRunner(sys_path=[p for p in sys.path if p])))

    def run_job(self, imp, upload: Path | None = None, name="upload.zip", timeout=30.0):
        if upload is not None:  # the runner deletes the upload afterwards, like the route's temporary file
            copy = self.dir / f"up-{time.monotonic_ns()}{upload.suffix}"
            shutil.copy(upload, copy)
            upload = copy
        job = self.runner.start(imp, {}, "Ann", "c1", upload, name if upload else None)
        t0 = time.monotonic()
        while job.finished is None:
            if time.monotonic() - t0 > timeout:
                self.fail(f"job still {job.state}")
            time.sleep(0.05)
        return job

    def archive(self):
        return next(x for k, x in importers.discover().items() if k == "project-archive")


class ProjectArchive(Base):
    def test_offered_only_when_named(self):
        with mock.patch.dict(os.environ, {"BENCHWRAP_IMPORTERS": "on"}):
            self.assertNotIn("project-archive", importers.available("papyrus"))
        with mock.patch.dict(os.environ, {"BENCHWRAP_IMPORTERS": "project-archive"}):
            self.assertIn("project-archive", importers.available("papyrus"))
            self.assertIn("project-archive", importers.available("capella"))  # tool "*": any puppet
        d = importers.describe(self.archive())
        self.assertEqual((d["tool"], d["params"][0]["type"], d["postOpen"], d["sandboxed"]), ("*", "file", True, True))

    def test_papyrus_project(self):
        job = self.run_job(self.archive(), papyrus_zip(self.dir / "fleet.zip"), "fleet.zip")
        self.assertEqual(job.state, "done", job.error)
        dest = self.dir / "import" / "Fleet Demo"
        self.assertEqual(job.model, "/Fleet Demo/Fleet Demo.di")
        self.assertTrue((dest / "Fleet Demo.uml").is_file())
        self.assertFalse((dest / ".git" / "hooks" / "post-commit").exists())  # the upload's own .git never lands
        stages = [(e["phase"], e["stage"], e["status"]) for e in job.events]
        self.assertEqual(stages, [("run", "Sandbox: checking in an isolated process", "done"),
                                  ("run", "Check the archive", "done"), ("run", "Tool and version", "done"),
                                  ("run", "Unpack", "done"), ("open", "Open in the modelling tool", "done"),
                                  ("post", "Diagrams", "done")])
        self.assertEqual(job.events[-1]["counts"], {"diagrams": 2, "tables": 1})
        self.assertIn("SysML 1.6", job.events[2]["message"])
        self.assertEqual(self.switched[0][2]["title"], "Fleet Demo")

    def test_wrong_tool_and_bad_archives(self):
        cap = zip_of(self.dir / "c.zip", {"S/.project": PROJECT.format("S"), "S/S.aird": "<a/>", "S/S.capella": CAPELLA})
        job = self.run_job(self.archive(), cap)
        self.assertEqual(job.state, "failed")
        self.assertIn("Capella 7.0.0 project; this session runs papyrus", job.error)
        evil = zip_of(self.dir / "e.zip", {"P/.project": PROJECT.format("P"), "P/P.di": "x", "P/P.uml": UML,
                                            "P/P.notation": "n", "P/../../escape.txt": "x"})
        job = self.run_job(self.archive(), evil)
        self.assertEqual(job.state, "failed")
        self.assertIn("leads out of its folder", job.error)
        notzip = self.dir / "n.zip"
        notzip.write_bytes(b"%PDF-1.4 this is not a zip")
        job = self.run_job(self.archive(), notzip)
        self.assertIn("not a zip", job.error)
        self.assertFalse((self.dir / "import").exists() and any((self.dir / "import").iterdir()))

    def test_name_taken(self):
        self.puppet.projects.append("Fleet Demo")
        job = self.run_job(self.archive(), papyrus_zip(self.dir / "fleet.zip"))
        self.assertEqual((job.state, job.project), ("done", "Fleet Demo-2"))
        self.assertIn("<name>Fleet Demo-2</name>", (self.dir / "import" / "Fleet Demo-2" / ".project").read_text())


class CapellaPuppet(Base):
    tool = "capella"

    def test_capella_project(self):
        cap = zip_of(self.dir / "c.zip", {"IFE/.project": PROJECT.format("IFE"), "IFE/IFE.aird": "<a/>",
                                          "IFE/IFE.capella": CAPELLA})
        job = self.run_job(self.archive(), cap)
        self.assertEqual(job.state, "done", job.error)
        self.assertTrue((self.dir / "import" / "IFE" / "IFE.capella").is_file())


class Sandbox(Base):
    def test_no_secrets_plan_and_prints(self):
        up = self.dir / "doc.pdf"
        up.write_bytes(b"%PDF-1.4")
        with mock.patch.dict(os.environ, {"AGENT_API_KEY": "sk-x", "MY_SECRET": "s", "GH_TOKEN": "t"}):
            job = self.run_job(isolated_importers.EnvSpy(), up, "doc.pdf")
        self.assertEqual(job.state, "done", job.error)
        look = next(e for e in job.events if e["stage"] == "Look")
        self.assertEqual(look["counts"]["secrets"], 0)
        self.assertNotEqual(look["counts"]["pid"], os.getpid())  # it ran in another process
        self.assertRegex(look["message"], r"^0-up-\d+\.pdf$")  # a read-only copy, /job/in/<n>-<basename>
        plan = next(e for e in job.events if e["stage"] == "Plan")
        self.assertEqual(plan["counts"], {"diagrams": 2})  # plan.json came to apply(), in the backend
        self.assertEqual(self.switched[0][2]["title"], "Spy model")

    def test_cancel_kills_the_job(self):
        job = self.runner.start(isolated_importers.Sleeper(), {}, None, None)
        time.sleep(1.0)
        job.cancel.set()
        t0 = time.monotonic()
        while job.finished is None and time.monotonic() - t0 < 10:
            time.sleep(0.05)
        self.assertEqual(job.state, "cancelled")

    def test_bad_output_refused(self):
        job = self.run_job(isolated_importers.Escaper())
        self.assertEqual(job.state, "failed")
        self.assertIn("answered something malformed", job.error)
        job = self.run_job(isolated_importers.Linker())
        self.assertEqual(job.state, "failed")
        self.assertIn("has a link", job.error)
        self.runner.host.limits = JobLimits(memory_mb=1024, cpu_s=60, wall_s=60, output_mb=1, files=100)
        job = self.run_job(isolated_importers.Filler())
        self.assertEqual(job.state, "failed")
        self.assertIn("limit reached: output size", job.error)

    def test_crash_without_trace(self):
        job = self.run_job(isolated_importers.Crasher())
        self.assertEqual(job.state, "failed")
        self.assertNotIn("internal detail", job.error)
        self.assertIn("internal error", job.error)

    @unittest.skipUnless(sys.platform.startswith("linux"), "RLIMIT_AS is enforced on Linux")
    def test_memory_limit(self):
        job = self.run_job(isolated_importers.Hog())
        self.assertEqual(job.state, "failed")
        self.assertIn("limit reached: memory", job.error)

    def test_wall_clock(self):
        self.runner.host.limits = JobLimits(memory_mb=1024, cpu_s=60, wall_s=1.5, output_mb=1, files=10)
        job = self.run_job(isolated_importers.Sleeper())
        self.assertEqual(job.state, "failed")
        self.assertIn("limit reached: time", job.error)

    def test_run_only_importer_is_not_sandboxed(self):
        class Plain:
            id, label, tool, params = "plain", "Plain", "papyrus", []

            def run(self, params, ctx):
                yield {"stage": "Here", "status": "done", "counts": {"pid": os.getpid()}}
                return isolated_importers.project(ctx.work_dir, "Plain")
        with self.assertLogs("benchwrap.importers", "WARNING") as logs:
            job = self.run_job(Plain())
        self.assertEqual(job.state, "done", job.error)
        self.assertEqual(job.events[0]["counts"]["pid"], os.getpid())
        self.assertIn("not sandboxed", logs.output[0])


if __name__ == "__main__":
    unittest.main()
