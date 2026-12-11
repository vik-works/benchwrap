# SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
#
# SPDX-License-Identifier: Apache-2.0

"""An importer split into prepare() and apply() (benchwrap/import_sandbox.py) with a fake job runner: the extra
first stage with its duration, the spec the runner gets, the importer's events, the project installed and opened
from out/, apply(ctx) with the plan and the puppet; refusals, limits and bad output as the job's error; without a
runner (BENCHWRAP_JOB_RUNNER=none) or without the split the in-process run().

    cd core/app/backend && python3 -m unittest tests.test_import_sandbox -v
"""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path
import sys
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from benchwrap import import_sandbox, importers  # noqa: E402  (puts core/jobs on sys.path)
from benchwrap_jobs.runner import JobResult  # noqa: E402
from test_importers import FakeImporter  # noqa: E402
import test_importers  # noqa: E402


class SplitImporter(FakeImporter):
    """run() as the FakeImporter; prepare() and apply() as a sandboxed importer has them."""

    def __init__(self):
        super().__init__()
        self.applied = None

    def prepare(self, params, inputs, out_dir, emit):  # never called here: the fake runner plays the sandbox
        raise AssertionError("prepare() must not run in the backend")

    def apply(self, ctx):
        self.applied = ctx
        r = ctx.puppet.post("/createDiagram", id="x", kind="k", name="D1")
        ctx.emit({"stage": "Diagrams", "status": "done", "counts": {"diagrams": 1}, "message": r["name"]})


