# SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
#
# SPDX-License-Identifier: Apache-2.0

"""Importers with the sandbox split (prepare in the sandbox, apply in the backend) for test_project_archive.py: the
worker loads them again by module:class (the backend's record of where they live), so they live in a module of their
own (no constructor arguments)."""

import json
import os
from pathlib import Path
import time


class Applies:
    """apply(): nothing to build (the split needs both halves)."""

    def apply(self, ctx):
        return iter(())


def project(out_dir, name):
    d = Path(out_dir) / name
    d.mkdir()
    (d / ".project").write_text(f"<projectDescription><name>{name}</name></projectDescription>")
    (d / f"{name}.di").write_text("<di/>")
    return d


class EnvSpy:
    id, label, tool = "env-spy", "Environment spy", "papyrus"
    params = []

    @staticmethod
    def prepare(params, inputs, out_dir, emit):
        print("a plugin's own print goes to stderr, not into the protocol")
        secrets = sorted(k for k in os.environ if "SECRET" in k or "TOKEN" in k or "KEY" in k)
        emit({"stage": "Look", "status": "done", "counts": {"secrets": len(secrets), "pid": os.getpid()},
              "message": ",".join(Path(p).name for p in inputs)})
        project(out_dir, "Spy")
        (Path(out_dir) / "plan.json").write_text(json.dumps({"diagrams": ["one", "two"]}))
        return {"project": "Spy", "meta": {"title": "Spy model"}}

    def apply(self, ctx):
        yield {"stage": "Plan", "status": "done", "counts": {"diagrams": len(ctx.plan["diagrams"])},
               "message": str(ctx.out_dir)}


class Sleeper(Applies):
    id, label, tool = "sleeper", "Sleeps", "papyrus"
    params = []

    @staticmethod
    def prepare(params, inputs, out_dir, emit):
        emit({"stage": "Sleep", "status": "running"})
        while True:
            time.sleep(0.2)


class Escaper(Applies):
    id, label, tool = "escaper", "Points outside", "papyrus"
    params = []

    @staticmethod
    def prepare(params, inputs, out_dir, emit):
        return {"project": "../../etc"}


class Linker(Applies):
    id, label, tool = "linker", "Links out", "papyrus"
    params = []

    @staticmethod
    def prepare(params, inputs, out_dir, emit):
        d = project(out_dir, "Link")
        (d / "passwd").symlink_to("/etc/passwd")
        return {"project": "Link"}


class Hog(Applies):
    id, label, tool = "hog", "Eats memory", "papyrus"
    params = []

    @staticmethod
    def prepare(params, inputs, out_dir, emit):
        x = bytearray(2 * 1024 ** 3)  # past the test's memory limit
        return {"project": str(len(x))}


class Filler(Applies):
    id, label, tool = "filler", "Writes too much", "papyrus"
    params = []

    @staticmethod
    def prepare(params, inputs, out_dir, emit):
        d = project(out_dir, "Fill")
        (d / "big.bin").write_bytes(b"x" * (3 * 1024 * 1024))
        return {"project": "Fill"}


class Crasher(Applies):
    id, label, tool = "crasher", "Crashes", "papyrus"
    params = []

    @staticmethod
    def prepare(params, inputs, out_dir, emit):
        raise KeyError("an internal detail")
