# SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
#
# SPDX-License-Identifier: Apache-2.0

"""benchwrap demo lobby: one puppet container + backend per catalog model, started on the first join, shared by
everyone who joins it, stopped (and its working copy thrown away) when nobody used it for a while."""

import sys as _sys
from pathlib import Path as _Path

# core/jobs (benchwrap_jobs: uploads, archives, the job sandbox), shared with the backend
_JOBS = str(_Path(__file__).resolve().parents[2] / "jobs")
if _JOBS not in _sys.path:
    _sys.path.insert(0, _JOBS)
