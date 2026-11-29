# SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
#
# SPDX-License-Identifier: Apache-2.0

"""Whether the assistant's language model is warm (giq's GET /instances) and the pre-warm (once per interval, shared
through a stamp file, not when warm or unreachable), with the endpoint faked.

    cd core/app/backend && python3 -m unittest discover -s tests -v
"""


from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import httpx  # noqa: E402

from benchwrap import agent  # noqa: E402


def response(status: int, body) -> httpx.Response:
    return httpx.Response(status, json=body, request=httpx.Request("GET", "http://llm/x"))


class Warm(unittest.TestCase):
    def setUp(self):
        agent._warm.update(v=None, at=-1e9)

    def warm_with(self, get) -> bool | None:
        agent._warm.update(v=None, at=-1e9)
        with mock.patch.object(agent.httpx, "get", get), mock.patch.object(agent, "MODEL", "m-1"):
            return agent.warm()

    def test_ready_instance_of_the_model(self):
        listed = {"instances": [{"id": "m-1@GPU-0", "recipe": "m-1", "state": "ready"}]}
        self.assertIs(self.warm_with(lambda url, **k: response(200, listed)), True)

    def test_loading_or_other_model_is_cold(self):
        starting = {"instances": [{"id": "m-1@GPU-0", "recipe": "m-1", "state": "starting"},
                                  {"id": "other@GPU-0", "recipe": "other", "state": "ready"}]}
        self.assertIs(self.warm_with(lambda url, **k: response(200, starting)), False)
        self.assertIs(self.warm_with(lambda url, **k: response(200, {"instances": []})), False)

    def test_unknown_when_the_endpoint_does_not_say(self):
        self.assertIsNone(self.warm_with(lambda url, **k: response(404, {"detail": "Not Found"})))
        self.assertIsNone(self.warm_with(lambda url, **k: response(403, "not on this gateway")))

        def down(url, **k):
            raise httpx.ConnectError("refused")
        self.assertIsNone(self.warm_with(down))

    def test_asks_next_to_v1_and_caches(self):
        urls = []

        def get(url, **k):
            urls.append(url)
            return response(200, {"instances": []})
        with mock.patch.object(agent.httpx, "get", get), mock.patch.object(agent, "BASE_URL", "http://gw:8085/v1"):
            agent.warm()
            agent.warm()
        self.assertEqual(urls, ["http://gw:8085/instances"])


class Prewarm(unittest.TestCase):
    def setUp(self):
        agent._warm.update(v=None, at=-1e9)
        agent._prewarmed["at"] = -1e9
        self.sent = []
        self.patches = [mock.patch.object(agent, "available", lambda: True),
                        mock.patch.object(agent, "warm", lambda: False),
                        mock.patch.object(agent, "_llm", lambda *a, **k: self.sent.append((a, k)) or ({}, {}, 0.1))]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()

    def test_once_per_interval_across_processes(self):
        with tempfile.TemporaryDirectory() as d:
            stamp = str(Path(d) / "llm-prewarm")
            self.assertEqual(agent.prewarm(stamp), "sent")
            self.assertEqual(agent.prewarm(stamp), "pre-warmed recently")  # another instance's backend, same stamp
            self.assertEqual(len(self.sent), 1)
            self.assertEqual(self.sent[0][1].get("max_tokens"), 1)
            Path(stamp).write_text(str(time.time() - agent.PREWARM_EVERY_S - 1))  # 10 min later
            self.assertEqual(agent.prewarm(stamp), "sent")

    def test_not_when_warm_or_unavailable_or_off(self):
        with mock.patch.object(agent, "warm", lambda: True):
            self.assertEqual(agent.prewarm(), "warm already")
        with mock.patch.object(agent, "available", lambda: False):
            self.assertEqual(agent.prewarm(), "unavailable")
        with mock.patch.object(agent, "PREWARM_EVERY_S", 0):
            self.assertEqual(agent.prewarm(), "off")
        self.assertEqual(self.sent, [])
        self.assertEqual(agent.prewarm(), "sent")  # no stamp: per process
        self.assertEqual(agent.prewarm(), "pre-warmed recently")


if __name__ == "__main__":
    unittest.main()
