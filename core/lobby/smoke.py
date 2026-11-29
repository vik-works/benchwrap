#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
#
# SPDX-License-Identifier: Apache-2.0

"""End-to-end smoke test of the lobby: starts its own lobby (tight limits, short idle time) on a given catalog and
drives it through join, proxy, SSE, users, limits, the kill switch, the idle reaper and crash cleanup.

  cd core/lobby && uv run python smoke.py --catalog <catalog.toml> --state <empty dir> [--model ife] [--other sysml-demo]

<catalog> needs a working model (--model); --other (any second model) is used for the capacity check only (it is
never started). The test adds a model with a missing source to a copy of the catalog for the error path. It starts at
most one puppet at a time. Uses lobby port 8790 by default (--port) and the configured instance port ranges.
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import queue
import signal
import subprocess
import sys
import threading
import time

import httpx

HERE = Path(__file__).resolve().parent
FAILS: list[str] = []


def check(cond: bool, what: str, detail: object = "") -> bool:
    print(f"{'ok  ' if cond else 'FAIL'} {what}" + (f"  [{detail}]" if detail != "" else ""), flush=True)
    if not cond:
        FAILS.append(what)
    return cond


class Lobby:
    def __init__(self, args, catalog: Path):
        self.args = args
        self.env = {**os.environ, "BENCHWRAP_CATALOG": str(catalog), "BENCHWRAP_STATE": str(args.state),
                    "BENCHWRAP_LOBBY_PORT": str(args.port), "BENCHWRAP_IDLE": "25s", "BENCHWRAP_MAX_INSTANCES": "1",
                    "BENCHWRAP_MAX_USERS": "2", "BENCHWRAP_SSE_PER_IP": "3", "BENCHWRAP_RL_SPAWN_IP": "3/10m"}
        self.proc: subprocess.Popen | None = None
        self.log = open(Path(args.state) / "smoke-lobby.log", "ab")

    def start(self) -> None:
        self.proc = subprocess.Popen([sys.executable, "-m", "benchwrap_lobby"], cwd=HERE, env=self.env,
                                     stdout=self.log, stderr=subprocess.STDOUT)
        for _ in range(120):
            try:
                if httpx.get(f"{self.url}/lobby/api/health", timeout=1).status_code == 200:
                    return
            except httpx.HTTPError:
                pass
            if self.proc.poll() is not None:
                raise SystemExit(f"lobby exited ({self.proc.returncode}); see {self.log.name}")
            time.sleep(0.5)
        raise SystemExit("lobby did not come up")

    def stop(self, sig=signal.SIGTERM) -> None:
        if self.proc and self.proc.poll() is None:
            self.proc.send_signal(sig)
            self.proc.wait(30)

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.args.port}"

    def demo(self, cmd: str) -> str:
        return subprocess.run([str(HERE / "benchwrap-demo"), cmd], env={**self.env}, capture_output=True,
                              text=True).stdout


def wait_state(c: httpx.Client, mid: str, want: set[str], timeout: float) -> dict:
    end = time.monotonic() + timeout
    d: dict = {}
    while time.monotonic() < end:
        d = c.get(f"/lobby/api/models/{mid}").json()
        if d.get("state") in want:
            return d
        time.sleep(1)
    return d


def containers() -> list[str]:
    out = subprocess.run(["podman", "ps", "-a", "--filter", "label=benchwrap.lobby=1", "--format", "{{.Names}}"],
                         capture_output=True, text=True).stdout
    return out.split()


def sse(url: str, client: str, out: queue.Queue, stop: threading.Event, status: list) -> None:
    with httpx.Client(timeout=httpx.Timeout(5, read=30)) as h:
        with h.stream("GET", url, params={"client": client}, headers={"X-Client-Id": client}) as r:
            status.append(r.status_code)
            if r.status_code != 200:
                return
            try:
                for line in r.iter_lines():
                    if stop.is_set():
                        return
                    if line.startswith("data: "):
                        out.put((time.monotonic(), line[6:]))
            except httpx.HTTPError:  # the stream was cut (instance stopped)
                pass


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--catalog", required=True, type=Path)
    ap.add_argument("--state", required=True, type=Path)
    ap.add_argument("--model", default="ife")
    ap.add_argument("--other", default="sysml-demo")
    ap.add_argument("--port", type=int, default=8790)
    args = ap.parse_args()
    args.state.mkdir(parents=True, exist_ok=True)
    catalog = args.state / "smoke-catalog.toml"
    catalog.write_text(args.catalog.read_text() + '\n[[model]]\nid = "smoke-broken"\ntitle = "missing source"\n'
                       'source = "/nonexistent/benchwrap-smoke"\nmodel = "/x/x.aird"\n')
    mid = args.model
    lobby = Lobby(args, catalog)
    lobby.demo("on")
    lobby.start()
    c = httpx.Client(base_url=lobby.url, timeout=30)
    try:
        # --- list
        d = c.get("/lobby/api/models").json()
        ids = [m["id"] for m in d["models"]]
        check(d["enabled"] and mid in ids and "smoke-broken" in ids, "list", ids)
        check(d["capacity"] == {"running": 0, "max": 1}, "capacity reported", d["capacity"])
        check(c.get("/").status_code == 200 and c.get(f"/m/{mid}/").status_code == 200, "SPA at / and /m/<id>/")

        # --- startup error
        r = c.post("/lobby/api/models/smoke-broken/join")
        e = wait_state(c, "smoke-broken", {"error"}, 20)
        check(r.status_code == 202 and e.get("state") == "error" and "missing" in e.get("error", ""),
              "missing source -> state error", e.get("error"))

        # --- join: starting (twice, one start) -> running
        t0 = time.monotonic()
        r1, r2 = c.post(f"/lobby/api/models/{mid}/join"), c.post(f"/lobby/api/models/{mid}/join")
        check(r1.status_code == 202 and r1.json() == {"state": "starting", "path": f"m/{mid}/"} and r2.status_code == 202,
              "join -> 202 starting (both)")
        check(c.get(f"/m/{mid}/api/status").json().get("state") == "starting", "proxy 503 while starting")
        d = wait_state(c, mid, {"running", "error"}, 300)
        check(d.get("state") == "running", f"running after {time.monotonic() - t0:.0f}s", d.get("error", ""))
        check(containers().count(f"bw-{mid}") == 1, "one container for concurrent joins", containers())
        r = c.post(f"/lobby/api/models/{mid}/join")
        check(r.status_code == 200 and r.json()["state"] == "running", "join -> 200 running")

        # --- proxy
        st = c.get(f"/m/{mid}/api/status").json()
        check(st.get("ok") is True, "proxied /api/status", st.get("tool"))
        tree = c.get(f"/m/{mid}/api/tree").json()
        check(len(tree.get("items", [])) > 0, "proxied /api/tree", tree.get("total"))
        diags = [x for x in c.get(f"/m/{mid}/api/diagrams").json() if x.get("diagram", True)]
        r = c.get(f"/m/{mid}/api/diagram/{diags[0]['uid']}/svg") if diags else None
        check(r is not None and r.status_code == 200 and "svg" in r.headers.get("content-type", "")
              and b"<svg" in r.content[:500], "proxied SVG", f"{len(r.content) if r else 0} bytes")
        if args.other:
            check(c.get(f"/m/{args.other}/api/status").status_code == 503, "other model not running -> 503")
        check(c.get("/m/nope/api/status").status_code == 404, "unknown model -> 404")

        # --- SSE streams through, unbuffered; X-Forwarded-Email (trusted peer) beats X-User
        events: queue.Queue = queue.Queue()
        stop = threading.Event()
        status: list = []
        threading.Thread(target=sse, args=(f"{lobby.url}/m/{mid}/api/events", "tabA", events, stop, status),
                         daemon=True).start()
        first = events.get(timeout=10)
        check(status == [200] and '"presence"' in first[1], "SSE stream opens")
        while not events.empty():
            events.get()
        t = time.monotonic()
        c.post(f"/m/{mid}/api/presence", json={"diagram": None},
               headers={"X-Client-Id": "tabA", "X-User": "spoofed", "X-Forwarded-Email": "smoke@example.org"})
        got = None
        while time.monotonic() - t < 5:
            try:
                ts, data = events.get(timeout=5)
            except queue.Empty:
                break
            if "smoke@example.org" in data or "spoofed" in data:
                got = (ts - t, data)
                break
        check(got is not None and "smoke@example.org" in got[1] and "spoofed" not in got[1],
              "SSE event arrives through the proxy, user = forwarded email", f"{got[0] * 1000:.0f} ms" if got else "")

        # --- users
        c.post(f"/m/{mid}/api/presence", json={}, headers={"X-Client-Id": "tabB", "X-User": "Guest%20B"})
        d = c.get(f"/lobby/api/models/{mid}").json()
        check(d["users"] == 2, "two client ids -> users=2", d["users"])
        r = c.post(f"/lobby/api/models/{mid}/join", headers={"X-Client-Id": "tabC"})
        check(r.status_code == 503 and r.json() == {"error": "full"}, "third user -> 503 full")
        r = c.post(f"/lobby/api/models/{mid}/join", headers={"X-Client-Id": "tabA"})
        check(r.status_code == 200, "present user may rejoin when full")
        if args.other:
            r = c.post(f"/lobby/api/models/{args.other}/join")
            check(r.status_code == 503 and r.json() == {"error": "capacity"}, "second instance -> 503 capacity")

        # --- SSE per IP cap (3): tabA holds one
        more = [threading.Event() for _ in range(3)]
        sts: list[list] = [[] for _ in range(3)]
        for i in range(3):
            threading.Thread(target=sse, args=(f"{lobby.url}/m/{mid}/api/events", f"x{i}", queue.Queue(), more[i],
                                               sts[i]), daemon=True).start()
            time.sleep(0.5)
        codes = sorted(s[0] for s in sts if s)
        check(codes == [200, 200, 429], "SSE streams per IP capped", codes)
        stop.set()
        for e in more:
            e.set()

        # --- body limit
        r = c.post(f"/m/{mid}/api/presence", content=b"x" * (3 * 1024 * 1024),
                   headers={"X-Client-Id": "tabA", "content-type": "application/json"})
        check(r.status_code == 413, "3 MB body -> 413", r.status_code)

        # --- general rate limit (burst 120, 30/s)
        with httpx.Client(base_url=lobby.url, timeout=10) as h:
            codes = [h.get("/lobby/api/health") for _ in range(200)]
        n429 = [r for r in codes if r.status_code == 429]
        check(len(n429) > 0 and n429[0].headers.get("retry-after"), "burst -> 429 with Retry-After",
              f"{len(n429)} of 200")
        time.sleep(5)

        # --- kill switch (an open event stream must end when the instance stops)
        held = threading.Thread(target=sse, args=(f"{lobby.url}/m/{mid}/api/events", "tabZ", queue.Queue(),
                                                  threading.Event(), []), daemon=True)
        held.start()
        time.sleep(1)
        out = lobby.demo("off")
        check("demo: off" in out, "benchwrap-demo off", out.splitlines()[0] if out else "")
        d = c.get("/lobby/api/models").json()
        check(d["enabled"] is False, "list says enabled:false")
        r = c.post(f"/lobby/api/models/{mid}/join")
        check(r.status_code == 503 and r.json()["error"] == "disabled", "join -> 503 disabled")
        r = c.get(f"/m/{mid}/api/status")
        check(r.status_code == 503 and r.json()["error"] == "disabled", "proxy -> 503 disabled")
        d = wait_state(c, mid, {"stopped"}, 30)
        check(d.get("state") == "stopped" and f"bw-{mid}" not in containers(), "off stops the instance")
        check(not (args.state / "instances" / mid).exists(), "working copy deleted")
        held.join(10)
        check(not held.is_alive(), "open event stream closed by the stop")
        out = lobby.demo("on")
        check("demo: on" in out and c.get("/lobby/api/models").json()["enabled"], "benchwrap-demo on")

        # --- idle reaper (25 s)
        c.post(f"/lobby/api/models/{mid}/join")
        d = wait_state(c, mid, {"running", "error"}, 300)
        check(d.get("state") == "running", "restarted after on")
        t = time.monotonic()
        d = wait_state(c, mid, {"stopped"}, 60)
        check(d.get("state") == "stopped" and f"bw-{mid}" not in containers(),
              f"idle reaper stopped it after {time.monotonic() - t:.0f}s")

        # --- spawn rate (3 per 10 min per IP: broken, start, restart)
        r = c.post(f"/lobby/api/models/{mid}/join")
        check(r.status_code == 429 and r.headers.get("retry-after"), "4th spawn -> 429", r.headers.get("retry-after"))

        # --- crash cleanup: lobby SIGKILLed with an instance running, then restarted
        lobby.stop()
        lobby.start()
        c.post(f"/lobby/api/models/{mid}/join")
        d = wait_state(c, mid, {"running", "error"}, 300)
        check(d.get("state") == "running", "running again after lobby restart")
        lobby.stop(signal.SIGKILL)
        time.sleep(2)
        check(f"bw-{mid}" in containers(), "container survives a SIGKILLed lobby (as expected)")
        pid = json.loads((args.state / "run" / f"{mid}.json").read_text())["pid"]
        lobby.start()
        check(not Path(f"/proc/{pid}").exists(), "its backend process is gone", pid)
        check(f"bw-{mid}" not in containers(), "restarted lobby removed the leftover container")
        check(not any((args.state / "run").iterdir()) and not any((args.state / "instances").iterdir()),
              "no leftover pid records or working copies")
    finally:
        lobby.stop()
        check(not [n for n in containers() if n.startswith("bw-")], "no lobby containers after shutdown", containers())
    print(f"\n{len(FAILS)} failure(s)" + (": " + ", ".join(FAILS) if FAILS else ""))
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
