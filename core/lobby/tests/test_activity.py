# SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
#
# SPDX-License-Identifier: Apache-2.0

"""benchwrap-activity on synthetic sources (documentation-range addresses only): grouping people through client ids,
bot detection, IP truncation, the lobby journal's lifecycle, the request logs and missing sources.

    cd core/lobby && .venv/bin/python -m unittest tests.test_activity -v
"""

from contextlib import redirect_stdout
from datetime import datetime, timezone
import importlib.machinery
import importlib.util
import io
import json
from pathlib import Path
import shutil
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / "benchwrap-activity"
_loader = importlib.machinery.SourceFileLoader("benchwrap_activity", str(SCRIPT))
_spec = importlib.util.spec_from_loader("benchwrap_activity", _loader)
act = importlib.util.module_from_spec(_spec)
_loader.exec_module(act)

FIREFOX = "Mozilla/5.0 (X11; Linux x86_64; rv:150.0) Gecko/20100101 Firefox/150.0"
PHONE = "Mozilla/5.0 (Android 14; Mobile; rv:150.0) Gecko/150.0 Firefox/150.0"
CHROME = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/150.0.0.0 Safari/537.36"
SKYPE = "Mozilla/5.0 (Windows NT 6.1; WOW64) SkypeUriPreview Preview/0.5 skype-url-preview@microsoft.com"
T0 = datetime(2026, 11, 23, 10, 0, tzinfo=timezone.utc).timestamp()
FULL_IPS = ["192.0.2.10", "198.51.100.7", "203.0.113.20", "203.0.113.30", "203.0.113.40", "203.0.113.50",
            "198.51.100.99", "2001:db8:1:2::5"]


def caddy(t, ip, method, uri, status=200, ua=FIREFOX, cid=None, user=None, **extra):
    h = {"User-Agent": [ua]} if ua is not None else {}
    if cid:
        h["X-Client-Id"] = [cid]
    if user:
        h["X-User"] = [user]
    for k, v in extra.items():
        h[k.replace("_", "-")] = [v]
    return json.dumps({"ts": T0 + t, "request": {"client_ip": ip, "method": method, "host": "sandbox.example",
                                                  "uri": uri, "headers": h}, "status": status, "duration": 0.25})


CADDY = [
    # Alice: lobby, join, a few changes, then the instance stopped (503); later from another network, same client id
    caddy(0, "192.0.2.10", "GET", "/benchwrap/"),
    caddy(1, "192.0.2.10", "GET", "/benchwrap/lobby/api/models"),
    caddy(2, "192.0.2.10", "POST", "/benchwrap/lobby/api/models/alpha/join", 202, cid="c-alice", user="Alice"),
    # before the request log starts (an older deploy): only the caddy log has it
    caddy(20, "192.0.2.10", "POST", "/benchwrap/m/alpha/api/diagram/_abcdefghijklmnopqr/note", cid="c-alice",
          user="Alice"),
    caddy(40, "192.0.2.10", "POST", "/benchwrap/m/alpha/api/set", cid="c-alice", user="Alice"),
    caddy(41, "192.0.2.10", "POST", "/benchwrap/m/alpha/api/cursor", cid="c-alice", user="Alice"),
    caddy(42, "192.0.2.10", "POST", "/benchwrap/m/alpha/api/diagram/_abcdefghijklmnopqr/elk", cid="c-alice",
          user="Alice"),
    caddy(43, "192.0.2.10", "POST", "/benchwrap/m/alpha/api/agent/plan", cid="c-alice", user="Alice"),
    caddy(900, "192.0.2.10", "GET", "/benchwrap/m/alpha/api/status", 503),
    caddy(1000, "198.51.100.7", "POST", "/benchwrap/lobby/api/models/alpha/join?fresh=1", 202, ua=PHONE,
          cid="c-alice", user="Alice"),
    # an anonymous phone that only looked at the lobby (its script ran: the models list)
    caddy(100, "2001:db8:1:2::5", "GET", "/benchwrap/", ua=PHONE),
    caddy(101, "2001:db8:1:2::5", "GET", "/benchwrap/lobby/api/models", ua=PHONE),
    # bots: a link previewer, an empty user agent, an automated Chrome, a page-only fetch, a scanner outside the app
    caddy(200, "203.0.113.20", "GET", "/benchwrap/", ua=SKYPE),
    caddy(201, "203.0.113.30", "GET", "/benchwrap/", ua=""),
    caddy(202, "203.0.113.40", "GET", "/benchwrap/", ua=CHROME, Sec_Ch_Ua_Full_Version_List='"Chromium";v="150"'),
    caddy(203, "203.0.113.40", "GET", "/benchwrap/lobby/api/models", ua=CHROME,
          Sec_Ch_Ua_Full_Version_List='"Chromium";v="150"'),
    caddy(204, "203.0.113.50", "GET", "/benchwrap/", ua=CHROME),
    caddy(205, "198.51.100.99", "GET", "/wp-login.php", 404, ua=CHROME),
    caddy(206, "198.51.100.99", "PROPFIND", "/.env", 405, ua=CHROME),
    caddy(207, "192.0.2.10", "POST", "/benchwrap/lobby/api/models/alpha/join", 429, cid="c-alice", user="Alice"),
    caddy(99999, "192.0.2.10", "GET", "/benchwrap/"),  # outside the period
]


