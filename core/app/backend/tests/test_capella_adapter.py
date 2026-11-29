# SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
#
# SPDX-License-Identifier: Apache-2.0

"""The Capella adapter's create: the element meant, whatever order Capella reports what a menu item created.

Regression: "Add Capella Element ▸ System Actor" creates a SystemComponent and its Part, in no fixed order; the
assistant took created[0] and sometimes treated the Part as the actor (involving or allocating it then failed).

    cd core/app/backend && python3 -m unittest discover -s tests -v
"""

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from benchwrap import adapters  # noqa: E402

OBJS = {
    "pkg": {"id": "pkg", "type": "SystemComponentPkg", "path": [{"id": "pkg"}]},
    "actor": {"id": "actor", "type": "SystemComponent", "path": [{"id": "pkg"}, {"id": "actor"}]},
    "part": {"id": "part", "type": "Part", "path": [{"id": "pkg"}, {"id": "part"}]},
    "sys": {"id": "sys", "type": "SystemComponent", "path": [{"id": "pkg"}, {"id": "sys"}]},
    "sm": {"id": "sm", "type": "StateMachine", "path": [{"id": "sys"}, {"id": "sm"}]},
    "region": {"id": "region", "type": "Region", "path": [{"id": "sys"}, {"id": "sm"}, {"id": "region"}]},
    "cap": {"id": "cap", "type": "Capability", "path": [{"id": "pkg"}, {"id": "cap"}]},
}


def fake(created: list[str]):
    calls = []

    def puppet(method, route, content=None, **params):
        calls.append((method, route, params, json.loads(content) if content else None))
        if route == "/menuRun":
            return {"changed": True, "created": list(created)}
        if route == "/object":
            return OBJS[params["id"]]
        raise AssertionError(route)

    return puppet, calls


class CreateMeant(unittest.TestCase):
    def setUp(self):
        cls = adapters.adapters()["capella"]
        self.ad = cls({"tool": "capella"})

    def create(self, label: str, created: list[str]) -> str:
        puppet, _ = fake(created)
        new, named = self.ad.create(puppet, "pkg", label, "X", None, None)
        self.assertFalse(named)
        return new

    def test_actor_not_part_either_order(self):
        self.assertEqual(self.create("System Actor", ["part", "actor"]), "actor")
        self.assertEqual(self.create("System Actor", ["actor", "part"]), "actor")
        self.assertEqual(self.create("System Component", ["part", "actor"]), "actor")

    def test_machine_not_region(self):
        self.assertEqual(self.create("State Machine", ["region", "sm"]), "sm")
        self.assertEqual(self.create("State Machine", ["sm", "region"]), "sm")

    def test_single(self):
        self.assertEqual(self.create("Capability", ["cap"]), "cap")


if __name__ == "__main__":
    unittest.main()
