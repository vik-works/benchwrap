# SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
#
# SPDX-License-Identifier: Apache-2.0

"""ContainerRunner with a fake podman (a script that plays the container): the command line's isolation flags,
events streamed and malformed lines dropped, the limits mapped to reasons (memory, CPU, wall clock, output), the
container killed and removed from outside, a cancel, output checked by validate_output.

    python3 -m unittest discover -s core/jobs/tests -v
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import textwrap
import time
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import runner_standin  # noqa: E402

runner_standin.install()

from benchwrap_jobs.container import ContainerRunner  # noqa: E402
from benchwrap_jobs.runner import JobLimits, JobSpec  # noqa: E402

FAKE = r'''#!PYTHON
"""A fake podman: run plays the worker (the scenario is the spec's params["scenario"]), kill and rm are logged."""
import json, os, signal, sys, time
from pathlib import Path
here = Path(__file__).resolve().parent
log = here / "calls.log"
args = sys.argv[1:]
with log.open("a") as f:
    f.write(json.dumps(args) + "\n")
if args[0] == "kill":
    pid = here / f"{args[1]}.pid"
    if pid.exists():
        try:
            os.kill(int(pid.read_text()), signal.SIGKILL)
        except ProcessLookupError:
            pass
    sys.exit(0)
if args[0] != "run":
    sys.exit(0)
name = args[args.index("--name") + 1]
(here / f"{name}.pid").write_text(str(os.getpid()))
mounts = {}
for i, a in enumerate(args):
    if a == "--mount":
        kv = dict(x.split("=", 1) for x in args[i + 1].split(",") if "=" in x)
        mounts[kv["target"]] = kv["source"]
out = Path(mounts["/job/out"])
spec = json.loads(sys.stdin.readline())
sc = spec["params"].get("scenario")
def send(d):
    sys.stdout.write(json.dumps(d) + "\n"); sys.stdout.flush()
if sc == "nostart":
    sys.stderr.write("Error: localhost/benchwrap-intake:latest: image not known\n"); sys.exit(125)
send({"type": "event", "stage": "Read", "status": "running"})
if sc == "ok":
    sys.stdout.write("this is not json\n")
    sys.stdout.write("[1, 2]\n")
    sys.stderr.write("x" * 200000)
    inputs = sorted(os.listdir(mounts["/job/in"]))
    (out / "P").mkdir(); (out / "P" / ".project").write_text("<name>P</name>")
    send({"type": "event", "stage": "Read", "status": "done", "counts": {"rows": 3}})
    send({"type": "result", "ok": True, "reason": None, "data": {"project": "P", "inputs": inputs, "spec_inputs": spec["inputs"]}})
elif sc == "oom":
    sys.exit(137)
elif sc == "cpu":
    sys.exit(152)
elif sc == "fsize":
    sys.exit(153)
elif sc == "hang":
    time.sleep(60)
elif sc == "symlink":
    os.symlink("/etc/passwd", out / "passwd")
    send({"type": "result", "ok": True, "reason": None, "data": {"project": "P"}})
elif sc == "toomany":
    for i in range(5):
        (out / f"f{i}").write_text("x")
    send({"type": "result", "ok": True, "reason": None, "data": {}})
elif sc == "flood":
    while True:
        sys.stdout.write(json.dumps({"type": "event", "stage": "S", "status": "running", "message": "y" * 1000}) + "\n")
elif sc == "refused":
    send({"type": "result", "ok": False, "reason": "Document: the file is not a PDF", "data": {}})
elif sc == "noresult":
    sys.exit(1)
'''


class ContainerRunnerTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="container-test-"))
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.podman = self.dir / "podman"
        self.podman.write_text(FAKE.replace("PYTHON", sys.executable))
        self.podman.chmod(0o755)
        self.upload = self.dir / "upload,x.pdf"
        self.upload.write_bytes(b"%PDF-1.7 hello")

    def runner(self, **kw):
        return ContainerRunner(image="localhost/benchwrap-intake:test", podman=str(self.podman),
                               mounts=[("/srv/data", "/data")], env={"PLUGIN_DATA": "/data"}, **kw)

    def spec(self, scenario, **limits):
        lim = {"memory_mb": 512, "cpu_s": 30, "wall_s": 20, "output_mb": 5, "files": 10, **limits}
        return JobSpec("import-prepare", "fake", {"scenario": scenario}, [str(self.upload)], JobLimits(**lim))

    def calls(self):
        return [json.loads(x) for x in (self.dir / "calls.log").read_text().splitlines()]

    def run_job(self, scenario, runner=None, **limits):
        events = []
        out = self.dir / f"out-{scenario}"
        r = (runner or self.runner()).run(self.spec(scenario, **limits), out, events.append)
        return r, events, out

    def test_command_line(self):
        spec = self.spec("ok")
        cmd = self.runner().command(spec, "bwjob-x", Path("/w/in"), Path("/w/out"))
        s = " ".join(cmd)
        for flag in ("run --rm -i --name bwjob-x", "--network=none", "--read-only", "--cap-drop=ALL",
                     "--security-opt=no-new-privileges", "--userns=keep-id:uid=10001,gid=10001", "--user 10001:10001",
                     "--pids-limit 128", "--memory 512m --memory-swap 512m", "--cpus 2", "--ulimit cpu=30:35",
                     "--ulimit nofile=256:256", f"--ulimit fsize={5 * 1024 * 1024}:{5 * 1024 * 1024}",
                     "--ulimit core=0:0", "--tmpfs /tmp:rw,size=256m,mode=1777,noexec,nosuid,nodev",
                     "--mount type=bind,source=/w/in,target=/job/in,readonly=true",
                     "--mount type=bind,source=/w/out,target=/job/out --mount",
                     "--mount type=bind,source=/srv/data,target=/data,readonly=true",
                     "--env PLUGIN_DATA=/data", "--env BENCHWRAP_JOB_OUT=/job/out", "--env HOME=/tmp",
                     "--pull=never", "localhost/benchwrap-intake:test python -I -m benchwrap_jobs.worker"):
            self.assertIn(flag, s)
        self.assertNotIn("--env-host", s)
        self.assertEqual([a for a in cmd if a.startswith("--mount")].__len__(), 3)
        with self.assertRaises(ValueError):  # ',' would split the --mount option
            self.runner().command(spec, "n", Path("/w/a,b"), Path("/w/out"))

    def test_ok_events_inputs_and_output(self):
        r, events, out = self.run_job("ok")
        self.assertTrue(r.ok, r.reason)
        self.assertEqual(events, [{"stage": "Read", "status": "running"},
                                  {"stage": "Read", "status": "done", "counts": {"rows": 3}}])
        self.assertEqual(r.data["project"], "P")
        self.assertEqual(r.data["inputs"], ["0-upload,x.pdf"])  # a read-only copy, mounted as a directory
        self.assertEqual(r.data["spec_inputs"], ["/job/in/0-upload,x.pdf"])  # no host path in the container
        self.assertEqual(r.files, ["P/.project"])
        self.assertFalse(any(p.name.startswith("benchwrap-job-") for p in self.dir.iterdir()))  # job dir removed
        self.assertFalse(any(c[0] == "kill" for c in self.calls()))

    def test_memory(self):
        r, _, _ = self.run_job("oom")
        self.assertFalse(r.ok)
        self.assertEqual((r.reason, r.limit), ("limit reached: memory (512 MB)", "memory"))

    def test_cpu_and_file_size(self):
        r, _, _ = self.run_job("cpu")
        self.assertEqual((r.reason, r.limit), ("limit reached: CPU time (30 s)", "cpu"))
        r, _, _ = self.run_job("fsize")
        self.assertEqual((r.reason, r.limit), ("limit reached: output size", "output"))

    def test_wall_clock_kills_and_removes(self):
        t = time.monotonic()
        r, events, _ = self.run_job("hang", wall_s=1)
        self.assertLess(time.monotonic() - t, 10)
        self.assertEqual((r.reason, r.limit), ("limit reached: time (1 s)", "time"))
        self.assertEqual(events, [{"stage": "Read", "status": "running"}])
        names = [c[1] for c in self.calls() if c[0] == "kill"]
        self.assertEqual(len(names), 1)
        self.assertTrue(names[0].startswith("bwjob-"))
        self.assertIn(["rm", "-f", "-t", "0", names[0]], self.calls())

    def test_cancel(self):
        t0 = time.monotonic()
        r, _, _ = self.run_job("hang", runner=self.runner(cancelled=lambda: time.monotonic() - t0 > 0.5))
        self.assertTrue(r.cancelled)
        self.assertEqual(r.reason, "cancelled")

    def test_on_event_raising_stops_the_container(self):
        class Stop(Exception):
            pass

        def boom(e):
            raise Stop("a failed stage")
        with self.assertRaises(Stop):
            self.runner().run(self.spec("hang"), self.dir / "out", boom)
        self.assertTrue(any(c[0] == "kill" for c in self.calls()))

    def test_symlink_refused(self):
        r, _, _ = self.run_job("symlink")
        self.assertFalse(r.ok)
        self.assertIn("link", r.reason)

    def test_file_cap(self):
        r, _, _ = self.run_job("toomany", files=3)
        self.assertFalse(r.ok)
        self.assertIn("limit reached: files", r.reason)

    def test_stdout_cap(self):
        r, _, _ = self.run_job("flood", runner=self.runner(stdout_mb=0.5))
        self.assertFalse(r.ok)
        self.assertEqual(r.limit, "output")
        self.assertTrue(any(c[0] == "kill" for c in self.calls()))

    def test_refusal_and_no_result(self):
        r, _, _ = self.run_job("refused")
        self.assertEqual((r.ok, r.reason), (False, "Document: the file is not a PDF"))
        r, _, _ = self.run_job("noresult")
        self.assertEqual(r.reason, "the job stopped without a result (exit 1)")

    def test_image_missing(self):
        r, _, _ = self.run_job("nostart")
        self.assertEqual(r.reason, "the sandbox could not start (see the server log)")

    def test_out_dir_must_be_empty(self):
        out = self.dir / "full"
        out.mkdir()
        (out / "x").write_text("x")
        with self.assertRaises(ValueError):
            self.runner().run(self.spec("ok"), out)

    def test_settings_from_environment(self):
        env = {"BENCHWRAP_JOB_IMAGE": "img:1", "BENCHWRAP_PODMAN": "/opt/podman", "BENCHWRAP_JOB_MOUNTS": "/a:/x,/b/c:/y",
               "BENCHWRAP_JOB_ENV": "PLUGIN_DATA=/x,BAD-NAME=1", "BENCHWRAP_JOB_PREFIX": "bwt-", "BENCHWRAP_JOB_CPUS": "1.5"}
        old = {k: os.environ.get(k) for k in env}
        os.environ.update(env)
        try:
            r = ContainerRunner()
        finally:
            for k, v in old.items():
                os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)
        self.assertEqual((r.image, r.podman, r.prefix, r.cpus), ("img:1", "/opt/podman", "bwt-", 1.5))
        self.assertEqual(r.mounts, [("/a", "/x"), ("/b/c", "/y")])
        self.assertEqual(r.env, {"PLUGIN_DATA": "/x"})


if __name__ == "__main__":
    unittest.main()
