# SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
#
# SPDX-License-Identifier: Apache-2.0

"""Project archives, uploads and the job sandbox (core/jobs/benchwrap_jobs: archive, intake, runner, worker): tool and
version detection (Capella 7.0.x, 6.0.x, Papyrus,
unknown tools), every refusal of the malicious corpus (generated here: path traversal, absolute and drive paths,
symbolic links, device files, zip bombs per member and as a whole, nested archives, XXE and "billion laughs" XML,
encrypted members, duplicates, too many entries, a non-zip named .zip), the unpacking, the intake (quarantine, size cap,
sniffing), the runner (its answers, limits, timeout, cancel, environment, output validation), the matching of tool
images.

    cd core/lobby && uv run python -m unittest discover -s tests -v
"""

import io
import os
from pathlib import Path
import shutil
import stat
import sys
import tempfile
import time
import unittest
from unittest import mock
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import benchwrap_lobby  # noqa: E402,F401  (puts core/jobs on sys.path)
from benchwrap_jobs import archive, intake, runner  # noqa: E402
from benchwrap_jobs.archive import Limits, Rejected  # noqa: E402
from benchwrap_jobs.runner import JobLimits, JobSpec, SubprocessRunner  # noqa: E402
from benchwrap_lobby.config import load_catalog, version_matches  # noqa: E402
from benchwrap_lobby.main import no_image_message  # noqa: E402

CORE = Path(__file__).resolve().parents[2]

PROJECT = "<?xml version=\"1.0\" encoding=\"UTF-8\"?>\n<projectDescription>\n\t<name>{}</name>\n</projectDescription>\n"


def capella_xml(ns: str, comment: str | None = None) -> str:
    c = f"\n<!--Capella_Version_{comment}-->" if comment else ""
    return (f'<?xml version="1.0" encoding="UTF-8"?>\n{c}\n<org.polarsys.capella.core.data.capellamodeller:Project '
            f'xmi:version="2.0" xmlns:xmi="http://www.omg.org/XMI" '
            f'xmlns:libraries="http://www.polarsys.org/capella/common/libraries/{ns}" '
            f'xmlns:org.polarsys.capella.core.data.capellamodeller="http://www.polarsys.org/capella/core/modeller/{ns}" '
            f'id="x" name="Sys"/>\n')


def afm(version: str) -> str:
    return ('<?xml version="1.0" encoding="UTF-8"?>\n<metadata:Metadata xmi:version="2.0" '
            'xmlns:xmi="http://www.omg.org/XMI" xmlns:metadata="http://www.polarsys.org/kitalpha/ad/metadata/1.0.0" '
            f'id="_a">\n  <viewpointReferences id="_b" vpId="org.polarsys.capella.core.viewpoint" version="{version}"/>\n'
            '</metadata:Metadata>\n')


def uml(uml2="5.0.0", sysml="1.6") -> str:
    s = f' xmlns:Blocks="http://www.eclipse.org/papyrus/sysml/{sysml}/SysML/Blocks"' if sysml else ""
    return (f'<?xml version="1.0" encoding="UTF-8"?>\n<xmi:XMI xmi:version="20131001" xmlns:xmi="http://www.omg.org/spec/XMI/20131001" '
            f'xmlns:uml="http://www.eclipse.org/uml2/{uml2}/UML"{s}>\n<uml:Model xmi:id="m" name="M"/>\n</xmi:XMI>\n')


def make_zip(path: Path, files: dict, unix_modes: dict | None = None, compress=zipfile.ZIP_DEFLATED) -> Path:
    with zipfile.ZipFile(path, "w", compress) as z:
        for name, data in files.items():
            info = zipfile.ZipInfo(name, (2026, 1, 1, 0, 0, 0))
            info.compress_type = compress
            if unix_modes and name in unix_modes:
                info.create_system = 3
                info.external_attr = unix_modes[name] << 16
            z.writestr(info, data if isinstance(data, bytes) else data.encode())
    return path


