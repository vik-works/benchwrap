# SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
#
# SPDX-License-Identifier: Apache-2.0

"""The lobby app. Prefix-agnostic: it serves at its root (a reverse proxy in front strips e.g. /benchwrap).

  GET  /, /m/<id>/...                  the SPA (BENCHWRAP_DIST), its files at /<file> and /m/<id>/<file>
  GET  /lobby/api/models[/<id>]        catalog + instance state, users, capacity, on/off
  POST /lobby/api/models/<id>/join     start it if stopped: 202 starting / 200 running / 503 / 429 / 409;
                                       ?fresh=1: from a fresh copy (else a stopped instance's kept work is resumed)
  POST /lobby/api/models/<id>/keepalive "I'm still here": activity for the idle reaper
                                       (a model's entry has "shared" when its session shares the model it made:
                                       instances.Manager.shared; "download" when that model can be downloaded;
                                       "importers": the card's "New model from …" actions)
  GET  /lobby/api/models/<id>/download the shared model's project as a zip (catalog download = true; running, or
                                       stopped with its work kept)
  GET  /lobby/api/me                   {"user": X-Forwarded-Email from the trusted proxy, or null}
  GET  /lobby/api/legal                the catalog's [legal] (operator, notices) and the facts the Legal section states
  *    /m/<id>/api/<rest>              streamed reverse proxy to that instance's backend /api/<rest>
"""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
import logging
import mimetypes
import os
import re
from pathlib import Path
import tempfile
import time
import urllib.parse

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response, StreamingResponse
from starlette.background import BackgroundTask

from . import download as zipper
from .config import ID_RE, Settings, load_settings
from .instances import ACTIVE, BACKGROUND, ERROR, FRESH, RESUMED, RUNNING, STOPPED, Instance, Manager
from .limits import Buckets, retry_after

log = logging.getLogger("benchwrap.lobby")

HOP = {"connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "te", "trailer", "trailers",
       "transfer-encoding", "upgrade", "host"}


def client_ip(s: Settings, scope: dict, headers) -> str:
    """The peer, or, when the peer is a trusted proxy, the right-most X-Forwarded-For hop that is not trusted."""
    peer = (scope.get("client") or ("", 0))[0]
    if not s.is_trusted(peer):
        return peer
    hops = [h.strip() for h in ",".join(headers.getlist("x-forwarded-for")).split(",") if h.strip()]
    for h in reversed(hops):
        if not s.is_trusted(h):
            return h
    return hops[0] if hops else peer


def forwarded_email(s: Settings, request: Request) -> str | None:
    peer = request.client.host if request.client else None
    return (request.headers.get("x-forwarded-email") or None) if s.is_trusted(peer) else None


def deny(status: int, body: dict, wait: float | None = None) -> JSONResponse:
    return JSONResponse(body, status_code=status, headers={"Retry-After": retry_after(wait)} if wait else None)


# live pointer and presence heartbeats (a client sends cursors at ~10/s): only the general rate applies to them
LIVE = ("/api/cursor", "/api/presence")
# calls into the assistant's language model: their own, much smaller budget
AGENT = ("/api/agent/plan", "/api/agent/apply", "/api/agent/verify")

# an importer job with a file: POST /m/<id>/api/importers/<importer>/jobs (the body is the file)
UPLOAD = re.compile(r"/m/[a-z0-9][a-z0-9-]{0,39}/api/importers/[A-Za-z0-9_.-]{1,80}/jobs")

DISABLED = {"error": "disabled", "message": "The demo is switched off for now. Please come back later."}


class Limits:
    """Pure ASGI middleware (no buffering, so SSE streams pass): per-IP request rates, request body size."""

    def __init__(self, app, settings: Settings):
        self.app, self.s = app, settings
        self.general = Buckets(settings.rl_general)
        self.write = Buckets(settings.rl_write)
        self.agent = Buckets(settings.rl_agent)

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        from starlette.datastructures import Headers
        headers = Headers(scope=scope)
        ip = client_ip(self.s, scope, headers)
        scope.setdefault("state", {})["ip"] = ip
        wait = self.general.take(ip)
        if not wait and scope["method"] in ("POST", "PUT", "PATCH", "DELETE") and not scope["path"].endswith(LIVE):
            wait = self.write.take(ip)
        if not wait and scope["method"] == "POST" and scope["path"].endswith(AGENT):
            wait = self.agent.take(ip)
        if wait:
            return await deny(429, {"error": "rate limited"}, wait)(scope, receive, send)
        try:
            length = int(headers.get("content-length") or 0)
        except ValueError:
            length = 0
        # an importer's file (a specification PDF) is the one body allowed to be big: its own, configurable cap
        upload = scope["method"] == "POST" and bool(UPLOAD.fullmatch(scope["path"]))
        limit = self.s.upload_limit if upload else self.s.body_limit
        if length > limit:
            mb = f" (at most {limit / 1048576:.0f} MB)" if upload else ""
            return await deny(413, {"error": f"request body too large{mb}", "limit": limit})(scope, receive, send)

        seen = 0

        async def limited():
            nonlocal seen
            msg = await receive()
            if msg["type"] == "http.request":
                seen += len(msg.get("body", b""))
                if seen > limit:
                    raise ValueError("request body too large")
            return msg

        return await self.app(scope, limited, send)


