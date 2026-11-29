# SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
#
# SPDX-License-Identifier: Apache-2.0

"""An empty answer of the language model (no text, no tool call; typically the thinking used up the turn's tokens) is
asked once more without thinking; a second one is an error the user can act on, never an empty reply.

    cd core/app/backend && python3 -m unittest discover -s tests -v
"""

from pathlib import Path
import sys
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_workflow_offer import FakeAd  # noqa: E402  (sets the tests' own state directory first)

from benchwrap import agent  # noqa: E402


class Blank(unittest.TestCase):
    def run_plan(self, answers, **k):
        sent = []

        def llm(messages, tools, model, thinking=False, max_tokens=None, cancel=None):
            sent.append({"thinking": thinking, "user": messages[-1]["content"]})
            return answers.pop(0), {"completion_tokens": 3}, 0.1
        with mock.patch.object(agent, "_llm", llm), mock.patch.object(agent, "_system", lambda ad, direct: "s"), \
                mock.patch.object(agent, "_check_plan", lambda *a: []), mock.patch.object(agent, "_label", lambda *a: None), \
                mock.patch.object(agent, "THINKING", agent._phases(k.pop("thinking", "off"))):
            return agent.plan(None, FakeAd(), "How many actors are there?", [], None, None, **k), sent

    def test_asked_again_without_thinking(self):
        r, sent = self.run_plan([{"content": ""}, {"content": "Seven."}], thinking="on")
        self.assertEqual((r["kind"], r["text"]), ("answer", "Seven."))
        self.assertEqual([s["thinking"] for s in sent], [True, False])
        self.assertIn("empty", sent[1]["user"])
        self.assertTrue(r["trace"][0]["blank"])

    def test_twice_empty_is_an_error(self):
        r, sent = self.run_plan([{"content": "  "}, {"content": None}])
        self.assertEqual(r["kind"], "error")
        self.assertIn("no answer", r["error"])
        self.assertEqual(len(sent), 2)


if __name__ == "__main__":
    unittest.main()