def capella_project(name="In-Flight Entertainment System", ns="7.0.0", comment="7.0.1", afm_version=None, top=None):
    top = name if top is None else top
    p = f"{top}/" if top else ""
    files = {f"{p}.project": PROJECT.format(name), f"{p}{name}.aird": "<aird/>", f"{p}{name}.capella": capella_xml(ns, comment),
             f"{p}images/x.png": b"\x89PNG....", f"{p}.git/hooks/pre-commit": "#!/bin/sh\necho pwned\n",
             "__MACOSX/._x": "junk"}
    if afm_version:
        files[f"{p}{name}.afm"] = afm(afm_version)
    return files


class Base(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp(prefix="archive-test-"))
        self.addCleanup(shutil.rmtree, self.d, True)

    def zip(self, files, **kw) -> Path:
        return make_zip(self.d / f"t{len(list(self.d.iterdir()))}.zip", files, **kw)

    def refused(self, files, kind, text=None, **kw):
        with self.assertRaises(Rejected) as cm:
            archive.inspect(self.zip(files, **kw))
        self.assertEqual(cm.exception.kind, kind, cm.exception.message)
        if text:
            self.assertIn(text, cm.exception.message)
        return cm.exception


class Detection(Base):
    def test_capella_7(self):
        p = archive.inspect(self.zip(capella_project()))
        self.assertEqual((p.tool, p.version, p.metamodel, p.label), ("capella", "7.0.1", "7.0.0", "Capella 7.0.1"))
        self.assertEqual((p.name, p.root, p.model), ("In-Flight Entertainment System", "In-Flight Entertainment System",
                                                     "In-Flight Entertainment System.aird"))
        self.assertEqual(p.files, 4)  # .project, .aird, .capella, the image (not .git, not __MACOSX)

    def test_capella_7_without_comment_or_afm(self):
        p = archive.inspect(self.zip(capella_project(comment=None)))
        self.assertEqual((p.version, p.label), ("7.0.0", "Capella 7.0.0"))

    def test_capella_6_from_the_afm(self):
        p = archive.inspect(self.zip(capella_project(ns="6.0.0", comment=None, afm_version="6.0.0")))
        self.assertEqual((p.tool, p.version, p.metamodel), ("capella", "6.0.0", "6.0.0"))

    def test_afm_first_and_the_sirius_level(self):
        p = archive.inspect(self.zip(capella_project(ns="6.0.0", comment="6.0.1")))  # a fake 6.0.1 (none exists)
        self.assertEqual(p.label, "Capella 6.0.1")
        p = archive.inspect(self.zip(capella_project(ns="6.0.0", comment="6.0.0", afm_version="6.1.0")))
        self.assertEqual(p.version, "6.1.0")  # the .afm is the release (6.1 shares 6.0's namespaces)
        # no .afm, no comment: the .aird's Sirius level tells 6.0 from 6.1; without it, "6.0 or 6.1"
        files = capella_project(name="P", ns="6.0.0", comment=None)
        files["P/P.aird"] = '<?xml version="1.0"?><viewpoint:DAnalysis xmlns:viewpoint="http://www.eclipse.org/sirius/1.1.0" version="15.1.0.202211301600"/>'
        self.assertEqual(archive.inspect(self.zip(files)).version, "6.1")
        files["P/P.aird"] = '<?xml version="1.0"?><xmi:XMI xmlns:xmi="http://www.omg.org/XMI"><viewpoint:DAnalysis version="15.0.0.202201261500"/></xmi:XMI>'
        self.assertEqual(archive.inspect(self.zip(files)).version, "6.0")
        files["P/P.aird"] = "<aird/>"
        p = archive.inspect(self.zip(files))
        self.assertEqual((p.version, p.note), ("6.0.0", "Capella 6.0 or 6.1: the project has no .afm to tell them apart"))

    def test_addons_from_the_afm(self):
        files = capella_project(name="P", afm_version="7.0.1")
        files["P/P.afm"] = afm("7.0.1").replace("</metadata:Metadata>", '  <viewpointReferences id="_c" '
                                                 'vpId="org.polarsys.capella.filtering" version="1.6.0"/>\n</metadata:Metadata>')
        p = archive.inspect(self.zip(files))
        self.assertEqual(p.addons, [{"id": "org.polarsys.capella.filtering", "version": "1.6.0"}])

    def test_catalog_rules_come_first(self):
        rules = [{"tool": "capella", "kind": "metamodel", "uri": "http://www.polarsys.org/capella/core/modeller/6.0.0",
                  "version": "6.0"}]
        p = archive.inspect(self.zip(capella_project(ns="6.0.0", comment=None)), None, rules)
        self.assertEqual((p.version, p.note), ("6.0", None))

    def test_capella_project_at_the_top_level_and_without_dot_project(self):
        p = archive.inspect(self.zip(capella_project(name="IFE", top="")))
        self.assertEqual((p.root, p.name), ("", "IFE"))
        files = capella_project(name="IFE")
        del files["IFE/.project"]
        p = archive.inspect(self.zip(files))
        self.assertEqual((p.name, p.has_project_file), ("IFE", False))

    def test_papyrus(self):
        files = {"SysMLDemo/.project": PROJECT.format("SysMLDemo"), "SysMLDemo/SysMLDemo.di": "<di/>",
                 "SysMLDemo/SysMLDemo.uml": uml(), "SysMLDemo/SysMLDemo.notation": "<notation/>"}
        p = archive.inspect(self.zip(files))
        self.assertEqual((p.tool, p.version, p.profiles, p.model), ("papyrus", "5.0.0", ["SysML 1.6"], "SysMLDemo.di"))
        self.assertEqual(p.label, "Papyrus (UML2 5.0.0, SysML 1.6)")
        self.assertIn("Papyrus 1.0 or later", p.release)
        files["SysMLDemo/SysMLDemo.uml"] = uml("4.0.0", "1.4")
        p = archive.inspect(self.zip(files))
        self.assertEqual((p.version, p.profiles), ("4.0.0", ["SysML 1.4"]))

    def test_other_tools_and_no_model(self):
        e = self.refused({"Fleet/fleet.mdzip": b"PK\x03\x04xx"}, "unsupported", "Cameo")
        self.assertEqual(e.detected, {"tool": "Cameo / MagicDraw"})
        self.refused({"P/.project": PROJECT.format("P"), "P/readme.txt": "hi"}, "no-model")
        self.refused({"P/.project": PROJECT.format("P"), "P/m.aird": "<aird/>"}, "unsupported", "no Capella model")
        self.refused({"P/.project": PROJECT.format("P"), "P/m.uml": uml()}, "unsupported", "without Papyrus")
        self.refused({}, "no-model")

    def test_projects(self):
        files = {**capella_project(name="A"), **capella_project(name="B")}
        self.refused(files, "projects", "2 Eclipse projects")
        files = {"a/m.aird": "x", "a/m.capella": capella_xml("7.0.0"), "b/n.di": "y"}
        self.refused(files, "projects", "several folders")

    def test_not_a_zip(self):
        p = self.d / "model.zip"
        p.write_bytes(b"%PDF-1.7 not a zip at all")
        with self.assertRaises(Rejected) as cm:
            archive.inspect(p)
        self.assertEqual(cm.exception.kind, "broken")
        p.write_bytes(b"PK\x03\x04" + os.urandom(200))  # a zip's magic, then garbage
        with self.assertRaises(Rejected) as cm:
            archive.inspect(p)
        self.assertEqual(cm.exception.kind, "broken")


