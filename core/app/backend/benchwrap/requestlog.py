# SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
#
# SPDX-License-Identifier: Apache-2.0

"""A compact request log: what changed the model and what the assistant was asked, as evidence after the fact.

One JSON line per request to a mutating route (POST/PUT/PATCH/DELETE, except the heartbeats: cursor, presence, lock)
and per assistant call (/api/agent/..., except the GET of /api/agent that an open tab polls): time, method, path,
status, duration (a refusal with its reason), the anonymous client id (X-Client-Id) and the user's display name (X-User). No IP addresses (the
reverse proxy has them) and no bodies, except for the assistant: the user's request text cut to REQUEST_MAX
characters, the plan's step ops and kinds (not the plan), the answer's kind, and the guard's refusals (the plan checks'
problems, control sequences made inert by agent._defuse, the public guard's or a route's refusal with its reason).

Where: $BENCHWRAP_REQUEST_LOG_DIR/requests-<UTC date>.jsonl (the lobby gives each instance one and deletes the files
after its log retention); without it, nothing is written.
"""

from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import threading
import time
from typing import Any
import urllib.parse

from . import agent

REQUEST_MAX = 300
QUIET = ("/api/cursor", "/api/presence", "/api/lock", "/api/unlock")
_lock = threading.Lock()


def log_dir() -> Path | None:
    d = os.environ.get("BENCHWRAP_REQUEST_LOG_DIR")
    return Path(d) if d else None


def wanted(method: str, path: str) -> bool:
    if path.startswith("/api/agent/"):
        return True
    return method in ("POST", "PUT", "PATCH", "DELETE") and path.startswith("/api/") and not path.startswith(QUIET)


def write(entry: dict) -> None:
    d = log_dir()
    if d is None:
        return
    line = json.dumps(entry, ensure_ascii=False) + "\n"
    try:
        with _lock:
            d.mkdir(parents=True, exist_ok=True)
            with open(d / f"requests-{datetime.now(timezone.utc):%Y-%m-%d}.jsonl", "a", encoding="utf-8") as f:
                f.write(line)
    except OSError as e:
        print("request log:", e)


def _cut(text: Any, n: int = REQUEST_MAX) -> str:
    t = str(text or "")
    return t if len(t) <= n else t[:n] + "…"


def assistant_fields(req: Any, res: Any, status: int) -> dict:
    """From an assistant call's request and response JSON: the request text, the plan's step ops/kinds, refusals."""
    out: dict[str, Any] = {}
    req = req if isinstance(req, dict) else {}
    res = res if isinstance(res, dict) else {}
    text = req.get("message") if "message" in req else req.get("request") or req.get("goal")
    if text:
        out["request"] = _cut(text)
        if agent._defuse(str(text)) != str(text):
            out.setdefault("guard", []).append("control sequences in the request made inert")
    if req.get("workflow"):
        out["workflow"] = str(req["workflow"])[:40]
    if req.get("preset"):
        out["preset"] = str(req["preset"])[:80]
    steps = (res.get("plan") or {}).get("steps") if isinstance(res.get("plan"), dict) else None
    if steps is None and isinstance(req.get("steps"), list):
        steps = req["steps"]  # apply / verify: the approved plan's steps
    if isinstance(steps, list):
        out["steps"] = [":".join(str(s.get(k)) for k in ("op", "kind", "relation") if s.get(k))
                        for s in steps[:60] if isinstance(s, dict)]
    if res.get("kind"):
        out["kind"] = res["kind"]
    problems = [p for t in res.get("trace") or [] if isinstance(t, dict) for p in t.get("plan_problems") or []]
    if problems:
        out.setdefault("guard", []).append(f"plan checks refused {len(problems)}: " + _cut("; ".join(problems), 300))
    if res.get("error"):
        out["error"] = _cut(res["error"])
    if status >= 400:
        out.setdefault("guard", []).append(f"refused {status}: " + _cut(res.get("detail") or res.get("error"), 300))
    if isinstance(res.get("done"), bool):
        out["done"] = res["done"]
    return out


class RequestLog:
    """Pure ASGI (the event stream passes untouched). Reads the body only of assistant calls (handing it on unchanged)
    and keeps their response body to pick the plan's ops from it."""

    def __init__(self, inner):
        self.inner = inner

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or log_dir() is None or not wanted(scope["method"], scope["path"]):
            return await self.inner(scope, receive, send)
        t0 = time.monotonic()
        path, method = scope["path"], scope["method"]
        is_agent = path.startswith("/api/agent/")
        headers = dict(scope.get("headers") or [])
        status = 0
        req_chunks: list[bytes] = []
        res_chunks: list[bytes] = []

        async def recv():
            m = await receive()
            if is_agent and m["type"] == "http.request" and sum(map(len, req_chunks)) < 256 * 1024:
                req_chunks.append(m.get("body", b""))
            return m

        async def snd(m):
            nonlocal status
            if m["type"] == "http.response.start":
                status = m["status"]
            elif (is_agent or status >= 400) and m["type"] == "http.response.body" \
                    and sum(map(len, res_chunks)) < 4 * 1024 * 1024:
                res_chunks.append(m.get("body", b""))
            await send(m)

        try:
            await self.inner(scope, recv, snd)
        finally:
            user = headers.get(b"x-user", b"").decode("latin-1")
            entry: dict[str, Any] = {
                "t": datetime.now(timezone.utc).isoformat(timespec="milliseconds"), "method": method, "path": path,
                "status": status or 500, "ms": round((time.monotonic() - t0) * 1000),
                "client": headers.get(b"x-client-id", b"").decode("latin-1")[:64] or None,
                "user": urllib.parse.unquote(user)[:80] if user else None}
            if is_agent:
                try:
                    entry.update(assistant_fields(_json(req_chunks), _json(res_chunks), status or 500))
                except Exception as e:  # noqa: BLE001 - the log never breaks a request
                    entry["logError"] = str(e)[:200]
            elif status >= 400:  # a refusal (the public guard's, a route's): its reason
                res = _json(res_chunks)
                entry["refused"] = _cut(res.get("detail") if isinstance(res, dict) else res, 300)
            write(entry)


def _json(chunks: list[bytes]) -> Any:
    try:
        return json.loads(b"".join(chunks) or b"null")
    except ValueError:
        return None
