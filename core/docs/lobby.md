<!--
SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)

SPDX-License-Identifier: Apache-2.0
-->

# The demo lobby (core/lobby/)

A public sandbox in front of several models: visitors pick a model, the first one in starts an instance (a puppet
container plus a backend), everyone after joins it (multiplayer as usual), and an instance nobody used for a while is
stopped and its working copy thrown away, so every start is a clean model. FastAPI + httpx, its own uv project.

```sh
cd core/lobby && uv sync && cp catalog.example.toml catalog.toml     # edit: sources, images, model handles
./benchwrap-demo on                                                  # a fresh state dir starts switched off
uv run benchwrap-lobby                                               # :8790
uv run python smoke.py --catalog catalog.toml --state /tmp/lobby-smoke   # end-to-end test (starts its own lobby)
```

The lobby is prefix-agnostic: it serves at its root, and a proxy in front strips a prefix (`handle_path /benchwrap/*`).

| Path | |
|---|---|
| `GET /`, `GET /m/<id>/…` | the built SPA (`BENCHWRAP_DIST`, `index.html` for any non-file path); its files at `/<file>` and `/m/<id>/<file>`; a placeholder page without a build |
| `GET /lobby/api/models[/<id>]` | `{enabled, capacity:{running,max}, models:[{id,title,tool,description,state,users,startedAt?,error?,copy?,idleStopIn?,kept?,shared?,download?,importers?}]}`; state = stopped, starting, running, stopping, error; `copy` (running) = fresh \| resumed; `idleStopIn` = seconds to an idle stop, only within `BENCHWRAP_IDLE_WARN` of it; `kept:{stoppedAt,until}` = a stopped instance's work that the next join resumes; `shared:{title,source?,importer?,at?}` = the model the session made and shares (below); `download: true` = that model can be downloaded from the card; `importers:[{id,phrase?,label?,params?}]` = the card's "New model from …" actions (below) |
| `GET /lobby/api/models/<id>/download` | the shared model's project as a zip (`<project>.zip`, as the workbench's "Download model" packs it); 403 without `download = true`, 404 when the session shares no model (or its work is gone), 409 while it starts or stops, 413 past `BENCHWRAP_DOWNLOAD_MAX`, 429 while another download is being packed |
| `POST /lobby/api/models/<id>/join[?fresh=1]` | 202 `{state:"starting",path,copy}` (starts it if stopped, resuming its kept work unless `fresh`; concurrent joins share one start), 200 `{state:"running",path}`, 409 `{error:"in use"}` (fresh while others are in it), 503 `{error: capacity\|disabled\|full}`, 429 + Retry-After |
| `POST /lobby/api/models/<id>/keepalive` | "I'm still here": activity for the idle reaper; 409 when not running |
| `GET /lobby/api/me` | `{user}`: `X-Forwarded-Email` from a trusted proxy, else null |
| `GET /lobby/api/legal` | the catalog's `[legal]` entries that are set (`operator`, `contact`, `imprint`, `privacy`, `terms`, `source`, `log_retention`, `assistant_host`) plus `idle_minutes`, `retain_hours`, `tools`, `assistant:{offered,label}` (from the backends' `BENCHWRAP_PUBLIC_AGENT` / `AGENT_LABEL`) |
| `* /m/<id>/api/<rest>` | streamed reverse proxy to that instance's backend (SSE unbuffered); 503 `{state}` when not running. The trusted `X-Forwarded-Email` becomes `X-User`, else the client's `X-User` (guest name) passes |

A start copies the catalog's pristine `source` to `$BENCHWRAP_STATE/instances/<id>/` (git remotes removed; a source
without a repository is git-initialised, so the historian works), runs `podman run -d --name bw-<id>` (`BENCHWRAP_CONTAINER_PREFIX`) `--label
benchwrap.lobby=1 --memory … -p 127.0.0.1:<port>:8642 -v <copy>:/models <image>`, waits for `/health`, imports and
opens the model, then starts a backend (`uv run uvicorn benchwrap.main:app` in `core/app/backend`, with
`PUPPET_URL`, `PUPPET_MODEL`, `PUPPET_PROJECT`, `PUPPET_MODEL_DIR` and `BENCHWRAP_PUBLIC=1`) and waits for
`/api/status`. A stop asks the puppet to save, ends the backend's process group (the one the lobby started; PIDs are
recorded in `state/run/`), removes `bw-<id>`, archives the copy's change log (`git log --stat` and what is not
committed, to `logs/<id>/changes-<time>-stop.txt`) and keeps the work directory (copy with its git history,
`backend-state/`) for `BENCHWRAP_RETAIN`: a join within it resumes the work (`instances/<id>/lobby.json` has the copy's
creation and stop times), a join with `?fresh=1` (the lobby's "Start from a fresh copy") wipes it. A copy never lives
longer than `BENCHWRAP_MAX_AGE`, resumed or not; at most `BENCHWRAP_RETAIN_MAX` copies are kept (the oldest goes
first); a lobby restart keeps them. Open event streams are closed. Nothing is killed by pattern: on startup the lobby
removes leftover containers by name (`podman ps -a --filter label=benchwrap.lobby=1`) and leftover backends by their
recorded PID. Users = distinct `X-Client-Id`s seen in the last 40 s plus open event streams. Activity for the idle
reaper = every proxied request except an open tab's background traffic (`/api/status`, `/api/agent`, `/api/lock`,
`/api/events`), and presence heartbeats unless they say `visible: false` (a hidden tab). The workbench warns
`BENCHWRAP_IDLE_WARN` before an idle stop, with "I'm still here". `state/sessions.json` (private, refreshed every 2 s)
lists who is connected; a deploy script can read it to wait while people work. Running it for the public:
`core/docs/deploy.md` (service account, read-only code, egress firewall, proxy, legal pages, assistant gateway).

