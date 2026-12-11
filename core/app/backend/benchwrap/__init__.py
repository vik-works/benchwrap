# SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
#
# SPDX-License-Identifier: Apache-2.0

import sys as _sys
from pathlib import Path as _Path

# core/jobs (benchwrap_jobs: uploads, archives, the job sandbox), shared with the lobby
_JOBS = str(_Path(__file__).resolve().parents[3] / "jobs")
if _JOBS not in _sys.path:
    _sys.path.insert(0, _JOBS)