def jl(t, unit, msg):
    stamp = datetime.fromtimestamp(T0 + t, timezone.utc).isoformat(timespec="seconds")
    return f"{stamp} host {unit}[42]: {msg}"


JOURNAL = "\n".join([
    jl(0, "benchwrap-lobby", "2026-11-23 10:00:00,000 INFO benchwrap.lobby: lobby up: catalog c.toml (alpha), state s, enabled"),
    jl(2, "benchwrap-lobby", "2026-11-23 10:00:02,000 INFO benchwrap.lobby: join id=alpha ip=192.0.2.10 email=- -> spawning"),
    jl(3, "benchwrap-lobby", "INFO benchwrap.lobby: copy id=alpha resumed (made 2026-11-23T08:00:00+00:00)"),
    jl(4, "benchwrap-lobby", "INFO benchwrap.lobby: spawn id=alpha container=bw-alpha port=8900 image=x"),
    jl(30, "benchwrap-lobby", "INFO benchwrap.lobby: running id=alpha puppet=:8900 backend=:8950 copy=resumed in 26s"),
    jl(50, "bw-alpha", "[puppet] error on /icon: java.lang.IllegalArgumentException: unknown icon 0123456789ab"),
    jl(51, "bw-alpha", "[puppet] error on /icon: java.lang.IllegalArgumentException: unknown icon ba9876543210"),
    jl(60, "benchwrap-lobby", "Traceback (most recent call last):"),
    jl(60, "benchwrap-lobby", '  File "x.py", line 1, in f'),
    jl(60, "benchwrap-lobby", "RuntimeError: boom"),
    jl(207, "benchwrap-lobby", "INFO benchwrap.lobby: join id=alpha ip=192.0.2.10 email=- refused: spawn rate"),
    jl(830, "benchwrap-lobby", "INFO benchwrap.lobby: stop id=alpha reason=idle 800s (was running)"),
    jl(832, "benchwrap-lobby", "INFO benchwrap.lobby: stopped id=alpha (work kept)"),
    jl(1000, "benchwrap-lobby", "INFO benchwrap.lobby: join id=alpha ip=198.51.100.7 email=- fresh -> spawning"),
    jl(1001, "benchwrap-lobby", "INFO benchwrap.lobby: copy id=alpha fresh (made 2026-11-23T10:16:41+00:00)"),
    jl(1020, "benchwrap-lobby", "INFO benchwrap.lobby: running id=alpha puppet=:8900 backend=:8950 copy=fresh in 19s"),
]) + "\n"