Logs (`state/logs/`): `<id>-backend.log` is the backend's output, appended across starts and rotated by size
(`BENCHWRAP_LOG_MAX`, `BENCHWRAP_LOG_KEEP`); `<id>/requests-<date>.jsonl` the backend's request log (mutations and the
assistant: time, method, path, status, duration, client id, user name; for the assistant the request text cut to 300
characters, the plan's step ops and kinds, guard refusals); `<id>/changes-*.txt` the change-log archives. All are
deleted after `BENCHWRAP_LOG_RETAIN`.

Sessions that start empty (`empty = true`, an importer makes the model): the instance's work directory holds
`import/<project>/` (the imported project, with its own git history) and the backend records the models it imported
in `backend-state/session.json`. A stop keeps that work like a model copy; the next join resumes it (the backend
imports the project into the new puppet and opens it before `/api/status` says ok), within `BENCHWRAP_RETAIN`, also
after a lobby restart. Without an imported project, an empty session starts empty again.

"Share in the lobby" (`share`, on by default for entries with importers): the workbench of such a session has a
Share button (and the import dialog, once the model is open, a share box): someone in the session switches it on and
may edit the title. The backend writes `{"share": {"shared": true, "title", "source", "importer", "model", "at"}}`
into `backend-state/session.json`; the lobby reads it (cached by mtime) and puts `shared:{title, source, importer,
at}` on the model's entry, as plain one-line text (title at most 120, source 240 characters), only while the instance
is active or its work is kept, and only while sharing is on. Never who switched it on. The card then shows the model's
title, "Imported model", the importer and the source document, and a "Copy link" button with the session's link
(`<root>/m/<id>/`: whoever opens it joins the same session). The record goes with the work directory (a fresh copy,
the retention, the cap on kept copies), so a card never outlives its model; switching the session to another model
switches sharing off.

With `download = true` as well, the card of a shared model has "Download (zip)" (`GET /lobby/api/models/<id>/download`):
the shared model's project from the instance's work directory, while the instance runs (the puppet saves first) and
while it is stopped with its work kept. Sharing is the opt-in: an entry whose session shares nothing offers no
download. The project is the one the session record names for the shared model, and only if it lies directly under
the work's `import/` (or is the entry's own copy, `<work>/<project>`), reached without a symbolic link; the zip has the
files the backend's download takes (`core/lobby/benchwrap_lobby/download.py` is the backend's `download.py`; a test
keeps them identical): no `backend-state`, no logs, no `.git*`, `.puppet`, `.metadata` or symbolic links. One download
is packed at a time; the general rate limit applies.

An entry with importers offers the import on its card: "New model from a EULYNX specification…" (per importer id; the
wording is the catalog's `importer_labels = { eulynx = "a EULYNX specification" }`, else the importer's label, else
"New model from…"). It starts or joins the session like Open and lands in the workbench at
`m/<id>/#/import/<importer>?<param>=<value>`, which opens "New model from…" on that importer with the parameters
preset once the session is ready. The lobby has no plugin: it asks a running backend (`GET /api/importers`) for each
importer's label and choice parameters and keeps them in `$BENCHWRAP_STATE/importers/<id>.json`, so the card of a
stopped entry offers the same choice (e.g. the specification) after the first start. Before a shared model is on the
card the import is its primary action and Open the secondary one; with a shared model, opening it comes first and the
import stays offered (the new model opens in the same session, for everyone in it; the shared one stays there).

The lobby has one instance per catalog entry: on a public sandbox, two groups who want their own
imports need two entries (e.g. `eulynx-1`, `eulynx-2`).

Uploads: an importer's file (`POST /m/<id>/api/importers/<importer>/jobs`, the body is the file) may be up to
`BENCHWRAP_UPLOAD_LIMIT` bytes; every other request body stays under `BENCHWRAP_BODY_LIMIT`. The backend caps the
file again (`BENCHWRAP_IMPORT_MAX_UPLOAD`, 20 MB in public) and needs `BENCHWRAP_IMPORT_UPLOADS=1` to take files at
all in public; a proxy in front may have its own limit.

