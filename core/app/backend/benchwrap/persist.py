# SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
#
# SPDX-License-Identifier: Apache-2.0

"""The backend's small state that must outlive a restart (the staged workflows with their dossiers, the scenario undo
groups), as one JSON file written atomically (a temporary file in the same directory, then rename).

Where: $BENCHWRAP_STATE_DIR, else ".benchwrap-state" next to the model's directory (PUPPET_MODEL_DIR's parent: the
scratch copy's own directory, which a fresh copy wipes together with the model, so state never outlives its model).
The lobby gives each instance's backend a directory in that instance's own work directory.
"""

from __future__ import annotations

import json
import os
import tempfile
import threading
from pathlib import Path
from typing import Any

FILE = "backend-state.json"
#: the session's record: the models importers made ({"imported": {handle: {dir, container}}, "current"}) so that a
#: resumed empty session opens its model again, and "Share in the lobby" ({"share": {shared, title, source, importer,
#: model, at}}), which the lobby reads for the model's card (its Manager.shared)
SESSION = "session.json"
_lock = threading.Lock()


def state_dir(model_dir: str | None = None) -> Path:
    d = os.environ.get("BENCHWRAP_STATE_DIR")
    if d:
        return Path(d)
    md = model_dir or os.environ.get("PUPPET_MODEL_DIR") or "/tmp/claude-1000/pm-app/IFE"
    return Path(md).parent / ".benchwrap-state"


def load(model_dir: str | None = None, name: str = FILE) -> dict[str, Any]:
    """The saved state, or {} (none yet, unreadable: a restart then starts empty, as before)."""
    p = state_dir(model_dir) / name
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as e:
        print(f"state: {p} not read ({e}); starting empty")
        return {}


def save(data: dict[str, Any], model_dir: str | None = None, name: str = FILE) -> bool:
    """Write the state atomically; False (and a line in the log) when the directory is not writable. name: another
    file of the state directory (SESSION)."""
    d = state_dir(model_dir)
    with _lock:
        try:
            d.mkdir(parents=True, exist_ok=True)
            fd, tmp = tempfile.mkstemp(prefix=".state-", suffix=".tmp", dir=d)
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    json.dump(data, f, ensure_ascii=False, separators=(",", ":"))
                    f.flush()
                    os.fsync(f.fileno())
                os.replace(tmp, d / name)
            except BaseException:
                Path(tmp).unlink(missing_ok=True)
                raise
            return True
        except OSError as e:
            print(f"state: not saved to {d} ({e})")
            return False
