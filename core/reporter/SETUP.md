<!--
SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)

SPDX-License-Identifier: Apache-2.0
-->

# benchwrap-reporter: "Report an issue" for the public demo

Visitors of the demo (lobby and workbench) get a **Report an issue** button. The dialog sends a short text plus a
fixed context (model id, view, build) to this relay, which posts it as a plain `m.notice` into one Matrix room. No
name, e-mail or other data of the page is sent; the relay stores nothing on disk.

```
browser -> reverse proxy (TLS)  handle_path /benchwrap/report/*  -> 127.0.0.1:8793 benchwrap-reporter
                                                                         |  (loopback only, IPAddressAllow=localhost)
                                                                         v
                                                      Matrix homeserver client API 127.0.0.1:8008 -> the room
```

| | |
|---|---|
| `GET /token` | a form token: HMAC over its issue time, secret random per start; valid 3 s to 1 h after issue, once |
| `POST /report` | `{text, context:{model, view, version}, token, website}`, JSON only, at most 4 KB, text 10 to 2000 characters, unknown fields refused |
| answers | 202 `{ok:true}` (also for honeypot, missing/fresh/forged/replayed token and duplicates: nothing to learn for a bot), 400/413/415 for malformed input, 429 for rate limits and while muted, 503 when more than 16 requests are in flight |
| per client | 3 per 10 min, 10 per day, keyed by HMAC(address, salt) (IPv6 per /64); the salt is random, replaced daily, memory only |
| global | 30 per hour, 200 per day; beyond: muted, and one notice "Reporter muted until ..." in the room |
| duplicates | the same text (case and whitespace ignored) within 24 h is dropped |
| relay | bounded queue (32), retries with backoff (5xx, 429 with `retry_after_ms`), one transaction id per message (no double posts), never follows redirects; 401/403 stop at once |
| the message | a fixed "untrusted" header line, the context (validated patterns, never free text), the text: control and format characters (bidi overrides, zero-width) removed, blank runs collapsed, at most 40 lines of 300 characters; `@` becomes `＠`, `https://` becomes `hxxps[:]//`, dots in domain names become `[.]`, `#alias:server` loses its `#`; no `format`/`formatted_body`, so HTML and Markdown stay literal; an empty `m.mentions`, so even a display name in the text pings nobody (intentional mentions, Matrix 1.7+) |
| logs | counts per reason every 10 min (`accepted`, `relayed`, `dropped-rate`, `dropped-dup`, `dropped-bot-*`, `dropped-muted`, `relay-failed`, ...), never an address, hash or text |

Build and test (no Go on the host: a pinned `golang` container): `core/reporter/build.sh` (vet, tests, static
binary in `core/reporter/build/`), `core/reporter/build.sh test` (vet and tests only).

## Setup (once)

On the host that runs the lobby, with a Matrix homeserver (Synapse here) reachable on its loopback. Examples
use `example.org` as the homeserver's name.

1. **A bot account on the homeserver**: an ordinary user, *not* an admin. With Synapse in a container (its name as
   `podman ps` shows it):

   ```sh
   podman exec -it <synapse> register_new_matrix_user -c /data/homeserver.yaml \
       -u benchwrap-reporter --no-admin http://localhost:8008      # asks for a password (keep it in the password store)
   ```

2. **A room for the reports.** Preferably a dedicated room ("BenchWrap reports") rather than the ops room itself:
   whoever holds the bot's token can read every room the bot is in, so a dedicated room limits a leaked token to
   the reports. Invite `@benchwrap-reporter:example.org` (from Element). Power level 0 (the default for members) is
   enough to post, as long as the room's "Send messages" permission is "Default". Note the room id: Element, Room
   settings, Advanced, "Internal room ID" (`!xxxx:example.org`; an alias does not work).

3. **Its access token**, on the host (nothing leaves the box, nothing lands in the shell history):

   ```sh
   read -rs PW    # the bot's password
   T=$(curl -s -X POST http://127.0.0.1:8008/_matrix/client/v3/login -H 'Content-Type: application/json' \
     -d "{\"type\":\"m.login.password\",\"identifier\":{\"type\":\"m.id.user\",\"user\":\"benchwrap-reporter\"},\"password\":\"$PW\",\"device_id\":\"BENCHWRAP_REPORTER\",\"initial_device_display_name\":\"benchwrap reporter relay\"}" \
     | python3 -c 'import json,sys; print(json.load(sys.stdin)["access_token"])'); unset PW
   ROOM='!xxxx:example.org'
   # accept the invitation
   curl -s -X POST -H "Authorization: Bearer $T" "http://127.0.0.1:8008/_matrix/client/v3/join/$(python3 -c 'import urllib.parse,sys; print(urllib.parse.quote(sys.argv[1]))' "$ROOM")"
   sudo install -d -o root -g root -m 755 /etc/benchwrap-reporter
   printf '%s\n' "$T" | sudo install -o root -g root -m 600 /dev/stdin /etc/benchwrap-reporter/matrix-token; unset T
   printf 'REPORTER_ROOM=%s\n' "$ROOM" | sudo install -o root -g root -m 644 /dev/stdin /etc/benchwrap-reporter/env
   ```

   The token file stays root-only; systemd hands it to the unit as a credential (`LoadCredential=`), readable by
   that unit's throwaway user only.

4. **Install and start**: build the binary (`core/reporter/build.sh`; static, so the host needs no Go), install it as
   `/usr/local/lib/benchwrap-reporter/benchwrap-reporter` and the system unit from
   `core/reporter/benchwrap-reporter.service.example` as `/etc/systemd/system/benchwrap-reporter.service` (set
   `REPORTER_TRUSTED_PROXIES` to your proxies), `systemctl daemon-reload && systemctl enable --now benchwrap-reporter`;
   the route `/benchwrap/report/*` is in `core/lobby/deploy/example/caddy/benchwrap.on.caddy`. Check:
   `curl -s localhost:8793/token`, then send a report from the demo page.

Optional settings in `/etc/benchwrap-reporter/env`: `REPORTER_CLIENT_LIMITS=3/10m,10/24h`,
`REPORTER_GLOBAL_LIMITS=30/1h,200/24h`, `REPORTER_QUEUE`, `REPORTER_CONCURRENCY`, `REPORTER_STATS_EVERY`
(see `main.go`); `sudo systemctl restart benchwrap-reporter` after a change.

## When it is abused

- **Stop it**: `sudo systemctl stop benchwrap-reporter`. Caddy then answers 502 on `/benchwrap/report/*`, and the page
  hides the button (it only shows when the relay answers). The rest of the demo is unaffected.
  From a phone: kick the bot from the room in Element; the relay gets 403 and posts nothing more.
- **Tighten it**: lower `REPORTER_GLOBAL_LIMITS` (e.g. `10/1h,40/24h`) in the env file and restart.
- **Rotate the token** (leaked, or as routine): log the old one out
  (`curl -X POST -H "Authorization: Bearer $OLD" http://127.0.0.1:8008/_matrix/client/v3/logout`), log in again as in
  step 3, replace the file, `sudo systemctl restart benchwrap-reporter`. If the password may be known too, change it
  and use `/logout/all`.
- **Remove it**: `sudo systemctl disable --now benchwrap-reporter`, delete `/etc/benchwrap-reporter`, deactivate the bot
  account.

## Privacy

The relay processes the text and the context the visitor sees in the dialog before sending (model id, view, build).
The client address is used only in memory, as a salted hash (salt random, replaced daily) for the rate limits, and
is neither logged nor stored. The reverse proxy's access log records the request (time, address, path) like any other
page request, without its body.
