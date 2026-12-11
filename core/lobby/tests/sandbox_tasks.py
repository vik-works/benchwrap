# SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
#
# SPDX-License-Identifier: Apache-2.0

"""Importers with a prepare phase for test_archive.py's runner tests (the worker loads them by module:class)."""

import os
from pathlib import Path
import time


class Crash:
    @staticmethod
    def prepare(params, inputs, out_dir, emit):
        emit({"stage": "about to crash", "status": "running"})
        raise ValueError("an internal detail that must not reach the person")


class NoMemory:
    @staticmethod
    def prepare(params, inputs, out_dir, emit):
        raise MemoryError()


class Fill:
    @staticmethod
    def prepare(params, inputs, out_dir, emit):
        d = Path(out_dir) / "P"
        d.mkdir()
        (d / "big.bin").write_bytes(b"x" * params["bytes"])
        return {"project": "P"}


class Environment:
    @staticmethod
    def prepare(params, inputs, out_dir, emit):
        emit({"stage": "env", "status": "done", "message": " ".join(sorted(os.environ)), "counts": {"cwd": os.getcwd()}})
        (Path(out_dir) / "E").mkdir()
        return {"project": "E"}


class Sleep:
    @staticmethod
    def prepare(params, inputs, out_dir, emit):
        emit({"stage": "sleep", "status": "running"})
        while True:
            time.sleep(1)


class Hog:
    @staticmethod
    def prepare(params, inputs, out_dir, emit):
        x = bytearray(2 * 1024 ** 3)
        return {"project": str(len(x))}