Legal section: `<root>/#legal` (linked from the lobby's and the workbench's footer; `#legal-data`, `#legal-ai`,
`#legal-open-source` jump to a part) shows the deployment's operator and links to its imprint, privacy notice and terms
(the catalog's `[legal]` table; anything not set is left out), a plain-language summary of what happens with a
visitor's data (from the same settings and the lobby's idle time), the assistant's AI notice when the backends offer
it, and the open-source notices: BenchWrap, the Eclipse tools in the catalog, and the web UI's third-party packages.
`npm run build` writes those to `dist/third-party-licenses.json` (the table) and `dist/third-party-licenses.txt`
(their licence and notice files in full): `scripts/third-party.mjs`, a Vite plugin, lists the packages whose modules
are in the production bundle. Without a lobby (development) the page shows the open-source part only.

Switch: `core/lobby/benchwrap-demo on|off|status` (the file `$BENCHWRAP_STATE/enabled`, checked per request). Off:
the list says `enabled:false`, joins and proxied calls answer 503 `{error:"disabled"}`, running instances stop.

| Variable | Default | |
|---|---|---|
| `BENCHWRAP_CATALOG` | `core/lobby/catalog.toml` | models (`catalog.example.toml` documents the fields); re-read when it changes |
| `BENCHWRAP_STATE` | `~/.local/state/benchwrap-lobby` | `enabled`, `instances/`, `run/`, `logs/`, `sessions.json` |
| `BENCHWRAP_DIST` | `core/app/frontend/dist` | the built web UI |
| `BENCHWRAP_LOBBY_HOST`, `_PORT` | `127.0.0.1`, `8790` | |
| `BENCHWRAP_PUPPET_PORTS`, `BENCHWRAP_BACKEND_PORTS` | `8800-8849`, `8850-8899` | instance ports (127.0.0.1 only; the rig's fixed stack ports are never used) |
| `BENCHWRAP_IDLE`, `BENCHWRAP_IDLE_WARN` | `30m`, `2m` | stop after no activity for; the workbench warns this long before |
| `BENCHWRAP_MAX_AGE` | `0` (off) | a model copy's lifetime (resumes included): then stopped and wiped |
| `BENCHWRAP_RETAIN`, `BENCHWRAP_RETAIN_MAX` | `6h`, `5` | a stopped instance's work is kept this long for a resume (`0`: wiped at stop); at most this many kept copies |
| `BENCHWRAP_LOG_RETAIN`, `BENCHWRAP_LOG_MAX`, `BENCHWRAP_LOG_KEEP` | `14d`, `5242880`, `3` | logs and archives are deleted after; backend log bytes before rotating; rotated files kept |
| `BENCHWRAP_MAX_INSTANCES`, `BENCHWRAP_MAX_USERS` | `5`, `12` | concurrent instances (a puppet needs ~1.2 GB); users per instance |
| `BENCHWRAP_START_TIMEOUT` | `5m` | |
| `BENCHWRAP_BACKEND_CMD`, `BENCHWRAP_BACKEND_CWD` | `uv run --frozen uvicorn benchwrap.main:app --host 127.0.0.1 --port {port}`, `core/app/backend` | |
| `BENCHWRAP_PODMAN` | `podman` | |
| `BENCHWRAP_TRUSTED_PROXIES` | `127.0.0.1,::1` | IPs/CIDRs whose `X-Forwarded-For` / `X-Forwarded-Email` are believed; the client is the right-most untrusted hop |
| `BENCHWRAP_RL_GENERAL`, `BENCHWRAP_RL_WRITE` | `30/1:120`, `5/1:30` | per IP, `<count>/<seconds>[:<burst>]`; write = POST/PUT/PATCH/DELETE except cursor and presence heartbeats |
| `BENCHWRAP_RL_SPAWN_IP`, `BENCHWRAP_RL_SPAWN_GLOBAL` | `4/60`, `12/60` | joins that start an instance |
| `BENCHWRAP_SSE_PER_IP`, `BENCHWRAP_BODY_LIMIT` | `6`, `2097152` | open event streams per IP; request body bytes |
| `BENCHWRAP_UPLOAD_LIMIT` | `26214400` (25 MB) | an importer's file upload (the one route that takes a file), instead of `BENCHWRAP_BODY_LIMIT` |
| `BENCHWRAP_DOWNLOAD_MAX` | `209715200` (200 MB) | the card's download of a shared model: the project's size cap (uncompressed) |
| `BENCHWRAP_CONTAINER_PREFIX` | `bw-` | instance containers are `<prefix><id>`; on startup only leftovers with this prefix are removed (two lobbies on one host: different prefixes) |

Deployment: rootless podman with the puppet images, uv, the backend synced (`uv sync` in `core/app/backend`) and the
frontend built; `benchwrap-lobby.service.example` is a systemd user unit.

"Report an issue" (lobby and workbench header): an anonymous report goes to `<root>/report/`, where the proxy routes
it to `core/reporter/`, a small relay (Go, standard library only) that rate-limits it, defangs links and mentions,
and posts it as a plain notice to one Matrix room. The button shows only where `<root>/report/token` answers. Build,
limits, the Matrix bot account and what to do on abuse: `core/reporter/SETUP.md`.
