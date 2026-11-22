<!--
SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)

SPDX-License-Identifier: Apache-2.0
-->

# Legal drafts for the public demo (not published)

Drafts for the operator's review, for sandbox.vik.works/benchwrap/. Nothing here is live, and nothing links to these
files; the demo's catalog (`../catalog.toml`, `[legal]`) already points at the pages they are meant to become:

| Draft | Meant for | Catalog key |
|---|---|---|
| `privacy-benchwrap.md` | a new section 7 of vik.works/datenschutz, anchor `#benchwrap` (EN + DE) | `privacy = "https://vik.works/datenschutz#benchwrap"` |
| `benchwrap-terms.md` | a new page vik.works/benchwrap-terms (EN + DE), built like `/rek-terms` | `terms = "https://vik.works/benchwrap-terms"` |

The site's sources are the Next.js project `vikworks-site` (i18n keys in `src/i18n/locales/{en,de,es}.json`, views in
`src/components/views/`). The drafts use the same structure and key names as section 6 (`#rek`) and the rek terms,
so they can be pasted in as `privacy.section7.*` and `benchwrapTerms.*`. Spanish versions are still missing.

Every factual statement is meant to match the deployment as built in this repository and as described in
`../deploy.sh`, `../benchwrap-lobby.service` and the Caddy snippets. Statements that depend on parts this repository
cannot see (the VPS, eddie's Caddy site and journald settings) are marked **[verify]**; choices only the operator can
make are marked **[decide]**. Both need resolving before publication.

## Gaps: what the texts cannot honestly cover yet

1. **Backend logs are unbounded.** The lobby appends each backend's output to `~benchwrap/state/logs/<id>-backend.log`
   (opened in append mode, never rotated or truncated, across all instance starts). It holds uvicorn's access log
   (request paths with element ids, `?client=` tab ids; the client address is most likely the tunnel address
   10.88.0.1, not the visitor: verify) and historian messages. Fix: `--no-access-log` in `BENCHWRAP_BACKEND_CMD`, and
   truncate the log on each start or age it out (e.g. systemd-tmpfiles `e /home/benchwrap/state/logs - - - 14d`).
2. **Caddy may log more than "IP, email, URI, status".** Caddy's JSON access log records all request headers by
   default (only Cookie/Authorization redacted): user agent, referrer, and the display name the web UI sends as
   `X-User` with every API call. Fix: a `format filter` on the sandbox log that deletes the request headers that are
   not needed, or list those fields in the privacy text.
3. **Signed-in visitors' email addresses are shown to other visitors.** With Google sign-in, `X-Forwarded-Email`
   becomes the user name: next to the cursor, in the change feed and as git author. Fix: show only the local part or
   let signed-in visitors pick a display name (keep the email for the log only).
4. **Lobby service log (journald):** each join is logged with IP and email. Its retention is eddie's journald setting
   (rek's notes: `MaxRetentionSec=14day`); verify that it covers the benchwrap user's journal.
5. **The VPS's own logging for sandbox.vik.works** (it terminates TLS here, unlike rek) is unknown to this repository:
   access log fields and retention, and the sign-in gateway's data and cookie. Verify and add to the text.
6. **No hard upper bound on an instance's lifetime** (`BENCHWRAP_MAX_AGE` = 0): a copy in continuous use is never
   reset. Fix: e.g. `BENCHWRAP_MAX_AGE=24h` in the lobby unit; then the texts can name a maximum.
7. **90 days of IP logs** is long next to rek's 14 days; justify (abuse investigations) or shorten `roll_keep_for`.
8. **The linked pages do not exist yet:** vik.works/datenschutz#benchwrap and vik.works/benchwrap-terms. Until they
   are published the Legal section links to a missing anchor and page; publish first, or point the catalog at
   vik.works/datenschutz meanwhile.
9. **Operator name:** the imprint says "vik.works UG (haftungsbeschränkt)", the repository's copyright lines say
   "vikworks UG (haftungsbeschränkt)". The catalog uses the imprint's spelling; one of the two should be corrected.
10. **Source:** the repository is private, so the Legal section says "source available on request" for BenchWrap.
    Apache-2.0 does not require more; set `[legal] source` once it is public.
11. **Imprint (noticed on the way):** the German imprint still says "Angaben gemäß § 5 TMG"; since May 2024 it is
    § 5 DDG.
12. Spanish versions of both drafts are missing (the site has EN, DE, ES).