class Malicious(Base):
    def test_paths(self):
        base = capella_project(name="P")
        for bad in ("../evil.txt", "P/../../evil", "/etc/cron.d/x", "C:/Windows/x", "P\\..\\..\\evil", "\\\\server\\share"):
            with self.subTest(bad=bad):
                self.refused({**base, bad: "x"}, "unsafe")
        self.refused({**base, "P/a\x01b": "x"}, "unsafe", "control characters")

    def test_links_and_devices(self):
        base = capella_project(name="P")
        self.refused({**base, "P/link": "/etc/passwd"}, "unsafe", "symbolic link",
                     unix_modes={"P/link": stat.S_IFLNK | 0o777})
        for mode in (stat.S_IFCHR, stat.S_IFBLK, stat.S_IFIFO, stat.S_IFSOCK):
            self.refused({**base, "P/dev": ""}, "unsafe", "device", unix_modes={"P/dev": mode | 0o644})

    def test_zip_bomb_member(self):
        base = capella_project(name="P")
        self.refused({**base, "P/zeros.bin": b"\0" * (20 * 1024 * 1024)}, "unsafe", "zip bomb")

    def test_zip_bomb_whole(self):
        # many members of 1 MB each (none checked alone), compressed ~1000:1 together
        base = capella_project(name="P")
        files = {**base, **{f"P/z{i}.bin": b"\0" * (1024 * 1024) for i in range(12)}}
        e = self.refused(files, "unsafe", "as a whole")
        self.assertIn("zip bomb", e.message)

    def test_sizes_and_counts(self):
        base = capella_project(name="P")
        with self.assertRaises(Rejected) as cm:
            archive.inspect(self.zip({**base, **{f"P/f{i}": "x" for i in range(30)}}), Limits(max_files=20))
        self.assertEqual(cm.exception.kind, "too-large")
        with self.assertRaises(Rejected) as cm:
            archive.inspect(self.zip({**base, "P/big": os.urandom(300 * 1024)}), Limits(max_bytes=200 * 1024))
        self.assertEqual(cm.exception.kind, "too-large")

    def test_nested_archives(self):
        inner = io.BytesIO()
        with zipfile.ZipFile(inner, "w") as z:
            z.writestr("bomb.bin", b"\0" * 1000)
        base = capella_project(name="P")
        self.refused({**base, "P/inner.zip": inner.getvalue()}, "unsafe", "archive(s) inside")
        self.refused({**base, "P/innocent.png": inner.getvalue()}, "unsafe", "archive(s) inside")  # by its bytes
        self.refused({**base, "P/data.tar.gz": b"\x1f\x8b\x08\x00rest"}, "unsafe", "archive(s) inside")

    def test_xxe_and_billion_laughs(self):
        xxe = ('<?xml version="1.0"?>\n<!DOCTYPE r [<!ENTITY x SYSTEM "file:///etc/passwd">]>\n'
               '<org.polarsys.capella.core.data.capellamodeller:Project xmlns:org.polarsys.capella.core.data.capellamodeller='
               '"http://www.polarsys.org/capella/core/modeller/7.0.0" name="&x;"/>')
        lol = ('<?xml version="1.0"?>\n<!DOCTYPE lolz [<!ENTITY lol "lol">' +
               "".join(f'<!ENTITY lol{i} "{("&lol" + str(i - 1) + ";") * 10 if i > 1 else "&lol;" * 10}">' for i in range(1, 10))
               + ']>\n<lolz>&lol9;</lolz>')
        for bad in (xxe, lol):
            files = capella_project(name="P")
            files["P/P.capella"] = bad
            self.refused(files, "unsafe", "DTD")
            files = {"Q/.project": PROJECT.format("Q"), "Q/Q.di": "<di/>", "Q/Q.uml": bad, "Q/Q.notation": "<n/>"}
            self.refused(files, "unsafe", "DTD")
        # an entity declared in the .project too (its name is read with the same parser)
        files = capella_project(name="P")
        files["P/.project"] = '<!DOCTYPE p [<!ENTITY n "x">]><projectDescription><name>&n;</name></projectDescription>'
        self.refused(files, "unsafe")

    def test_encrypted_and_duplicates(self):
        p = self.zip(capella_project(name="P"))
        data = bytearray(p.read_bytes())
        # set the "encrypted" flag on every central directory entry
        i = data.find(b"PK\x01\x02")
        while i >= 0:
            data[i + 8] |= 1
            i = data.find(b"PK\x01\x02", i + 4)
        p.write_bytes(bytes(data))
        with self.assertRaises(Rejected) as cm:
            archive.inspect(p)
        self.assertIn("encrypted", cm.exception.message)
        dup = self.d / "dup.zip"
        with zipfile.ZipFile(dup, "w") as z:
            for n, v in capella_project(name="P").items():
                z.writestr(n, v)
            import warnings
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                z.writestr("P/P.aird", "<other/>")
        with self.assertRaises(Rejected) as cm:
            archive.inspect(dup)
        self.assertIn("twice", cm.exception.message)