def create_app(settings: Settings | None = None) -> FastAPI:
    s = settings or load_settings()
    mgr = Manager(s)
    spawn_ip = Buckets(s.rl_spawn_ip)
    spawn_global = Buckets(s.rl_spawn_global)
    sse_open: dict[str, int] = {}
    zipping = asyncio.Semaphore(1)  # one download is zipped at a time (CPU and disk)
    proxy = httpx.AsyncClient(timeout=httpx.Timeout(10, read=310),
                              limits=httpx.Limits(max_connections=2000, max_keepalive_connections=100))

    @asynccontextmanager
    async def lifespan(_app):
        await mgr.startup()
        log.info("lobby up: catalog %s (%s), state %s, %s", s.catalog, ", ".join(mgr.catalog.models), s.state,
                 "enabled" if mgr.enabled() else "DISABLED (benchwrap-demo on)")
        yield
        await mgr.shutdown()
        await proxy.aclose()

    app = FastAPI(title="benchwrap lobby", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.manager = mgr
    app.add_middleware(Limits, settings=s)

    def ip_of(request: Request) -> str:
        return request.scope.get("state", {}).get("ip") or (request.client.host if request.client else "?")

    def inst_or_404(mid: str) -> Instance | None:
        mgr.refresh_catalog()
        inst = mgr.instances.get(mid)
        return inst if inst and inst in mgr.visible() else None

    # ------------------------------------------------------------ lobby API

    @app.get("/lobby/api/models")
    async def models(show: str = ""):
        mgr.refresh_catalog()
        ids = {x for x in show.split(",") if x}  # unlisted entries the page was linked to (?show=<id>)
        return {"enabled": mgr.enabled(), "capacity": {"running": mgr.running_count(), "max": s.max_instances},
                "models": [mgr.describe(i) for i in mgr.listed(ids)]}

    @app.get("/lobby/api/models/{mid}")
    async def model(mid: str):
        inst = inst_or_404(mid)
        if not inst:
            return deny(404, {"error": "unknown model"})
        return mgr.describe(inst)

    @app.post("/lobby/api/models/{mid}/keepalive")
    async def keepalive(mid: str, request: Request):
        inst = inst_or_404(mid)
        if not inst:
            return deny(404, {"error": "unknown model"})
        if inst.state != RUNNING:
            return deny(409, {"state": inst.state})
        inst.touch(request.headers.get("x-client-id"))
        return mgr.describe(inst)

    @app.post("/lobby/api/models/{mid}/join")
    async def join(mid: str, request: Request):
        inst = inst_or_404(mid)
        if not inst:
            return deny(404, {"error": "unknown model"})
        ip, email = ip_of(request), forwarded_email(s, request)
        client = request.headers.get("x-client-id")
        fresh = request.query_params.get("fresh", "") in ("1", "true", "yes")
        path = f"m/{mid}/"
        who = f"id={mid} ip={ip} email={email or '-'}{' fresh' if fresh else ''}"
        if not mgr.enabled():
            log.info("join %s refused: disabled", who)
            return deny(503, DISABLED)
        if inst.state == RUNNING and fresh:
            # a fresh copy replaces the running one: only when nobody else is in it
            others = inst.users(s.user_window) - (1 if inst.has_user(client, s.user_window) else 0)
            if others > 0:
                log.info("join %s refused: in use", who)
                return deny(409, {"error": "in use", "users": others})
            log.info("join %s -> restarting from a fresh copy", who)
            inst.start_after_stop = True
            inst.fresh_next = True
            asyncio.create_task(mgr.stop(inst, "fresh copy requested", keep=False))
            return JSONResponse({"state": "starting", "path": path, "copy": FRESH}, status_code=202)
        if inst.state == RUNNING:
            if inst.users(s.user_window) >= s.max_users and not inst.has_user(client, s.user_window):
                log.info("join %s refused: full", who)
                return deny(503, {"error": "full"})
            inst.touch(client)
            log.info("join %s -> running", who)
            return {"state": RUNNING, "path": path}
        if inst.state in (STOPPED, ERROR):  # this join would spawn
            if mgr.running_count() >= s.max_instances:
                log.info("join %s refused: capacity", who)
                return deny(503, {"error": "capacity"})
            wait = spawn_ip.peek(ip) or spawn_global.peek("*")
            if wait:
                log.info("join %s refused: spawn rate", who)
                return deny(429, {"error": "rate limited"}, wait)
            spawn_ip.take(ip)
            spawn_global.take("*")
            log.info("join %s -> spawning", who)
        else:
            log.info("join %s -> %s", who, inst.state)
        copy = RESUMED if not fresh and mgr.kept(inst) else FRESH
        mgr.join(inst, fresh=fresh)
        inst.touch(client)
        return JSONResponse({"state": "starting", "path": path, "copy": copy}, status_code=202)

    @app.get("/lobby/api/models/{mid}/download")
    async def download(mid: str, request: Request):
        """The model a session shares on its card, as a zip of its project (the backend's "Download model": same
        files, same name), from the instance's work directory: while it runs (saved first) and while it is stopped
        with its work kept. Only with the catalog's download = true, and only a shared model (sharing is the opt-in)."""
        inst = inst_or_404(mid)
        if not inst:
            return deny(404, {"error": "unknown model"})
        if not inst.model.download:
            return deny(403, {"error": "downloads are not offered for this model"})
        if not mgr.enabled():
            return deny(503, DISABLED)
        if inst.state != RUNNING and not mgr.kept(inst):
            return deny(409 if inst.state in ACTIVE else 404, {"error": "no model to download", "state": inst.state})
        found = mgr.shared_project(inst)
        if not found:
            return deny(404, {"error": "this session shares no model"})
        project, top, handle = found
        log.info("download id=%s ip=%s project=%s", mid, ip_of(request), project.name)
        try:
            await asyncio.wait_for(zipping.acquire(), 60)
        except (asyncio.TimeoutError, TimeoutError):
            return deny(429, {"error": "another download is being prepared; try again"}, 10)
        try:
            await mgr.save_for_download(inst, handle)
            fd, tmp = tempfile.mkstemp(prefix="benchwrap-lobby-download-", suffix=".zip")
            os.close(fd)
            try:
                info = await asyncio.to_thread(zipper.write_zip, project, Path(tmp), top, s.download_max)
            except zipper.TooLarge as e:
                os.unlink(tmp)
                return deny(413, {"error": str(e)})
            except OSError as e:  # the work went away meanwhile (a fresh start)
                os.unlink(tmp)
                log.warning("download id=%s failed: %s", mid, e)
                return deny(409, {"error": "the model changed while it was being packed; try again"})
        finally:
            zipping.release()
        safe = re.sub(r"[^A-Za-z0-9_.-]+", "_", top) or "model"
        return FileResponse(tmp, media_type="application/zip", filename=f"{safe}.zip",
                            headers={"X-Files": str(info["files"]), "Cache-Control": "no-store"},
                            background=BackgroundTask(os.unlink, tmp))

    @app.get("/lobby/api/me")
    async def me(request: Request):
        return {"user": forwarded_email(s, request)}

    @app.get("/lobby/api/legal")
    async def legal():
        """The web UI's Legal section: the catalog's [legal] entries (only those set) and the facts of this deployment
        that its plain-language summary states (reset after idle, the tools, whether the assistant is offered)."""
        mgr.refresh_catalog()
        cat = mgr.catalog
        envs = [cat.backend_env] + [m.env for m in cat.models.values()]
        assistant = any(e.get("BENCHWRAP_PUBLIC_AGENT", "").strip().lower() in ("1", "true", "yes", "on") for e in envs)
        label = next((e["AGENT_LABEL"] for e in reversed(envs) if e.get("AGENT_LABEL")), "")
        return {**cat.legal, "idle_minutes": round(s.idle / 60) if s.idle else None,
                "retain_hours": round(s.retain / 3600, 1) if s.retain else None,
                "tools": sorted({m.tool for m in cat.models.values()}),
                "assistant": {"offered": assistant, "label": label if assistant else ""}}

    @app.get("/lobby/api/health")
    async def health():
        return {"ok": True}

    @app.api_route("/lobby/{rest:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
    async def lobby_404(rest: str):
        return deny(404, {"error": "not found"})

    # ------------------------------------------------------------ proxy to an instance's backend

    async def until_disconnect(request: Request, aw):
        """aw's result, or None when the client disconnects first (aw is cancelled: httpx closes its connection)."""
        task = asyncio.ensure_future(aw)
        try:
            while True:
                done, _ = await asyncio.wait({task}, timeout=0.3)
                if done:
                    return task.result()
                if await request.is_disconnected():
                    task.cancel()
                    try:
                        await task
                    except (asyncio.CancelledError, Exception):  # noqa: BLE001 - gone either way
                        pass
                    return None
        finally:
            if not task.done():
                task.cancel()

    @app.api_route("/m/{mid}/api/{rest:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"])
    async def to_backend(mid: str, rest: str, request: Request):
        if not mgr.enabled():
            return deny(503, DISABLED)
        inst = inst_or_404(mid)
        if not inst:
            return deny(404, {"error": "unknown model"})
        if inst.state != RUNNING or not inst.backend_port:
            return deny(503, {"state": inst.state})
        # forward the path as the client sent it (encoded ids stay encoded)
        raw = request.scope.get("raw_path") or request.url.path.encode()
        prefix = f"/m/{mid}".encode()
        upstream_path = raw[len(prefix):].decode("latin-1") if raw.startswith(prefix) else f"/api/{rest}"
        url = f"http://127.0.0.1:{inst.backend_port}{upstream_path}"
        if request.url.query:
            url += "?" + request.url.query
        client = request.headers.get("x-client-id") or request.query_params.get("client")
        email = forwarded_email(s, request)
        route = upstream_path.split("?")[0].rstrip("/")
        body: bytes | None = None
        if route == "/api/presence" and request.method == "POST":
            # a heartbeat is presence, never activity: an open tab nobody touches must not keep an instance alive (it
            # gets the idle warning with "I'm still here", and a stopped copy is resumed on the next join anyway)
            inst.seen(client)
        elif route in BACKGROUND:
            inst.seen(client)
        else:
            inst.touch(client)
        if client:
            name = email or request.headers.get("x-user")
            if name:
                inst.names[client[:128]] = urllib.parse.unquote(name)[:80]
        headers = [(k, v) for k, v in request.headers.items()
                   if k not in HOP and k not in ("x-forwarded-email", "x-user")]
        user = urllib.parse.quote(email, safe="@") if email else request.headers.get("x-user")
        if user:
            headers.append(("x-user", user))
        if email:
            headers.append(("x-forwarded-email", email))
        sse = upstream_path.split("?")[0].rstrip("/") == "/api/events"
        ip = ip_of(request)
        if sse:
            if sse_open.get(ip, 0) >= s.sse_per_ip:
                return deny(429, {"error": "too many open event streams"}, 10)
        # the assistant's plan request runs for up to minutes: when the browser gives up on it (Stop), the backend
        # must see the disconnect to stop its agent loop, so the upstream request is dropped then (read the body first:
        # watching for the disconnect reads from the same channel)
        cancellable = request.method == "POST" and route == "/api/agent/plan"
        if cancellable:
            body = await request.body()
        if body is None:
            body = request.stream() if request.method not in ("GET", "HEAD") else None
        extra = {"timeout": httpx.Timeout(10, read=None)} if sse else {}  # an event stream is quiet for 15 s at most
        req = proxy.build_request(request.method, url, headers=headers, content=body, **extra)
        try:
            if cancellable:
                r = await until_disconnect(request, proxy.send(req, stream=True))
                if r is None:
                    return deny(499, {"error": "client closed the request"})
            else:
                r = await proxy.send(req, stream=True)
        except httpx.HTTPError as e:
            return deny(502, {"error": "backend unreachable", "detail": str(e)[:200]})
        out_headers = {k: v for k, v in r.headers.items() if k.lower() not in HOP}
        if sse:
            inst.upstreams.add(r)  # closed when the instance stops, so the client's EventSource notices
            sse_open[ip] = sse_open.get(ip, 0) + 1
            if client:
                inst.streams[client] = inst.streams.get(client, 0) + 1

        async def stream():
            try:
                async for chunk in r.aiter_raw():
                    yield chunk
            except Exception:  # backend gone, or the stream closed because the instance stops
                pass
            finally:
                await r.aclose()
                if sse:
                    inst.upstreams.discard(r)
                    sse_open[ip] = sse_open.get(ip, 1) - 1
                    if sse_open[ip] <= 0:
                        sse_open.pop(ip, None)
                    if client and client in inst.streams:
                        inst.streams[client] -= 1
                        if inst.streams[client] <= 0:
                            inst.streams.pop(client, None)
                        inst.clients[client] = time.monotonic()  # the tab was here until now

        return StreamingResponse(stream(), status_code=r.status_code, headers=out_headers)

    # ------------------------------------------------------------ the SPA

    def dist_file(rel: str) -> Path | None:
        if not rel:
            return None
        root = s.dist.resolve()
        p = (root / rel).resolve()
        if p.is_file() and p.is_relative_to(root):
            return p
        return None

    def index() -> Response:
        p = s.dist / "index.html"
        if p.is_file():
            return FileResponse(p, media_type="text/html", headers={"Cache-Control": "no-cache"})
        return HTMLResponse(PLACEHOLDER, headers={"Cache-Control": "no-cache"})

    def static(rel: str) -> Response:
        p = dist_file(rel)
        if p is None:
            # a missing asset is a 404, not the SPA (a stale tab after a deploy would otherwise parse HTML as JS)
            if rel.startswith("assets/") or (Path(rel).suffix and Path(rel).suffix != ".html"):
                return Response("not found", status_code=404, media_type="text/plain")
            return index()
        cache = "public, max-age=31536000, immutable" if rel.startswith("assets/") else "no-cache"
        return FileResponse(p, media_type=mimetypes.guess_type(p.name)[0], headers={"Cache-Control": cache})

    @app.get("/m/{mid}")
    async def instance_page_noslash(mid: str):
        return Response(status_code=308, headers={"Location": f"{mid}/"})

    @app.get("/m/{mid}/{rest:path}")
    async def instance_page(mid: str, rest: str):
        if not ID_RE.fullmatch(mid):
            return Response("not found", status_code=404, media_type="text/plain")
        return static(rest) if rest else index()

    @app.get("/{rest:path}")
    async def root_page(rest: str):
        return static(rest) if rest else index()

    return app


PLACEHOLDER = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>BenchWrap demo</title>
<style>
:root{--bg:#fff;--fg:#1d1d1f;--mute:#6b6b70;--line:#ddd;--acc:#2456c7}
@media (prefers-color-scheme:dark){:root{--bg:#161618;--fg:#ececf0;--mute:#9a9aa2;--line:#333;--acc:#7aa2ff}}
body{background:var(--bg);color:var(--fg);font:15px/1.5 system-ui,sans-serif;max-width:46rem;margin:2rem auto;padding:0 16px}
li{border:1px solid var(--line);border-radius:8px;padding:.75rem 1rem;margin:.5rem 0;list-style:none}
small{color:var(--mute)} button{font:inherit;color:var(--acc);background:none;border:1px solid var(--acc);border-radius:6px;padding:.2rem .8rem;cursor:pointer}
ul{padding:0}
</style></head><body>
<h1>BenchWrap demo</h1><p><small>Placeholder lobby (the web UI is not built: BENCHWRAP_DIST has no index.html).</small></p>
<p id="cap"></p><ul id="list"></ul>
<script>
const base = location.pathname.replace(/m\\/[^/]+\\/.*$/, '');
async function load(){
  const r = await fetch(base + 'lobby/api/models'); const d = await r.json();
  document.getElementById('cap').textContent = (d.enabled ? '' : 'Switched off. ') +
    `Instances: ${d.capacity.running} of ${d.capacity.max}`;
  const ul = document.getElementById('list'); ul.replaceChildren();
  for (const m of d.models){
    const li = document.createElement('li');
    li.innerHTML = `<b></b> <small></small><br><span></span><br><button>Join</button> <small class=s></small>`;
    li.querySelector('b').textContent = m.title; li.querySelector('small').textContent = m.tool;
    li.querySelector('span').textContent = m.description;
    li.querySelector('.s').textContent = `${m.state}, ${m.users} users` + (m.error ? ': ' + m.error : '');
    li.querySelector('button').onclick = () => join(m.id);
    ul.append(li);
  }
}
async function join(id){
  for(;;){
    const r = await fetch(base + `lobby/api/models/${id}/join`, {method:'POST'}); const d = await r.json();
    if (r.status === 200){ location.href = base + d.path; return; }
    if (r.status !== 202){ alert(d.error || r.status); return; }
    await load(); await new Promise(res => setTimeout(res, 2000));
  }
}
load(); setInterval(load, 5000);
</script></body></html>
"""
