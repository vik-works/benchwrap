# SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
#
# SPDX-License-Identifier: Apache-2.0

"""The backend serving the built web UI (benchwrap/webui.py): files, the app for client routes, 404 for missing
assets and unknown API paths, nothing outside the build directory.

    cd core/app/backend && python3 -m unittest discover -s tests -v
"""

from pathlib import Path
import shutil
import sys
import tempfile
import unittest

from fastapi import FastAPI
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from benchwrap import webui  # noqa: E402


class WebUI(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="webui-test-"))
        self.addCleanup(shutil.rmtree, self.dir, True)
        (self.dir / "dist" / "assets").mkdir(parents=True)
        (self.dir / "dist" / "index.html").write_text("<html>app</html>")
        (self.dir / "dist" / "assets" / "a.js").write_text("js")
        (self.dir / "secret.txt").write_text("outside")
        app = FastAPI()

        @app.get("/api/status")
        def status():
            return {"ok": True}
        webui.mount(app, self.dir / "dist")
        self.c = TestClient(app)

    def test_files_and_app(self):
        self.assertEqual(self.c.get("/").text, "<html>app</html>")
        self.assertEqual(self.c.get("/diagram/x").text, "<html>app</html>")  # a client route gets the app
        r = self.c.get("/assets/a.js")
        self.assertEqual((r.status_code, r.text), (200, "js"))
        self.assertIn("immutable", r.headers["cache-control"])
        self.assertEqual(self.c.get("/api/status").json(), {"ok": True})  # API routes come first

    def test_not_found(self):
        self.assertEqual(self.c.get("/assets/gone.js").status_code, 404)
        self.assertEqual(self.c.get("/api/nothing").status_code, 404)
        self.assertNotEqual(self.c.get("/../secret.txt").text, "outside")
        self.assertNotEqual(self.c.get("/%2e%2e/secret.txt").text, "outside")


if __name__ == "__main__":
    unittest.main()