class Extract(Base):
    def test_unpack_and_rename(self):
        z = self.zip(capella_project(name="P", top="P"))
        p = archive.inspect(z)
        (self.d / "out").mkdir()
        out = archive.extract(z, p, self.d / "out")
        self.assertEqual(sorted(str(x.relative_to(out)) for x in out.rglob("*") if x.is_file()),
                         [".project", "P.aird", "P.capella", "images/x.png"])  # no .git, no __MACOSX
        with self.assertRaises(FileExistsError):  # never into an existing directory
            archive.extract(z, p, self.d / "out")
        out2 = archive.extract(z, p, self.d / "out", name="P-2")
        self.assertIn("<name>P-2</name>", (out2 / ".project").read_text())
        with self.assertRaises(Rejected):
            archive.extract(z, p, self.d / "out", name="../x")

    def test_writes_a_dot_project(self):
        files = capella_project(name="IFE")
        del files["IFE/.project"]
        z = self.zip(files)
        out = archive.extract(z, archive.inspect(z), self.d)
        self.assertIn("<name>IFE</name>", (out / ".project").read_text())


class Intake(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.d = Path(tempfile.mkdtemp(prefix="intake-test-"))

    async def asyncTearDown(self):
        shutil.rmtree(self.d, True)

    def test_sniff(self):
        self.assertEqual(intake.sniff(b"PK\x03\x04rest"), "zip")
        self.assertEqual(intake.sniff(b"%PDF-1.7"), "pdf")
        self.assertEqual(intake.sniff(b"\n\n%PDF-1.4"), "pdf")
        self.assertIsNone(intake.sniff(b"MZ\x90\x00"))
        self.assertEqual(intake.accepted_types(".pdf,application/pdf"), {"pdf"})
        self.assertEqual(intake.accepted_types([".zip"]), {"zip"})

    async def chunks(self, *parts):
        for p in parts:
            yield p

    async def test_quarantine(self):
        q = intake.Quarantine(self.d / "q")
        r = await q.receive(self.chunks(b"%PDF-", b"x" * 100), 1000)
        self.assertEqual((r.size, r.kind, len(r.sha256)), (105, "pdf", 64))
        self.assertEqual(r.path.parent, self.d / "q")
        self.assertEqual(stat.S_IMODE(r.path.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE((self.d / "q").stat().st_mode), 0o700)
        self.assertEqual(len(r.path.name), 32)
        with self.assertRaises(intake.TooLarge):
            await q.receive(self.chunks(b"x" * 600, b"x" * 600), 1000)
        self.assertEqual(len(list((self.d / "q").iterdir())), 1)  # the oversized one is gone
        self.assertEqual(q.sweep(), 1)
        self.assertEqual(list((self.d / "q").iterdir()), [])

    def runner(self, cancelled=None):
        return SubprocessRunner(sys_path=[str(Path(__file__).resolve().parent)], cancelled=cancelled)

    def prepare(self, cls, params=None, cancelled=None, inputs=(), **limits):
        lim = JobLimits(**{"memory_mb": 1024, "cpu_s": 60, "wall_s": 20.0, "output_mb": 8, "files": 10, **limits})
        spec = JobSpec("import-prepare", "test", {**(params or {}), "_context": {"spec": f"sandbox_tasks:{cls}"}},
                       list(inputs), lim)
        events = []
        r = self.runner(cancelled).run(spec, self.d / f"out-{time.monotonic_ns()}", events.append)
        return r, events

    def test_inspect_archive_job(self):
        z = make_zip(self.d / "m.zip", capella_project())
        d = runner.inspect_archive(z, Limits(), self.d / "w")
        self.assertTrue(d["ok"], d)
        self.assertEqual((d["project"]["label"], d["project"]["project"], d["project"]["model_file"]),
                         ("Capella 7.0.1", "In-Flight Entertainment System", "In-Flight Entertainment System.aird"))
        z = make_zip(self.d / "bad.zip", {**capella_project(name="P"), "../x": "x"})
        d = runner.inspect_archive(z, Limits(), self.d / "w2")
        self.assertEqual((d["ok"], d["kind"]), (False, "unsafe"))

    def test_extract_archive_job(self):
        z = make_zip(self.d / "m.zip", capella_project(name="P"))
        spec = JobSpec("extract-archive", None, {"limits": Limits().to_dict()}, [str(z)],
                       JobLimits(output_mb=8, files=20))
        r = SubprocessRunner().run(spec, self.d / "out")
        self.assertTrue(r.ok, r.reason)
        self.assertEqual(r.files, ["P/.project", "P/P.aird", "P/P.capella", "P/images/x.png"])
        self.assertEqual(r.data["project"], "P")

    def test_runner_timeout_cancel_events(self):
        t0 = time.monotonic()
        r, events = self.prepare("Sleep", wall_s=1.0)
        self.assertEqual((r.ok, r.limit, r.reason), (False, "time", "limit reached: time (1 s)"))
        self.assertEqual(events, [{"stage": "sleep", "status": "running"}])
        self.assertLess(time.monotonic() - t0, 10)
        t0 = time.monotonic()
        r, _ = self.prepare("Sleep", cancelled=lambda: time.monotonic() - t0 > 0.5)
        self.assertTrue(r.cancelled)
        with self.assertRaises(runner.JobFailed) as cm:  # the lobby's inspection, timed out
            runner.inspect_archive(make_zip(self.d / "m.zip", capella_project()), Limits(), self.d / "w",
                                   JobLimits(wall_s=0.0001))
        self.assertTrue(cm.exception.timeout)

    def test_runner_reasons_never_traces(self):
        r, _ = self.prepare("Crash")
        self.assertFalse(r.ok)
        self.assertNotIn("internal detail", r.reason)
        self.assertIn("internal error", r.reason)
        r, _ = self.prepare("NoMemory")
        self.assertEqual((r.reason, r.limit), ("limit reached: memory", "memory"))
        r, _ = self.prepare("Fill", {"bytes": 2 * 1024 * 1024}, output_mb=1)
        self.assertEqual((r.ok, r.limit), (False, "output"))
        r, _ = self.prepare("Fill", {"bytes": 4096})
        self.assertEqual((r.ok, r.files), (True, ["P/big.bin"]))

    def test_runner_environment_and_inputs(self):
        os.environ["BENCHWRAP_TEST_SECRET_TOKEN"] = "do-not-leak"
        up = self.d / "doc.pdf"
        up.write_bytes(b"%PDF-")
        try:
            r, events = self.prepare("Environment", inputs=[str(up)])
            self.assertTrue(r.ok, r.reason)
            self.assertNotIn("BENCHWRAP_TEST_SECRET_TOKEN", events[0]["message"])
            self.assertIn("BENCHWRAP_JOB_OUT", events[0]["message"])
        finally:
            del os.environ["BENCHWRAP_TEST_SECRET_TOKEN"]
        self.assertTrue(up.exists())  # the job had a copy

    @unittest.skipUnless(sys.platform.startswith("linux"), "RLIMIT_AS is enforced on Linux")
    def test_runner_memory_limit(self):
        r, _ = self.prepare("Hog", memory_mb=512)
        self.assertEqual((r.ok, r.limit), (False, "memory"), r.reason)

    def test_validate_output(self):
        out = self.d / "o"
        (out / "P").mkdir(parents=True)
        (out / "P" / "a").write_bytes(b"x" * 10)
        self.assertEqual(runner.validate_output(out, JobLimits(output_mb=1, files=1)), ["P/a"])
        (out / "P" / "b").write_bytes(b"x")
        with self.assertRaises(runner.OutputRejected):
            runner.validate_output(out, JobLimits(output_mb=1, files=1))
        (out / "P" / "b").unlink()
        (out / "P" / "l").symlink_to("/etc/passwd")
        with self.assertRaisesRegex(runner.OutputRejected, "link"):
            runner.validate_output(out, JobLimits(output_mb=1, files=5))

    def test_untrusted_answer_validated(self):
        class Liar:
            cancelled = None

            def run(self, spec, out_dir, on_event=None):
                return runner.JobResult(True, None, {"tool": "rm -rf", "files": "many"})
        with self.assertRaises(runner.JobFailed):
            runner.inspect_archive(self.d / "x.zip", Limits(), self.d / "w", runner=Liar())

    def test_runner_choice(self):
        with mock.patch.dict(os.environ, {"BENCHWRAP_JOB_RUNNER": "subprocess"}):
            self.assertIsInstance(runner.get_runner(), SubprocessRunner)
        with mock.patch.dict(os.environ, {"BENCHWRAP_JOB_RUNNER": "nonsense"}):
            with self.assertRaises(ValueError):
                runner.get_runner()


class ToolImages(unittest.TestCase):
    CATALOG = '''
[[tool]]
id = "capella-7"
tool = "capella"
label = "Capella 7.0.1"
tool_version = "7.0.1"
versions = ["7.0.*"]
migrates = [">=5.0, <7.0"]
image = "capella-puppet:latest"

[[tool]]
id = "papyrus-7"
tool = "papyrus"
label = "Papyrus 7.1.0"
versions = ["5.*"]
profiles = ["SysML 1.6"]
image = "papyrus-puppet:latest"

[[template]]
id = "project"
kind = "project"

[[template]]
id = "eulynx"
importer = "eulynx"
tool = "papyrus"
accept = [".pdf"]

[[namespace]]
tool = "capella"
uri = "http://example.org/capella/9"
version = "9.0.0"
'''

    def setUp(self):
        d = Path(tempfile.mkdtemp(prefix="tools-test-"))
        self.addCleanup(shutil.rmtree, d, True)
        (d / "catalog.toml").write_text(self.CATALOG)
        self.cat = load_catalog(d / "catalog.toml")

    def test_versions(self):
        self.assertTrue(version_matches("7.0.1", "7.0.*") and version_matches("7.0.0", "7.0"))
        self.assertFalse(version_matches("7.1.0", "7.0") or version_matches(None, "7.0"))
        self.assertTrue(version_matches("6.0.1", ">=6.0, <6.1") and not version_matches("6.1.0", ">=6.0,<6.1"))

    def test_matching(self):
        c = self.cat
        self.assertEqual(c.tool_for("capella", "7.0.0").id, "capella-7")
        self.assertIsNone(c.tool_for("capella", "6.0.1"))
        self.assertEqual(c.tool_for("papyrus", "5.0.0", ["SysML 1.6"]).id, "papyrus-7")
        self.assertIsNone(c.tool_for("papyrus", "5.0.0", ["SysML 1.4"]))
        self.assertIsNone(c.tool_for("papyrus", "4.0.0", []))
        self.assertEqual([t.id for t in c.templates], ["project", "eulynx"])
        self.assertEqual(c.tool_named("papyrus").id, "papyrus-7")
        self.assertEqual(c.namespaces[0]["version"], "9.0.0")

    def test_addons(self):
        d = Path(tempfile.mkdtemp(prefix="tools-addons-"))
        self.addCleanup(shutil.rmtree, d, True)
        (d / "catalog.toml").write_text(self.CATALOG.replace('image = "capella-puppet:latest"',
                                        'image = "capella-puppet:latest"\naddons = { "capella.filtering" = "1.7.*" }'))
        c = load_catalog(d / "catalog.toml")
        p = {"tool": "capella", "version": "7.0.1", "label": "Capella 7.0.1",
             "addons": [{"id": "org.polarsys.capella.filtering", "version": "1.6.0"}]}
        tool, problem = c.match_tool(p)
        self.assertIsNone(tool)
        self.assertEqual(problem, "the add-on org.polarsys.capella.filtering 1.6.0, while Capella 7.0.1 has 1.7.*")
        msg, _ = no_image_message(c, p, problem)
        self.assertIn("uses the add-on org.polarsys.capella.filtering 1.6.0", msg)
        p["addons"][0]["version"] = "1.7.0"
        self.assertEqual(c.match_tool(p)[0].id, "capella-7")

    def test_honest_messages(self):
        msg, mig = no_image_message(self.cat, {"tool": "capella", "version": "6.0.1", "label": "Capella 6.0.1"})
        self.assertEqual(mig, "Capella 7.0.1")
        self.assertTrue(msg.startswith("This is a Capella 6.0.1 project. This sandbox has Capella 7.0.1: ask an "
                                       "administrator to install a Capella 6.0.1 tool image, or migrate"), msg)
        msg, mig = no_image_message(self.cat, {"tool": "capella", "version": "4.0.0", "label": "Capella 4.0.0"})
        self.assertIsNone(mig)
        self.assertNotIn("migrate", msg)
        msg, _ = no_image_message(self.cat, {"tool": "papyrus", "version": "5.0.0", "label": "Papyrus (UML2 5.0.0, SysML 1.4)",
                                             "profiles": ["SysML 1.4"], "release": "Papyrus 1.0 or later"})
        self.assertIn("This sandbox has Papyrus 7.1.0 (with SysML 1.6)", msg)


if __name__ == "__main__":
    unittest.main()