REQUESTS = [
    {"t": "2026-11-23T10:00:40.000+00:00", "method": "POST", "path": "/api/set", "status": 200, "ms": 30,
     "client": "c-alice", "user": "Alice"},
    {"t": "2026-11-23T10:00:43.000+00:00", "method": "POST", "path": "/api/agent/plan", "status": 200, "ms": 12000,
     "client": "c-alice", "user": "Alice", "request": "Add a capability for streaming", "steps": ["create:Capability"],
     "kind": "plan"},
    {"t": "2026-11-23T10:00:50.000+00:00", "method": "POST", "path": "/api/agent/apply", "status": 422, "ms": 40,
     "client": "c-alice", "user": "Alice", "guard": ["refused 422: not in the plan"]},
    {"t": "2026-11-23T10:00:55.000+00:00", "method": "POST", "path": "/api/menu/run", "status": 403, "ms": 3,
     "client": "c-alice", "user": "Alice", "refused": "not on the public demo"},
]


class Activity(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="activity-test-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        (self.tmp / "access.jsonl").write_text("\n".join(CADDY) + "\nnot json\n")
        (self.tmp / "journal.txt").write_text(JOURNAL)
        logs = self.tmp / "state" / "logs" / "alpha"
        logs.mkdir(parents=True)
        (logs / "requests-2026-11-23.jsonl").write_text("".join(json.dumps(e) + "\n" for e in REQUESTS))
        (logs / "changes-20261123T101400Z-stop.txt").write_text(
            "commit 1234\nAuthor: x\nDate:   now\n\n    Set name of LF\n\n a.capella | 2 +-\n"
            " 1 file changed, 1 insertion(+), 1 deletion(-)\n")
        (self.tmp / "state" / "logs" / "alpha-backend.log").write_text(
            "INFO: up\nTraceback (most recent call last):\n  File \"m.py\", line 2\nKeyError: 'x'\n")

    def run_tool(self, *extra):
        out = io.StringIO()
        html_path = self.tmp / "out.html"
        with redirect_stdout(out):
            act.main(["--since", "2026-11-23T00:00:00+00:00", "--until", "2026-11-23T12:00:00+00:00",
                      "--giq", "", "--user", "no-such-user-xyz", "--html", str(html_path), *extra])
        return out.getvalue(), html_path.read_text()

    def full(self):
        (self.tmp / "egress.txt").write_text(
            "2026-11-23T10:00:00+00:00 host kernel: benchwrap-egress-drop: IN= OUT=eth0 SRC=10.0.0.2 DST=203.0.113.53 "
            "LEN=60 PROTO=UDP SPT=40000 DPT=53 LEN=40 UID=1003\n"
            "2026-11-23T10:00:01+00:00 host kernel: benchwrap-egress-drop: IN= OUT=eth0 SRC=10.0.0.2 DST=203.0.113.53 "
            "LEN=60 PROTO=UDP SPT=40001 DPT=53 LEN=40 UID=1003\n"
            "2026-11-24T10:00:00+00:00 host kernel: benchwrap-egress-drop: IN= OUT=lo DST=127.0.0.1 PROTO=TCP DPT=22\n")
        return self.run_tool("--egress-file", str(self.tmp / "egress.txt"),
                             "--caddy-log", str(self.tmp / "access.jsonl"),
                             "--journal-file", str(self.tmp / "journal.txt"),
                             "--reporter-file", str(self.tmp / "missing-reporter.txt"),
                             "--nft-file", str(self.tmp / "missing-nft.txt"), "--state", str(self.tmp / "state"))

    def test_truncation(self):
        self.assertEqual(act.trunc_ip("192.0.2.10"), "192.0.2.0/24")
        self.assertEqual(act.trunc_ip("2001:db8:1:2::5"), "2001:db8:1::/48")
        self.assertEqual(act.trunc_ip("::ffff:198.51.100.7"), "198.51.100.0/24")
        self.assertEqual(act.trunc_ip("garbage"), "?")

    def test_grouping_and_bots(self):
        src = act.Sources()
        reqs = act.read_caddy([self.tmp / "access.jsonl"], T0 - 10, T0 + 5000, src)
        people, bots = act.group_people(reqs)
        self.assertEqual(len(people), 2)  # Alice (two networks, two devices, one client id) and the phone
        alice = max(people, key=len)
        self.assertEqual({r["ip"] for r in alice}, {"192.0.2.10", "198.51.100.7"})
        why = {rs[0]["ip"]: w for w, rs in bots}
        self.assertIn("Skype", why["203.0.113.20"])
        self.assertEqual(why["203.0.113.30"], "empty user agent")
        self.assertIn("client hints", why["203.0.113.40"])
        self.assertIn("page only", why["203.0.113.50"])
        self.assertEqual(why["198.51.100.99"], "only outside /benchwrap/")
        self.assertEqual(act.device(PHONE), "phone")
        self.assertEqual(act.device(FIREFOX), "desktop")

    def test_other_apps_left_out(self):
        """Another app behind the same proxy (--skip-path) is not benchwrap's: counted apart, nowhere else."""
        log = self.tmp / "with-game.jsonl"
        log.write_text("\n".join(CADDY + [caddy(30, "192.0.2.77", "GET", "/benchwrap/game/"),
                                          caddy(31, "192.0.2.77", "GET", "/benchwrap/game/api/rooms")]))
        src = act.Sources()
        reqs = act.read_caddy([log], T0 - 10, T0 + 5000, src, ("/benchwrap/game",))
        self.assertFalse(any(r["path"].startswith("/benchwrap/game") for r in reqs))
        self.assertEqual(len(reqs), len(act.read_caddy([self.tmp / "access.jsonl"], T0 - 10, T0 + 5000, act.Sources())))
        self.assertIn("2 of game left out", src["caddy access log"])
        self.assertEqual(len(act.read_caddy([log], T0 - 10, T0 + 5000, act.Sources())), len(reqs) + 2)  # not skipped

    def test_report(self):
        text, page = self.full()
        self.assertIn("people: 2", text)
        self.assertIn("Alice", text)
        self.assertIn("resumed 1, fresh 1", text)  # copies
        self.assertIn("idle 1", text)
        self.assertIn("set 1", text)  # from the request logs, not counted twice from the caddy log
        self.assertIn("notes 1", text)  # from the caddy log, before the request log started
        self.assertIn("the caddy log before them (1 entries", text)
        self.assertIn("Add a capability for streaming", text)
        self.assertIn("not on the public demo", text)
        self.assertIn("IllegalArgumentException", text)
        self.assertIn("RuntimeError: boom", text)
        self.assertIn("KeyError", text)
        self.assertIn("rate limited (429): 1", text)
        self.assertIn("PROPFIND /.env", text)
        self.assertIn("egress drops logged in the period (rate-limited): 2", text)  # the third is after the period
        self.assertRegex(text, r"203\.0\.113\.53\s+UDP\s+53\s+eth0\s+2")
        self.assertIn("Set name of LF", text)
        self.assertIn("2001:db8:1::/48", page)
        for ip in FULL_IPS:  # never a full address, in the text or the page
            self.assertNotIn(ip, page)
            self.assertNotIn(ip, text)
        self.assertNotIn("<script", page)
        self.assertIn("prefers-color-scheme:dark", page)

    def test_missing_sources(self):
        text, page = self.run_tool("--caddy-log", str(self.tmp / "nope.log"),
                                   "--journal-file", str(self.tmp / "nope.txt"),
                                   "--reporter-file", str(self.tmp / "nope2.txt"),
                                   "--nft-file", str(self.tmp / "nope3.txt"), "--state", str(self.tmp / "nostate"),
                                   "--egress-file", str(self.tmp / "nope4.txt"))
        for name in ("caddy access log", "lobby journal", "lobby state", "nftables counter", "reporter journal",
                     "egress drop log"):
            self.assertRegex(text, rf"{name}: not available")
        self.assertIn("people: 0", text)
        self.assertIn("<h2>Visitors</h2>", page)


if __name__ == "__main__":
    unittest.main()
