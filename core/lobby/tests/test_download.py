# SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
#
# SPDX-License-Identifier: Apache-2.0

"""The lobby card's download packs a project exactly as the backend's "Download model" does: the two download.py
files differ in their docstring only.

    cd core/lobby && uv run python -m unittest discover -s tests -v
"""

import ast
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from benchwrap_lobby import download  # noqa: E402

CORE = Path(__file__).resolve().parents[2]


def code(p: Path) -> str:
    tree = ast.parse(p.read_text(encoding="utf-8"))
    tree.body = tree.body[1:]  # the module docstring
    return ast.dump(tree)


class SameAsTheBackend(unittest.TestCase):
    def test_same_code(self):
        backend = CORE / "app/backend/benchwrap/download.py"
        if not backend.is_file():
            self.skipTest("no backend checkout next to the lobby")
        self.assertEqual(code(Path(download.__file__)), code(backend),
                         "core/lobby/benchwrap_lobby/download.py must stay the backend's download.py")


if __name__ == "__main__":
    unittest.main()
