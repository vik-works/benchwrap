# SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
#
# SPDX-License-Identifier: Apache-2.0

"""Tests only: a stand-in for benchwrap_jobs.runner (the contract's types and validate_output) while that module is
not on this branch. install() puts it in place only when the real module cannot be imported, so with the real one
the tests run against it."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import os
from pathlib import Path
import stat
import sys
import types

JOBS = Path(__file__).resolve().parents[1]


def install() -> None:
    if str(JOBS) not in sys.path:
        sys.path.insert(0, str(JOBS))
    try:
        import benchwrap_jobs.runner  # noqa: F401
        return
    except ImportError:
        pass
    m = types.ModuleType("benchwrap_jobs.runner")
    m.__dict__.update(KINDS=KINDS, JobLimits=JobLimits, JobSpec=JobSpec, JobResult=JobResult,
                      OutputRejected=OutputRejected, validate_output=validate_output, get_runner=get_runner,
                      STANDIN=True)
    sys.modules["benchwrap_jobs.runner"] = m


KINDS = ("inspect-archive", "extract-archive", "import-prepare")


@dataclass
class JobLimits:
    memory_mb: int = 1024
    cpu_s: int = 60
    wall_s: float = 90.0
    output_mb: int = 0
    files: int = 0

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class JobSpec:
    kind: str
    importer: str | None
    params: dict
    inputs: list
    limits: JobLimits = field(default_factory=JobLimits)

    def to_dict(self) -> dict:
        return {"kind": self.kind, "importer": self.importer, "params": self.params,
                "inputs": [str(p) for p in self.inputs], "limits": self.limits.to_dict()}


@dataclass
class JobResult:
    ok: bool
    reason: str | None = None
    data: dict = field(default_factory=dict)
    events: list = field(default_factory=list)
    files: list = field(default_factory=list)
    limit: str | None = None
    cancelled: bool = False


class OutputRejected(Exception):
    pass


def validate_output(out_dir, limits) -> list[str]:
    root = Path(out_dir).resolve()
    files, total = [], 0
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        for name in dirnames + filenames:
            p = Path(dirpath) / name
            st = os.lstat(p)
            if stat.S_ISLNK(st.st_mode):
                raise OutputRejected(f"the job's output has a link ({p.relative_to(root)})")
            if not (stat.S_ISREG(st.st_mode) or stat.S_ISDIR(st.st_mode)):
                raise OutputRejected(f"the job's output has a special file ({p.relative_to(root)})")
            if stat.S_ISREG(st.st_mode):
                files.append(p.relative_to(root).as_posix())
                total += st.st_size
    if len(files) > limits.files:
        raise OutputRejected(f"limit reached: files ({len(files)} written, at most {limits.files})")
    if total > limits.output_mb * 1024 * 1024:
        raise OutputRejected(f"limit reached: output size ({limits.output_mb} MB)")
    return sorted(files)


def get_runner(sys_path=None, cancelled=None):
    from benchwrap_jobs.container import ContainerRunner

    return ContainerRunner(cancelled=cancelled)
