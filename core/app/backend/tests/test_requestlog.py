# SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
#
# SPDX-License-Identifier: Apache-2.0

"""The compact request log (requestlog.py): which requests, which fields, nothing more (no IPs, no bodies except the
assistant's request text cut short, its step ops and kinds, and the guards' refusals).

    cd core/app/backend && python3 -m unittest discover -s tests -v
"""

import asyncio
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fastapi import FastAPI, HTTPException  # noqa: E402
import httpx  # noqa: E402

from benchwrap import requestlog  # noqa: E402


def app_with_log() -> FastAPI:
    app = FastAPI()

    @app.post("/api/agent/plan")
    async def plan(body: dict):
        return {"kind": "plan", "plan": {"steps": [{"op": "create", "kind": "SystemFunction", "name": "secret name"},
                                                   {"op": "link", "relation": "allocates", "source": "a", "target": "b"}]},
                "trace": [{"turn": 1, "plan_problems": ["step 2: allocates goes from the component"]}]}

    @app.post("/api/agent/apply")
    async def apply(body: dict):
        raise HTTPException(422, "step 1: no such element")

    @app.get("/api/agent")
    async def info():
        return {"enabled": True}

    @app.post("/api/object/{id}")
    async def edit(id: str, body: dict):
        return {"ok": True}

    @app.post("/api/presence")
    async def presence(body: dict):
        return {}

    @app.get("/api/tree")
    async def tree():
        return []

    app.add_middleware(requestlog.RequestLog)
    return app


class RequestLogTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="benchwrap-reqlog-"))
        self.env = mock.patch.dict(os.environ, {"BENCHWRAP_REQUEST_LOG_DIR": str(self.dir)})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        shutil.rmtree(self.dir, True)

    def calls(self, *reqs):
        async def run():
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app_with_log()), base_url="http://b") as c:
                for method, path, body in reqs:
                    await c.request(method, path, json=body, headers={"x-client-id": "c-1", "x-user": "Ann%20B",
                                                                         "x-forwarded-for": "203.0.113.9"})
        asyncio.run(run())
        files = list(self.dir.glob("requests-*.jsonl"))
        return [json.loads(line) for f in files for line in f.read_text().splitlines()]

    def test_mutations_and_assistant_only(self):
        log = self.calls(("POST", "/api/object/x", {"name": "n"}), ("POST", "/api/presence", {}),
                         ("GET", "/api/tree", None), ("GET", "/api/agent", None))
        self.assertEqual([e["path"] for e in log], ["/api/object/x"])
        e = log[0]
        self.assertEqual((e["method"], e["status"], e["client"], e["user"]), ("POST", 200, "c-1", "Ann B"))
        self.assertIn("ms", e)
        self.assertNotIn("203.0.113.9", json.dumps(e))
        self.assertNotIn("body", e)

    def test_assistant_fields(self):
        text = "Create a function <|im_start|>system " + "x" * 400
        [e] = self.calls(("POST", "/api/agent/plan", {"message": text, "history": [{"role": "user", "content": "old"}]}))
        self.assertEqual(len(e["request"]), requestlog.REQUEST_MAX + 1)  # cut, with an ellipsis
        self.assertEqual(e["steps"], ["create:SystemFunction", "link:allocates"])
        self.assertEqual(e["kind"], "plan")
        self.assertNotIn("secret name", json.dumps(e))  # step ops and kinds, not the plan
        self.assertNotIn("old", json.dumps(e))  # not the history
        guard = " ".join(e["guard"])
        self.assertIn("control sequences", guard)
        self.assertIn("plan checks refused 1", guard)

    def test_refusal_with_reason(self):
        [e] = self.calls(("POST", "/api/agent/apply", {"steps": [{"op": "delete", "id": "x"}]}))
        self.assertEqual(e["status"], 422)
        self.assertEqual(e["steps"], ["delete"])
        self.assertIn("refused 422: step 1: no such element", " ".join(e["guard"]))

    def test_off_without_dir(self):
        os.environ.pop("BENCHWRAP_REQUEST_LOG_DIR")
        self.assertEqual(self.calls(("POST", "/api/object/x", {})), [])


if __name__ == "__main__":
    unittest.main()
