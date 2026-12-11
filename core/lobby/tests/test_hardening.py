# SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
#
# SPDX-License-Identifier: Apache-2.0

"""The puppet container's podman arguments: the hardening (core/docs/lobby.md, "Container hardening") is there by
default, the instance gets a network of its own that goes again at the stop, the catalog's podman_args come after it,
and BENCHWRAP_PODMAN_HARDEN=0 leaves all of it out. Podman and the puppet are fakes; the backend is fake_backend.py.

    cd core/lobby && .venv/bin/python -m unittest discover -s tests -v
"""

import asyncio
import os
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest import mock

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from benchwrap_lobby.config import load_settings  # noqa: E402
from benchwrap_lobby.instances import RUNNING, Manager, hardening_args  # noqa: E402
from benchwrap_lobby.main import create_app  # noqa: E402

HERE = Path(__file__).resolve().parent

#: what the hardened run must have (tested on the puppet images; the doc says why each one is there)
EXPECTED = ["--cap-drop=ALL", "--security-opt=no-new-privileges", "--read-only", "--userns=keep-id",
            "--pids-limit=512", "--ulimit=nofile=4096:4096"]
TMPFS = ("/tmp", "/workspace", "/root", "/var/lib/xkb")


class PodmanArgs(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="lobby-test-"))
        src = self.tmp / "pristine" / "alpha"
        src.mkdir(parents=True)
        (src / "m.aird").write_text("<model/>\n")
        catalog = self.tmp / "catalog.toml"
        catalog.write_text(f'[[model]]\nid = "alpha"\nsource = "{src}"\nmodel = "alpha/m.aird"\nmemory = "3g"\n'
                           'podman_args = ["--pids-limit=1024"]\n')
        (self.tmp / "state").mkdir()
        (self.tmp / "state" / "enabled").touch()
        self.env = {"BENCHWRAP_CATALOG": str(catalog), "BENCHWRAP_STATE": str(self.tmp / "state"),
                    "BENCHWRAP_DIST": str(self.tmp / "dist"), "BENCHWRAP_PUPPET_PORTS": "8971-8972",
                    "BENCHWRAP_BACKEND_PORTS": "8973-8974",
                    "BENCHWRAP_BACKEND_CMD": f"{sys.executable} {HERE / 'fake_backend.py'} {{port}}",
                    "BENCHWRAP_BACKEND_CWD": str(HERE)}
        self.calls: list[tuple[str, ...]] = []

        async def fake_podman(_mgr, *args):
            self.calls.append(args)
            if args and args[0] == "inspect":
                return 0, "running\n", ""
            return 0, "", ""

        self.podman = mock.patch.object(Manager, "_podman", fake_podman)
        self.podman.start()

    async def asyncTearDown(self):
        self.podman.stop()
        shutil.rmtree(self.tmp, True)

    async def run_once(self, **env) -> tuple[str, ...]:
        """Start alpha and stop it again; the `podman run` arguments."""
        with mock.patch.dict(os.environ, {**self.env, **env}):
            app = create_app(load_settings())
        mgr: Manager = app.state.manager
        await mgr.http.aclose()
        mgr.http = httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(200, json={"ok": True})))
        await mgr.startup()
        mgr._reaper.cancel()
        try:
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://lobby") as client:
                r = await client.post("/lobby/api/models/alpha/join", headers={"x-client-id": "c1"})
                self.assertIn(r.status_code, (200, 202), r.text)
                inst = mgr.instances["alpha"]
                for _ in range(200):
                    if inst.state == RUNNING:
                        break
                    await asyncio.sleep(0.05)
                self.assertEqual(inst.state, RUNNING, inst.error)
                await mgr.stop(inst, "test")
        finally:
            await mgr.shutdown()
        runs = [c for c in self.calls if c[0] == "run"]
        self.assertEqual(len(runs), 1)
        return runs[0]

    async def test_hardened_by_default(self):
        run = await self.run_once()
        name = run[run.index("--name") + 1]
        for a in EXPECTED:
            self.assertIn(a, run)
        for path in TMPFS:
            self.assertTrue(any(a.startswith(f"--tmpfs={path}:") and "size=" in a for a in run), path)
        self.assertTrue(any(a.startswith("--passwd-entry=") and ":/root:" in a for a in run))
        self.assertEqual(run[run.index("--memory-swap") + 1], "3g")  # = --memory: no swap
        self.assertEqual(run[run.index("--memory") + 1], "3g")
        self.assertEqual(run[run.index("--network") + 1], name)
        self.assertTrue(run[run.index("-v") + 1].endswith(":/models:rw,noexec,nosuid,nodev"))
        self.assertFalse(any("unconfined" in a or a.startswith("--privileged") or a.startswith("--cap-add")
                             for a in run))  # podman's default seccomp profile stays on
        # the instance's own network: internal, without DNS, made before the run and removed at the stop
        create = next(c for c in self.calls if c[:2] == ("network", "create"))
        self.assertIn("--internal", create)
        self.assertIn("--disable-dns", create)
        self.assertEqual(create[-1], name)
        self.assertLess(self.calls.index(create), self.calls.index(run))
        self.assertIn(("network", "rm", name), self.calls[self.calls.index(run):])
        # the catalog's podman_args come last (podman takes the last value: the entry overrides the default)
        self.assertEqual(run[-2:], ("--pids-limit=1024", run[-1]))
        self.assertGreater(run.index("--pids-limit=1024"), run.index("--pids-limit=512"))

    async def test_off_for_debugging(self):
        run = await self.run_once(BENCHWRAP_PODMAN_HARDEN="0")
        for a in hardening_args("x", "3g"):
            if a.startswith("--"):
                self.assertNotIn(a, run)
        self.assertFalse(any(c[:2] == ("network", "create") for c in self.calls))
        self.assertTrue(run[run.index("-v") + 1].endswith(":/models"))


if __name__ == "__main__":
    unittest.main()
