<!--
SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)

SPDX-License-Identifier: Apache-2.0
-->

# Deploying a public demo

A recipe for running the demo lobby (`core/lobby/`) on a host that strangers from the internet reach: what goes where,
and how to keep visitors' sessions away from everything else on the host. The example files are in
`core/lobby/deploy/example/`; replace the `<placeholders>`, the ports where yours differ, and `example.org`. Your own
deploy script (the Makefile's `DEPLOY`, set in a `local.mk`) automates the steps below for your host; it is not part
of this repository, because it holds that host's specifics.

```
browser ── TLS ──> reverse proxy (Caddy) ── /benchwrap/* ──> lobby 127.0.0.1:8791
                     │                                         ├─ instance: puppet container 127.0.0.1:8900-8949
                     │                                         └─ instance: backend          127.0.0.1:8950-8999
                     ├─ /benchwrap/report/* ──> reporter 127.0.0.1:8793 ──> Matrix room        (optional)
                     └─ 127.0.0.1:8085 gateway <── backends ──> inference server                (optional)
```

A front host that terminates TLS and forwards to this one (a VPS, a tunnel) is fine: list its address in the trusted
proxies (below), so that its `X-Forwarded-For` counts.

## 1. Host

Linux with systemd, rootless podman, Caddy, nftables, Python 3.13 and uv (for the admin, who builds the venvs). The
frontend is built where the deploy runs (Node; `core/app/frontend`, `npm run build`).

## 2. A service account for the demo

Visitors' sessions run as an account that owns nothing else: no login, no sudo, its own rootless podman.

```sh
sudo useradd --create-home --shell /usr/sbin/nologin --comment "benchwrap demo" benchwrap
sudo chmod 700 /home/benchwrap && sudo loginctl enable-linger benchwrap
sudo systemctl set-property "user-$(id -u benchwrap).slice" CPUWeight=30 MemoryMax=12G   # the host's other work wins
```

## 3. Code and models, read-only for the demo

- `/srv/benchwrap`: the tracked files of the release (`git archive`), the built frontend (`core/app/frontend/dist`),
  the router's `node_modules`, and the venvs of `core/app/backend` and `core/lobby`, built by the admin **at their
  final path** (`uv sync --frozen --python /usr/bin/python3.13`; a venv bakes its path into its scripts).
- `/srv/benchwrap-demo`: `catalog.toml` (from `core/lobby/catalog.example.toml`; its `[legal]` table, see 8) and the
  pristine models.

Both belong to the admin and are world-readable, not writable for `benchwrap`: the demo cannot change its own code.
The account owns only its state directory (`~/state`: instances, logs, the lobby switch) and its container storage.
Swap a new tree in only while the lobby is stopped (a restart stops running instances; their work is kept for a
resume). `~/state/sessions.json` lists who is connected, so a deploy script can refuse while people are working.

## 4. Puppet images

Build them (`make images`) or pull a release's image (`ghcr.io/<owner>/benchwrap/puppet-capella`), then load them
into the service account's podman (`podman save … | sudo -u benchwrap … podman load`). The catalog names them.

## 5. The lobby unit

`core/lobby/deploy/example/benchwrap-lobby.service` (for this layout; `core/lobby/benchwrap-lobby.service.example` is
the simpler one for a single user's machine) goes to `~benchwrap/.config/systemd/user/`:

```sh
sudo systemctl --user -M benchwrap@ daemon-reload && sudo systemctl --user -M benchwrap@ enable --now benchwrap-lobby
sudo -u benchwrap BENCHWRAP_STATE=/home/benchwrap/state /srv/benchwrap/core/lobby/benchwrap-demo on
```

Set `BENCHWRAP_TRUSTED_PROXIES` to the local proxy plus any front host; without it the lobby sees every visitor as
the proxy and rate limits apply to all of them together.

## 6. The proxy

`core/lobby/deploy/example/caddy/`: `benchwrap.on.caddy` (the lobby, prefix stripped, and the reporter's route) and
`benchwrap.off.caddy`, switched by `demo-switch` (a symlink the site imports, `/etc/caddy/demos/benchwrap.caddy`):

```caddyfile
demo.example.org {
	import /etc/caddy/demos/*.caddy
}
```

Access rules in front of the demo (a sign-on, an address allowlist) must come before the handlers: in a Caddyfile,
`handle` blocks run before `abort` and `respond` directives of the same site, so put the check first inside a
`route { … }` block. Check from the host itself that a request without the proxy's headers is refused.

## 7. Egress firewall

`core/lobby/deploy/example/nftables-benchwrap.nft`, appended to `/etc/nftables.conf`: the service account may answer on
loopback and open connections there only to its own ports and the assistant's gateway; everything else it sends is
dropped (other services of the host, the LAN, tunnels, the internet). This matters because the puppet containers run a
full modelling tool driven by strangers: keep the port list in step with the lobby unit's port ranges. Rootless podman's
network helper (pasta) runs as the account, so the containers' traffic is covered too; with pasta's host mapping, the
host's other addresses are reached over loopback as well, which the port list also covers. The lobby puts each puppet
container on an internal network of its own (lobby.md, "Container hardening"), so the puppets reach none of this anyway;
the firewall still covers the backends and anything started with `BENCHWRAP_PODMAN_HARDEN=0`. Check after every change,
as the account:

```sh
sudo -u benchwrap timeout 4 bash -c 'exec 3<>/dev/tcp/127.0.0.1/22' && echo OPEN || echo blocked
```

## 8. Legal pages

The catalog's `[legal]` table (`operator`, `contact`, `imprint`, `privacy`, `terms`, `source`, `log_retention`,
`assistant_host`) fills the web UI's Legal section. The texts behind those links are the operator's: a public demo
processes visitors' data (addresses in the proxy's log, names they type, what they write to the assistant), and in
many jurisdictions it needs an imprint and a privacy notice.

## 9. The assistant (optional)

Off in public unless the backends get `BENCHWRAP_PUBLIC_AGENT=1` (catalog, `[backend.env]`). Point
`AGENT_BASE_URL` at the gateway (`http://127.0.0.1:8085/v1`, `core/lobby/deploy/example/caddy/llm-gateway.caddy`),
which allows chat completions and the model list only and adds the inference server's key from a file the service
account cannot read. Set `AGENT_LABEL` to what visitors should read about where it runs; the public UI never names the
model.

## 10. Importers and downloads (optional)

"New model from…" runs importer plugins ([importers.md](importers.md)): install the plugin into the backend's venv
after building it (`uv pip install --python /srv/benchwrap/core/app/backend/.venv/bin/python <plugin>`; a later
`uv sync` removes it again unless it runs with `--inexact`) and name it in the catalog entry (`importers = [...]`,
with `empty = true` for a session that starts without a model). A plugin runs inside the backend, as the service
account, on input visitors choose: review it like the backend's own code. Uploads stay off in public unless
`BENCHWRAP_IMPORT_UPLOADS=1` (catalog, `[backend.env]`); the lobby caps them at `BENCHWRAP_UPLOAD_LIMIT` (25 MB; the
import route only, every other body stays under `BENCHWRAP_BODY_LIMIT`), the backend at `BENCHWRAP_IMPORT_MAX_UPLOAD`
(20 MB in public), and Caddy at whatever its `request_body` says for that path (the example sets none for the lobby).
"Share in the lobby" (`share`, default on with importers) lets a session put the model it made on its lobby card
(title, importer, source document; never names), until someone switches it off or the work expires. A plugin that downloads its sources needs the egress firewall to let it through, or its sources fetched in
advance. `download = true` adds "Download model" (the project as a zip).

## 11. Reporter (optional)

"Report an issue", relayed to a Matrix room: `core/reporter/SETUP.md`, unit
`core/reporter/benchwrap-reporter.service.example`.

## 12. Operating it

- Switches: `demo-switch benchwrap off` (the proxy: nothing reaches the lobby) and `benchwrap-demo off` (the lobby:
  stops the instances).
- `core/lobby/benchwrap-activity`: the day's visitors, what they did, errors and security signals, from the proxy's
  access log (`--caddy-log`, globs allowed), the lobby's journal and the firewall counter; `--skip-path` for other
  apps under the same path, `--giq` for a giq server's usage.
- Logs and copies expire on their own (`BENCHWRAP_LOG_RETAIN`, `BENCHWRAP_RETAIN`, `BENCHWRAP_MAX_AGE`).
