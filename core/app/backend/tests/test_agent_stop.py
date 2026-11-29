# SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
#
# SPDX-License-Identifier: Apache-2.0

"""Stop: a plan request whose client goes away ends as "cancelled" (the agent loop looks between turns and tool
calls, a call to the language model under way is left), proposes nothing and leaves the workflow as it was.

    cd core/app/backend && python3 -m unittest discover -s tests -v
"""


import asyncio
import json
from pathlib import Path
import sys
import threading
import time
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import httpx  # noqa: E402

from benchwrap import agent, workflow  # noqa: E402


def response(status: int, body) -> httpx.Response:
    return httpx.Response(status, json=body, request=httpx.Request("GET", "http://llm/x"))


class FakeAd:
    system_prompt = "You model."
    ops = ("create",)

    def tool_defs(self):
        return []


class Cancel(unittest.TestCase):
    def test_in_flight_call_is_left_at_once(self):
        cancel = threading.Event()

        def slow_post(url, **k):
            time.sleep(1.5)
            return response(200, {"choices": [{"message": {"content": "late"}}]})
        threading.Timer(0.2, cancel.set).start()
        t0 = time.monotonic()
        with mock.patch.object(agent.httpx, "post", slow_post):
            with self.assertRaises(agent.Cancelled):
                agent._llm([{"role": "user", "content": "x"}], None, "m", cancel=cancel)
        self.assertLess(time.monotonic() - t0, 1.0)

    def test_loop_stops_between_turns_and_tool_calls(self):
        cancel = threading.Event()
        ran = []

        def llm(messages, tools, model, thinking=False, max_tokens=None, cancel=None):
            cancel.set()  # the client goes away while the model answers with a look-up
            return ({"content": "", "tool_calls": [{"id": "1", "function": {"name": "find_elements",
                                                                            "arguments": json.dumps({"query": "x"})}}]},
                    {"completion_tokens": 3}, 0.1)
        with mock.patch.object(agent, "_llm", llm), mock.patch.object(agent, "_tools", lambda ad, phase, direct: []), \
                mock.patch.object(agent, "_system", lambda ad, direct: "s"), \
                mock.patch.object(agent, "_run_tool", lambda *a, **k: ran.append(a) or {}):
            r = agent.plan(None, FakeAd(), "add a function", [], None, None, cancel=cancel)
        self.assertEqual(r["kind"], "cancelled")
        self.assertNotIn("plan", r)
        self.assertEqual(ran, [])  # the look-up after the stop did not run
        self.assertEqual(len(r["trace"]), 1)


class Route(unittest.TestCase):
    """POST /api/agent/plan through the whole app (middlewares included): a client that disconnects stops the loop."""

    def setUp(self):
        from benchwrap import main
        self.main = main
        workflow._flows.clear()
        self.saved = (agent.plan, main.agent.available, main.puppet, main.tool)
        main.agent.available = lambda: True
        main.puppet = lambda *a, **k: {}
        main.tool = lambda: FakeAd()
        self.stopped = threading.Event()

        def endless(puppet, ad, request, history, *a, cancel=None, **k):
            while not cancel.wait(0.05):
                pass
            self.stopped.set()
            return {"kind": "cancelled", "trace": [], "usage": {}}
        agent.plan = endless

    def tearDown(self):
        agent.plan, self.main.agent.available, self.main.puppet, self.main.tool = self.saved

    def test_disconnect_cancels(self):
        body = json.dumps({"message": "add a function"}).encode()
        gone = asyncio.Event()
        sent = []

        async def run():
            first = [{"type": "http.request", "body": body, "more_body": False}]

            async def receive():
                if first:
                    return first.pop()
                await gone.wait()
                return {"type": "http.disconnect"}

            async def send(m):
                sent.append(m)
            scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "POST",
                     "scheme": "http", "path": "/api/agent/plan", "raw_path": b"/api/agent/plan", "query_string": b"",
                     "root_path": "", "client": ("127.0.0.1", 1), "server": ("t", 80),
                     "headers": [(b"host", b"t"), (b"content-type", b"application/json"),
                                 (b"content-length", str(len(body)).encode()), (b"x-user", b"ann")]}
            task = asyncio.create_task(self.main.app(scope, receive, send))
            await asyncio.sleep(0.4)
            self.assertFalse(self.stopped.is_set())  # still working while the client waits
            gone.set()
            await asyncio.wait_for(task, 3)

        asyncio.run(run())
        self.assertTrue(self.stopped.is_set())
        out = json.loads(b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body"))
        self.assertEqual(out["kind"], "cancelled")

    def test_cancelled_revision_leaves_the_stage_applied(self):
        wf = workflow.start("ann", "stream-cloud-video")
        wf["status"] = "applied"
        cancel = threading.Event()
        cancel.set()
        with mock.patch.object(workflow, "refresh", lambda *a: None), \
                mock.patch.object(workflow, "adopt_preset", lambda *a: False):
            r = self.main.agent_plan({"message": "rename it", "workflow": wf["id"]}, "ann", cancel)
        self.assertEqual(r["kind"], "cancelled")
        self.assertNotIn("workflow", r)
        self.assertEqual(wf["status"], "applied")


if __name__ == "__main__":
    unittest.main()
