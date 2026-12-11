<!--
SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)

SPDX-License-Identifier: Apache-2.0
-->

# Changelog

What changed from one release to the next. Versions follow `VERSION`; a release is the tag `v<version>` (see
`core/docs/licensing-and-releases.md`).

## 0.5.0

Visitors make models of their own in the lobby, from a zipped Eclipse project or a specification. Each one becomes its
own card and instance. Uploads and the parsing of untrusted files go through layered checks and a job sandbox.

### Added

- **"New model" in the lobby:**
  - a "+" card, always last in the grid, with a dialog that has one drop area for a project archive (.zip) or a
    specification PDF; it can also offer a published document to choose;
  - a project archive's tool and version are detected (Capella from the `.afm`, the version comment, the `.aird`'s
    Sirius level or the namespaces, plus the add-ons; Papyrus from the UML2 version and the SysML profile), and the
    catalog's `[[tool]]` entries pick the image. Without a matching image the dialog gives an honest answer: what the
    project is, what the sandbox has, and the ways out (migrating only where a tool can);
  - each made model gets its own card and instance, listed for everyone, kept until deleted, and it survives a lobby
    restart;
  - while a model is made, its card is greyed and pulsating and shows the steps live (upload, checks, tool and
    version, starting, the importer's stages, opening, diagrams); the workbench shows them too.
- **Catalog:**
  - `[[tool]]`: tool images, with `versions`, `profiles`, `addons` and `migrates`;
  - `[[template]]`: the ways into "New model" (a project archive, or any importer plugin);
  - `[[namespace]]`: detection rules.
  - Adding a tool image (e.g. Capella 6.0) is a catalog entry plus an image build.
- **Owner and operator:**
  - the browser that made a model deletes it from the card's "…" menu, after an in-app confirmation (ownership is
    the lobby's client id kept in local storage, plus the display name; there are no accounts);
  - the operator has `benchwrap-demo models`, `delete <id>` and `audit`.
- **Container sandbox:** `BENCHWRAP_JOB_RUNNER=container` runs every job on untrusted input (the lobby's archive
  check, an importer's `prepare()`) in a rootless podman container of its own: no network, read-only root, no
  capabilities, memory, CPU, process and file caps, killed from outside on its wall clock. Its image is built from
  `tools/jobs` with the importer plugins in it (not published). The default stays the subprocess sandbox.
- **Built-in importer `project-archive`:** a zipped Capella or Papyrus project, checked and opened as it is.
- **Importers in a sandbox:**
  - an importer may split into `prepare()`, which reads the input in the job sandbox, and `apply()`, which builds in
    the open model in the backend;
  - importers with only `run()` still run in the backend, with a warning that they are not sandboxed.
- **`core/jobs` (benchwrap_jobs):**
  - the shared upload intake: quarantine, type sniffing, sha256;
  - project archive checks: zip slip, links, devices, zip bombs (also nested), XML with a DTD;
  - the runner seam (`SubprocessRunner` with resource limits and no secrets; a container runner fits behind it).
- **Audit:** `state/logs/audit.jsonl` has a line per upload, refusal, made model and deletion.
- **Docs:** `core/docs/security-uploads.md` (the threat model and the runner seam).

### Changed

- **Limits:** creation rates and caps on made models and their disk use (`BENCHWRAP_RL_CREATE*`,
  `BENCHWRAP_MODELS_MAX`, `BENCHWRAP_MODELS_DISK_MAX`); archive caps (`BENCHWRAP_ARCHIVE_*`).
- **Importer uploads:** the backend checks an upload's type against the file parameter by its content (415
  otherwise) and logs its size and sha256.
- **Project names:** an imported project's name may contain inner spaces, as Capella's samples do.

## 0.4.1

### Fixed

- **Papyrus image: label fonts unreadable in hardened containers.** The Croscore archive's files are owner-only
  (mode 640, a foreign uid). A puppet run as an unprivileged user (the lobby's hardened containers, `--userns=keep-id`)
  could not read Arimo and Cousine, so Pango fell back to DejaVu Sans: wider glyphs, labels overflowing and shapes
  misplaced on every diagram. The fonts are now extracted world-readable, and the image build checks them as a user
  other than root. Rebuild the Papyrus image; the Capella image is not affected.

## 0.4.0

The Papyrus puppet grows from browsing and simple edits into a diagram tool: layout, state machine notation and
editing, sequence and block diagrams, SysML diagram frames. Sessions can start empty and get their model from an
importer plugin.

### Added

- **Papyrus layout tools:** `/notation`, `/layout`, `/route` and `/autoRoute` with the same contract as Capella
  (absolute geometry, bendpoints, anchors, label offsets; one undo step per request). Edge routing styles, bendpoints
  and label wrap widths are supported. Regions follow their state when it is resized.
- **Selected edge labels:** in the web UI, a selected edge frames its labels, using the puppet's `/notation`.
- **State machine notation (Papyrus):**
  - transition labels and a state's texts are painted in coloured runs: references, string literals, booleans and
    operators;
  - references come from the text references annotation of DB InfraGO's EULYNX Papyrus plugin, so a model without
    it looks as Papyrus draws it;
  - pseudostate names are listed in `/notation`.
- **State machine texts:**
  - `/stmTexts` reads and writes a transition's trigger, guard and effect (a state's entry, do, exit and internal
    transitions) with their references, in one undo step;
  - in the web UI, a "Transition" / "State" section in Properties has expression fields: coloured, references as
    links, completion, edit in place under the element's lease.
- **Sequence diagrams (Papyrus):** `/sequenceViews` shows an Interaction's existing lifelines, fragments, operands and
  messages on its diagram and places them in the same request. Message name labels take a wrap width. The
  Interaction's tab shows the SysML header `sd [Interaction] <name> [<diagram name>]`.
- **Block diagrams (Papyrus):** `/drop` onto a shape tries its list and shape compartments, then the shape (ports
  land on a block's border, attributes in a class). `classes=` adds CSS classes to the new views.
- **SysML diagram frames (Papyrus):** `/diagramFrame` reads, adds, changes or removes a frame, stored in the EULYNX
  Papyrus plugin's notation, so frames are interchangeable with a desktop Papyrus running that plugin.
- **Model explorer context menu (Papyrus):** `/menu` and `/menuRun` provide New Child, SysML Child, New Diagram,
  Delete and Rename, plus Select in Model Explorer and Delete from Diagram/Model on diagram views. In the web UI,
  Rename asks for the name.
- **Importer plugins ("New model from…"):**
  - backend plugins in the entry point group `benchwrap.importers`, with live stages for everyone in the session;
  - an optional post-open step builds in the opened model;
  - a drop zone for the uploaded file;
  - "Share in the lobby", which shows the imported model on the lobby card with a link to join the session;
  - an empty session that is imported into resumes it.
  - Off unless enabled: `BENCHWRAP_IMPORTERS` and `BENCHWRAP_IMPORT_UPLOADS`; in the lobby catalog, `importers` and
    `share`.
- **Empty sessions:** `BENCHWRAP_EMPTY=1` and the catalog key `empty = true` start a session without a model until
  an importer or a switch provides one.
- **"Download model":** `BENCHWRAP_DOWNLOAD=1` and `download = true` offer the open model, saved, as a zip for
  Eclipse's File > Import > Existing Projects.
- **Lobby:**
  - `BENCHWRAP_UPLOAD_LIMIT` (25 MB) for importer uploads;
  - `BENCHWRAP_CONTAINER_PREFIX` lets two lobbies share one host;
  - unlisted catalog entries (`listed = false`) are reached by their link only;
  - the card of a shared model offers "Download (zip)" (with `download = true`), also while the instance is stopped
    with its work kept; an entry with importers offers "New model from …" on its card, which opens the session with
    the import dialog open and the card's choice preselected (`importer_labels` words it);
  - unknown catalog keys are logged, not refused.
- **Stress test:** `tools/papyrus/scripts/stress_sequence.py` writes a synthetic project and builds 8 state machine
  and 40 sequence diagrams in one session. It checks the UI-thread time of every request, how that time grows with
  the number of diagrams, and the container log.

### Changed

- **Auto-routing for Papyrus:** the web UI now auto-routes Papyrus edges after moves and drops, as it does for
  Capella, because the Papyrus puppet now has `/notation` and `/autoRoute`.
- **Live diagrams:** a diagram re-renders while a script builds it (renders are throttled, not debounced). A diagram
  that has disappeared is closed with a notice. The view fits once per diagram, when that diagram's map has arrived.
- **Tool names:** the context menu's notes, tips and confirmations name the tool (Papyrus or Capella).
- **Exports:** Papyrus SVG exports are cropped to the diagram's frame (a SysML frame, an Interaction or a state
  machine) plus 6 px, instead of to every top-level figure.
- **Fonts:** Papyrus labels use Google's Croscore fonts 1.31, Arimo and Cousine (Arial's and Courier New's metrics),
  instead of Liberation. A style sheet that names "Liberation Sans/Mono/Serif" gets the metric twin, so label sizes
  stay the same. The SVG export embeds Latin WOFF2 subsets of the fonts it uses, so a viewer without them draws the
  same runs.
- **Diagrams tab:** the filter stays at the top while the list scrolls.
- **Backend connections:** the backend no longer keeps connections to the puppet alive. A reused connection waited
  about 40 ms per request for a delayed ACK.

### Fixed

- **Headless saves:** Papyrus no longer logs a `NullPointerException` on every `/save` in headless sessions,
  including those created by `/sample`. An outside change to an open model's file is reported as an interaction.
- **State sizes:** dropping elements no longer shrinks states to 10 px. Dropping a composite state no longer adds
  invisible duplicate region views.
- **Pseudostate names:** they no longer start with Papyrus' leading blank.
- **Sequence diagrams scale:**
  - Papyrus' grid policy no longer stalls the UI thread past 60 s after a few sequence diagrams;
  - `/save` no longer triggers a Sirius reload of every saved file.
- **Import dialog layout:** the expression fields' phone-width CSS block no longer swallows the rules after it, which
  had left the import dialog without layout on desktops.

### Licensing

- **Adapted files:** four source files of the Papyrus puppet are adapted from DB InfraGO's EULYNX Papyrus plugin
  (Apache-2.0): `WrapGuardLabelEditPart.java`, `TextReferences.java`, `DiagramFrameEditPart.java` and `FrameOps.java`.
  Each keeps their copyright line and says what was changed; `REUSE.toml` names both holders, and `NOTICE` reproduces
  their notice. Other files share only the plugin's annotation formats.
- **Fonts:** the Papyrus image's fonts are Croscore 1.31 (Arimo, Cousine, Tinos; Copyright Google Inc.) under the
  Apache License 2.0, pinned by checksum. The SVG subsets keep the fonts' names and all name records (copyright,
  trademark, licence), and the build refuses a font whose licence declares a Reserved Font Name.

### Known limitations

- **Context menu:** `/menu` offers no relationships, New Sirius Diagram, New Table, cut/copy/paste or other
  dialog-driven commands.
- **Not implemented:** `/pin`, `/toolTargets`, `/reconnect*` and `/directEdit` are still missing for Papyrus.
- **Sequence diagrams:** execution specifications that are not in the model are not created, and a message cannot be
  drawn with a palette tool (use `/sequenceViews`).
- **Imports:** one import job runs per session, and no importer ships with benchwrap.
- **Smoke test:** `smoke_papyrus.py` does not exercise the new routes. They are covered by the stress test and
  manual checks.
- **Outside changes:** a change to an open model's file made outside the puppet is reported, but not reloaded.

## 0.3.0

The first public release: see https://github.com/vik-works/benchwrap/releases/tag/v0.3.0.