class FakeRunner:
    """Plays the sandbox: events, then writes out/ as told and answers."""

    def __init__(self, project="Demo", ok=True, reason=None, link=False, events=None, data=None):
        self.project, self.ok, self.reason, self.link = project, ok, reason, link
        self.events = events if events is not None else [{"stage": "Extract", "status": "running"},
                                                         {"stage": "Extract", "status": "done", "counts": {"rows": 3}}]
        self.data = data
        self.spec = None

    def run(self, spec, out_dir, on_event=None):
        self.spec = spec
        out_dir = Path(out_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        for e in self.events:
            on_event(e)
        if not self.ok:
            return JobResult(False, self.reason, limit="memory")
        d = out_dir / "Demo"
        d.mkdir()
        (d / ".project").write_text("<projectDescription><name>Demo</name></projectDescription>")
        (d / "Demo.di").write_text("<di/>")
        (out_dir / "plan.json").write_text(json.dumps({"elements": [{"pid": "m", "type": "Model"}]}))
        if self.link:
            os.symlink("/etc/passwd", d / "passwd")
        data = self.data if self.data is not None else {"project": self.project,
                                                        "meta": {"title": "Demo", "source": "a PDF", "x": 1}}
        return JobResult(True, None, data, list(self.events))


class Sandboxed(unittest.TestCase):
    wait = test_importers.Jobs.wait

    def setUp(self):
        test_importers.Jobs.setUp(self)  # the fake puppet, the runner, the recorded switches
        self.env = mock.patch.dict(os.environ, {"BENCHWRAP_JOB_RUNNER": "container"})
        self.env.start()
        self.addCleanup(self.env.stop)

    def start(self, imp, fake, upload=None):
        with mock.patch.object(import_sandbox, "make_runner", lambda job: fake):
            job = self.runner.start(imp, {"kind": "a", "note": "n"}, "Ada", "c1", upload, "spec 2026.pdf" if upload else None)
            return self.wait(job)

    def test_prepare_in_the_sandbox_apply_here(self):
        imp, fake = SplitImporter(), FakeRunner()
        up = self.dir / "upload-123"
        up.write_bytes(b"%PDF-")
        job = self.start(imp, fake, up)
        self.assertEqual(job.state, "done", job.error)
        stages = [(e["stage"], e["status"], e["phase"]) for e in job.events]
        self.assertEqual(stages, [
            ("Sandbox: checking in an isolated container", "done", "run"),
            ("Extract", "done", "run"),
            ("Open in the modelling tool", "done", "open"),
            ("Diagrams", "done", "post")])
        self.assertIsInstance(job.events[0]["counts"]["s"], float)
        # the spec: kind, importer, parameters with the upload's name and the taken names, the upload as input
        s = fake.spec
        self.assertEqual((s.kind, s.importer, s.inputs), ("import-prepare", "fake", [str(up)]))
        self.assertEqual(s.params, {"kind": "a", "note": "n", "_upload_name": "spec 2026.pdf", "_taken": [],
                                    "_tool": "papyrus", "_user": "Ada", "_spec": "test_import_sandbox:SplitImporter"})
        self.assertEqual(s.limits.memory_mb, 4096)
        # installed from out/, opened, apply(ctx) with the plan, the puppet, the model
        self.assertTrue((self.dir / "import" / "Demo" / "Demo.di").is_file())
        self.assertEqual(self.switched[0][0], "/Demo/Demo.di")
        self.assertEqual(self.metas[0], {"title": "Demo", "source": "a PDF", "importer": "Fake source"})
        ctx = imp.applied
        self.assertEqual(ctx.plan, {"elements": [{"pid": "m", "type": "Model"}]})
        self.assertEqual((ctx.model, ctx.out_dir.name), ("/Demo/Demo.di", "out"))
        self.assertEqual(ctx.project_dir, self.dir / "import" / "Demo")
        self.assertIn("/createDiagram", [c[1] for c in self.fake.calls])
        self.assertNotIn("params", imp.seen)  # run() never ran

    def test_subprocess_names_the_stage(self):
        with mock.patch.dict(os.environ, {"BENCHWRAP_JOB_RUNNER": "subprocess"}):
            job = self.start(SplitImporter(), FakeRunner())
        self.assertEqual(job.events[0]["stage"], "Sandbox: checking in an isolated process")

    def test_limit_is_the_jobs_error(self):
        job = self.start(SplitImporter(), FakeRunner(ok=False, reason="limit reached: memory (4096 MB)"))
        self.assertEqual((job.state, job.error), ("failed", "limit reached: memory (4096 MB)"))
        self.assertEqual(job.events[0]["status"], "failed")
        self.assertEqual(job.events[0]["message"], "limit reached: memory (4096 MB)")
        self.assertEqual(self.switched, [])

    def test_failed_stage_from_the_sandbox(self):
        fake = FakeRunner(events=[{"stage": "Document", "status": "failed", "message": "the file is not a PDF"}])
        job = self.start(SplitImporter(), fake)
        self.assertEqual((job.state, job.error), ("failed", "Document: the file is not a PDF"))

    def test_link_in_the_output_refused(self):
        job = self.start(SplitImporter(), FakeRunner(link=True))
        self.assertEqual(job.state, "failed")
        self.assertIn("link", job.error)
        self.assertFalse((self.dir / "import" / "Demo").exists())

    def test_malformed_answers(self):
        for data in ({"project": "../etc"}, {"project": 3}, {}, {"project": "Missing"}):
            job = self.start(SplitImporter(), FakeRunner(data=data))
            self.assertEqual(job.state, "failed", data)
            self.assertIn("the importer", job.error)

    def test_without_split_run_in_process_with_a_warning(self):
        imp = FakeImporter()
        with self.assertLogs("benchwrap.importers", logging.WARNING) as logs:
            job = self.start(imp, FakeRunner())
        self.assertEqual(job.state, "done", job.error)
        self.assertEqual(imp.seen["params"], {"kind": "a", "note": "n"})
        self.assertIn("not in the job sandbox", logs.output[0])

    def test_without_runner_run_and_post_open(self):
        imp = SplitImporter()
        with mock.patch.dict(os.environ, {"BENCHWRAP_JOB_RUNNER": "none"}):
            job = self.start(imp, FakeRunner())
        self.assertEqual(job.state, "done", job.error)
        self.assertIn("params", imp.seen)
        self.assertIn("post", imp.seen)
        self.assertIsNone(imp.applied)
        self.assertFalse(any(e["stage"].startswith("Sandbox") for e in job.events))

if __name__ == "__main__":
    unittest.main()
