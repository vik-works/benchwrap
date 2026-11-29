<!--
SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)

SPDX-License-Identifier: Apache-2.0
-->

# BenchWrap: Capella as a headless RPC puppet

Spike: run Capella with no human screen (Xvfb only, no xpra/desktop), drive it over HTTP, get diagrams back as SVG.
Later, apply ELK layouts back into the Sirius/GMF notation and iterate.

## Layout

The repository is a shared core plus one part per modelling tool, so it can be split into `benchwrap` (core) and
`benchwrap-<tool>` repositories (`git filter-repo --path core/ --path tools/<tool>/` plus the root files).

```
core/puppet/                 OSGi bundle benchwrap.puppet.core: the tool-independent puppet (HTTP server, UI-thread
                             queue, JSON, change feed, per-user undo, search, properties, icon cache) and its Tool SPI
core/app/backend/            FastAPI (uv): proxies the puppet, runs ELK (warm elkjs); loads tools/*/adapter/*.py
core/app/frontend/           React + Vite UI: lazy model tree, diagram list, SVG with hit-test overlay, properties
core/app/router/             elkjs edge router helper (node)
core/lobby/                  demo lobby (uv): model selector, one puppet + backend per model on demand, proxy, reaper
core/docs/puppet-api.md      the puppet HTTP contract
core/scripts/                build-core.sh (core bundle against a tool's plugins), elk_layout.py (notation dump ->
                             ELK graph -> /layout body), check_layout.py, sbom.py, check_third_party.py
tools/capella/puppet/        OSGi bundle benchwrap.capella.puppet (IApplication, Capella routes, Sirius/Capella parts)
tools/capella/adapter/       backend adapter for the Capella puppet
tools/capella/docker/        Dockerfile (Capella + Xvfb + core and Capella bundles), entrypoint, installer, sources
tools/capella/scripts/       build.sh, image.sh, smoke.py, fresh.sh, restart-puppet.sh, roundtrip.sh, agent_eval.py, ...
tools/papyrus/puppet/        OSGi bundle benchwrap.papyrus.puppet (Papyrus/SysML on GMF)
tools/papyrus/adapter/       backend adapter for the Papyrus puppet
tools/papyrus/docker/        Dockerfile (Papyrus + SysML 1.6 + Xvfb + core and Papyrus bundles), entrypoint, installer
tools/papyrus/scripts/       build-papyrus.sh, image-papyrus.sh, smoke_papyrus.py
vendor/                      Capella 7.0.1 / Papyrus 7.1.0 linux x86_64 (downloaded, not versioned)
models/                      sample models (IFE from Capella's samples/; not versioned)
```

## Build and run

```sh
tools/capella/scripts/image.sh                                    # -> capella-puppet:latest (TAG=…, --build-arg XMX=… XMS=… DROPINS=…)
docker run --rm -p 8642:8642 -e PUPPET_MODE=nowindow -v $PWD/models:/models capella-puppet
tools/capella/scripts/smoke.py http://localhost:8642 "/models/In-Flight Entertainment System" out/svg
```

The image build downloads Capella 7.0.1 and its common add-ons (PVMT, DiagramStyler, Filtering, Requirements,
SubsystemTransition) from where their authors publish them, checks each against the checksum pinned in
`tools/capella/docker/7.0.1/sources.txt`, and compiles the puppet against that Capella. `DROPINS=none` or a comma-separated
selection narrows the add-ons. Files already in `vendor/downloads/` are used instead of downloading.

For compiling outside the image (`tools/capella/scripts/build.sh`), unpack the same archive into `vendor/`:
`https://download.eclipse.org/capella/core/products/releases/7.0.1/capella-7.0.1.202503211540-linux-gtk-x86_64.tar.gz`.

## API (spike-grade: query params in, JSON/SVG out)

| | |
|---|---|
| `GET /health`, `GET /stats`, `POST /gc`, `POST /shutdown` | ops |
| `POST /import?path=/models/X` | import an existing Capella project dir into the workspace, in place |
| `GET /models` | workspace `.aird`s and whether a session is open |
| `POST /open?aird=/X/X.aird`, `POST /close?aird=…` | Sirius session lifecycle (workspace paths) |
| `GET /diagrams?aird=…` | representation descriptors (uid, name, kind, targetId) |
| `GET /svg?aird=…&uid=…` | render one diagram via `DialectUIManager.export` |
| `GET /elements?aird&uid` | diagram elements: uid, kind, mapping, target id/type, parent, edge ends, GMF bounds/anchors |
| `GET /tools?aird&uid` | the diagram's real palette (name, label, type, mappings) |
| `POST /tool?aird&uid&tool=…` | run a palette tool: `container=` (node/container tools), `source=&target=` (edge tools), `element=&name=` (direct edit / generic) |
| `POST /delete?aird&uid&element=…` | Capella's own delete (`CapellaDeleteCommand`). `confirm=false`, `dialogs=raw`, `via=sirius` |
| answers on any mutation | `name=` (name prompts), `pick=ids` (element pickers), `confirm=`, `show=ids` / `hide=ids` (Capella insert/remove dialogs) |
| `POST /undo`, `POST /save`, `POST /flushUndo`, `GET /stack` | one user op per undo (housekeeping folded in); save; drop undo history; inspect it |
| `GET /notation?aird&uid` | stored notation + drawn geometry (offscreen figures, absolute diagram coordinates): nodes, ports, edges, external labels |
| `POST /layout?aird&uid` (JSON body) | apply a layout in absolute coordinates: `{"nodes":{uid:{x,y,w,h}},"edges":{uid:{points}},"labels":{id:{x,y}}}` |
| `GET /openEditor?aird&uid` | open the real Sirius editor in the hidden workbench, report every model change it makes on opening |
| `POST /refresh`, `POST /sync` | explicit Sirius refresh / GMF canonical sync (normally automatic, see below) |

Mutation responses list `added` and `removed` diagram elements, `semanticDelta`, and `interactions`: every
question a tool asked and every dialog that appeared, with what the puppet answered.

Every response carries `X-Puppet-Total-Ms`, `X-Puppet-Ui-Queue-Ms` and `X-Puppet-Ui-Work-Ms`. All Eclipse work is marshalled
onto the single SWT UI thread (`Ui.call`), so queue time is the contention metric.

## Modes

- `PUPPET_MODE=workbench` (default): full Capella workbench with an invisible window on Xvfb.
- `PUPPET_MODE=nowindow`: the workbench boots without windows and returns (the same pattern as Capella's
  `ExportRepresentationsCommandLine`). The puppet then pumps its own SWT loop. Startup is faster and the heap is the same.
  **It can't run Capella's UI-backed tools.** Insert/remove dialogs and delete confirmations fail with an NPE (no active
  workbench window), so use workbench mode for anything that mutates.

## Findings so far (2026-11-19, Capella 7.0.1, IFE sample: 20 MB .aird, 119 representations)

| | workbench | nowindow |
|---|---|---|
| cold start to listening | 2.65 s | 1.7 s |
| open IFE session | 3.1 s | 3.1 s |
| live heap with IFE open (after GC) | 190 MB | 188 MB |
| render, warm (31 kinds) | – | p50 37 ms, p95 93 ms |
| render, cold (first load of a representation) | ≤ 0.6 s | p50 59 ms, max 565 ms |

One JVM, several models (`nowindow`, Xms 256m, every diagram of each model rendered once):

| | live heap | RSS |
|---|---|---|
| empty | 76 MB | 713 MB |
| + IFE1 | 149 MB | 1038 MB |
| + IFE2 | 191 MB | 1030 MB |
| + IFE3 | 232 MB | 1143 MB |
| 1000 random renders across the 3 models | +2 MB drift | p50 21 / p95 68 / p99 178 ms |

What this shows:
- Rendering is full fidelity. The SVG is Capella's own figures: styles, icons, border ports, edge labels, and
  sequence diagrams too. Tables (e.g. traceability matrices) export nothing, as expected.
- One JVM can host several models. The fixed cost is about 0.7 GB RSS and each IFE-sized model adds tens of MB. A per-model JVM pool is viable.
- No leak shows up on the read/render path. Mutations haven't been tested yet.
- Idle CPU is effectively zero.

Gotchas found:
- **nowindow hang.** A closed workbench leaves its `UISynchronizer` on the `Display`, and every later `syncExec` blocks forever.
  The fix is `display.setSynchronizer(new Synchronizer(display))`.
- **Modal dialogs.** The Capella/IDE advisor's error handler can open modal dialogs, which would hang an invisible UI thread.
  The advisor overrides `getWorkbenchErrorHandler` and `preShutdown`.
- **Launcher arguments.** `-vmargs` on the launcher command line replaces `capella.ini`'s VM args, so puppet settings come from env vars.
- **Fonts.** The SVG text uses `font-family='Dialog'` etc. Label metrics are computed with the container's fonts, but
  the browser renders with its own. Pin and ship the same font in the webapp (or embed it), or labels will overflow.
- **Text in the SVG** is `<text>`, and only the root carries `diagram:semanticRoot`. Per-element semantic ids are not
  emitted by default, so clickable elements need a mapping (`ExportFormat.setSemanticTraceabilityEnabled`, untested).

## Spike 2b: mutations through real Capella tools (2026-11-20, workbench mode)

`tools/capella/scripts/mutate.py` drives the IFE PAB through tool calls on the editing domain, exactly as the editor does
(`IDiagramCommandFactory`, Capella's command stack, Capella's own Java actions):

| step | result |
|---|---|
| create Node PC at root (`node.pc`) | ok, ~100–400 ms, GMF view created immediately (no editor needed) |
| rename via the diagram's direct-edit tool | ok: Capella renames Part *and* PhysicalComponent |
| deploy Behaviour PC into the new node | ok |
| physical link between nested node PCs in different parents, no ports | ok: Capella creates both ports and the link (3 semantic objects) |
| insert/remove (`deployed.node.pcs`) | Capella's Transfer Dialog opens. With no answer it is cancelled and its choices are reported (ids); with `hide=`/`show=` it is answered and applied |
| delete | Sirius delete is a deliberate no-op in Capella's odesigns ("No delete", precondition false). Capella's `CapellaDeleteCommand` works. Its confirmation is answered through the protocol, or with `dialogs=raw` the real "Confirm Deletion" dialog is caught and cancelled by the watchdog |
| undo | step by step back to the start. The final SVG has the same drawing primitives as the initial one; only the z-order of a few edges differs |
| save → new JVM → reopen | changes persist, reload and render. The `.capella` diff is exactly the new objects |

Mechanisms the puppet had to add (each was a real failure first):
- **Dialog watchdog** (`Ui`). While a call is running, modal shells are inspected from the nested event loop.
  Known Capella dialogs are answered (`CapellaDialogs`); the rest are recorded and closed. A stuck UI thread
  times out with its stack trace instead of hanging.
- **Headless `UICallBack`.** Name prompts, element pickers and confirmations are answered from request parameters, and
  every question is recorded.
- **The puppet owns refresh.** With no editor open, nothing refreshes diagrams after model changes: a deleted node
  stayed on the diagram with a detached target. Every mutation now bumps a change counter, and a diagram is refreshed
  and canonically synced lazily before it is mutated, rendered or inspected.
- **Undo needs care.**
  - The operation history keeps 20 operations per context unless an editor raises it, and the oldest user operations
    fell off silently. The limit is now set on open (`puppet.undoLimit`, default 500).
  - Housekeeping commands are labelled `puppet: …` and are undone together with the user operation they belong to.
  - Capella's no-op and cancelled commands still push "Do Command" entries, and the session-open itself leaves one.
- **Insert/remove re-adds lose layout.** A re-shown element comes back at (0,0) with auto size.

Persisted notation (input for spike 3):
- New views are saved with an empty `Bounds`, meaning x=0, y=0 and auto size (`-1`).
- Auto-created ports sit at x=-2, y=0, the parent's top-left corner.
- New edges get computed `RelativeBendpoints` and centred `IdentityAnchor`s, so they draw as straight diagonals.
- **Font:** new views are stamped `fontName="Sans"` (the container default). All 8,848 existing IFE views say
  `Segoe UI`. Pin GMF's default-font preference, and a metric-compatible font, in the image, or models get mixed fonts
  and label metrics differ.
- **Line endings:** the puppet saves LF; the sample ships CRLF. Normalise in git or set a save option.

Memory under mutation (`tools/capella/scripts/soak_mutate.py`, a cycle is create + link + 2 renders + 3 Capella deletes;
elements stay at 129):

| finding | status |
|---|---|
| every export leaves an operation in Eclipse's **global** operation history (offscreen GMF `DiagramCommandStack` context), pinning model/notation objects | **fixed**: render contexts are disposed after export, and `/flushUndo` also disposes the global history |
| deleted semantic objects and their GMF views stay reachable while the session is open (~23 KB per cycle; Sirius `DNode`s are released). Retainer not yet identified | bounded: released on session close |
| after close, the notation of the **last rendered** session stays reachable (~20k GMF nodes for IFE). It doesn't accumulate across cycles, and `DiagramEventBroker.stopListening` doesn't release it | bounded: one session |

Implication for a pool: recycle sessions after save, and recycle JVMs after N hours or edits (startup is about 3 s
and open about 3–4 s). Root-causing the two remaining retainers needs a heap-dump path analysis (MAT).

Cycle latency (6 calls incl. 2 renders): p50 236 ms, p95 397 ms. Without renders: p50 124 ms.

## Spike 3: ELK layout write-back (2026-11-20)

**Result: works, and the exit test passes.** The ELK layout goes into the Sirius/GMF notation. A new JVM then opens
the diagram in the real `DDiagramEditorImpl`, the same editor desktop Capella uses. The editor makes no change to the
stored layout, the session stays clean, and saving gives a byte-identical file. This also holds after headless
mutations (`MUTATE=1 tools/capella/scripts/roundtrip.sh`): a new Node PC created at (0,0) with auto size, a deployed Behaviour PC,
and a link between nested PCs with ports Capella auto-created.

Pipeline (`tools/capella/scripts/roundtrip.sh`):

1. `GET /notation` builds offscreen edit parts (the ones the SVG export builds) and reports, per element, the stored
   Bounds and the geometry the figures draw.
2. `core/scripts/elk_layout.py` builds the ELK graph from that dump.
   - It is 1:1 with the Sirius structure: containers become ELK children, border nodes become ELK ports, and edges
     keep their ends.
   - It runs on elkjs 0.12.0 (a warm node process, `core/app/router/elk.mjs`) with the layered options
     capellambse-context-diagrams uses.
   - Label sizes are the drawn ones, measured in Open Sans 10 (install `fonts-open-sans` for exact sizes; without
     it fontconfig substitutes, e.g. Noto Sans, and boxes shift by a few pixels).
3. `POST /layout` writes absolute coordinates back into the notation.
4. Save, start a new JVM, `GET /openEditor`, save, diff.

What it takes, in order:

- **Use the Sirius diagram's structure, not `auto_layout`.** contextdiagrams' `Diagram.auto_layout` ids are semantic
  UUIDs, which match (Sirius containers target Parts, which resolve to Components). Its graph is a different diagram,
  though: it adds wrapper nodes ("IFE System", "IMPLEMENTATION PCs", parent components) and leaves out the 21 1×1
  ComponentPorts. Its positions can't be written back 1:1. Reuse its runtime and options, not its graph.
- **Measure coordinate frames, don't hard-code them.** A node's Bounds are relative to its parent's content frame, and
  a border node's are relative to the parent figure's top-left corner. The puppet measures each frame on the real
  figures: for every node, drawn position minus stored position equals the measured frame offset. That is (0,0) at
  the top level, (5,6) inside containers, and the parent's corner for ports. Header heights and insets therefore come
  from Sirius, whatever the odesign.
- **Ask ELK for root coordinates.** ELK reports edge points relative to the edge's computed container (the lowest
  common ancestor of its ends), not to where the edge was declared. `json.edgeCoords=ROOT` fixes that.
- **Snap to integers in absolute space.** Sirius stores ints. Rounding each relative value instead lets errors add up
  through the nesting.
- **Let Sirius settle the ports.** Sirius' border locator decides where a port is drawn: left and top ports 2 px
  outside the parent's edge, right and bottom ports flush inside. The puppet measures where it draws each port and
  writes that back, as an interactive drop does, so stored and drawn geometry agree (20 of 58 ports moved 2–3 px).
- **Clip edge ends.** GMF clips each end of a straight edge to the face of the port that looks at the next point. The
  puppet clips the same way and stores identity anchors relative to the final port boxes. Stored and drawn edge points
  then agree to 0 px.
- **Probe labels instead of re-implementing locators.** Labels are stored as offsets from a reference point GMF
  computes (an edge's midpoint, a port). For edge labels the offset is in a frame rotated with the edge segment, so a
  plain translation diverged on vertical segments. The puppet measures each label, shifts its offset by (+100, 0),
  measures again, and solves the rotation and scale exactly. All labels land at ELK's position (0 px).
- **Keep Sirius from arranging.** After a canonical sync, Sirius queues newly created views in the in-memory
  `SiriusLayoutDataManager`. The next offscreen export or opened editor in the same JVM then arranges them; nothing
  is persisted. The puppet now syncs with `storeViewsToArrange(false)` (`-Dpuppet.siriusArrange=true` restores
  Sirius' behaviour), so layout belongs to ELK alone.

What changes in the file (CR/LF normalised; the puppet writes LF):
- exactly 100 `layoutConstraint` Bounds
- 21 × (`bendpoints`, `sourceAnchor`, `targetAnchor`)
- 10 label offsets
- the diagram's `changeId`

All `xmi:id`s are kept, because objects are edited in place. Undo: one `/undo` reverts a whole layout (the settle and
label steps are "puppet:" housekeeping).

Numbers (IFE PAB, 100 nodes/ports, 21 edges, 10 labels):

| step | warm |
|---|---|
| `/notation` | 50–75 ms |
| elkjs | 27 ms (once its process is warm) |
| `/layout` | 180–250 ms (four offscreen figure passes) |
| `/svg` | 80–120 ms |
| full re-layout cycle | about 0.4 s |

Soak: 150 applies plus 30 renders grew the heap from 167 to 202 MB. All of that was undo history (600 entries at
limit 500); after `/flushUndo` it was 159 MB. No leak on the layout path.

`/openEditor` caveats:
- It pumps the SWT loop on the UI thread for `settleMs`, so other queued requests can run nested. Fine for a test
  endpoint, not for the pool.
- Opening the editor records 15 transient changes (`UIState.toolSections`, `DSemanticDiagram.hiddenElements`), exactly
  as for the untouched sample. Neither marks anything dirty.

Not done yet:
- A check by a person in a real desktop Capella (xpra). The automated proxy runs the same editor and the same code in
  a fresh JVM, but no person clicks in it.
- Layout quality and constraints: ELK options are contextdiagrams' defaults; "user constraints back into ELK" isn't
  wired up.
- Diagram kinds other than PAB: compartments/regions, list containers, bordered containers with nested ports, edges on
  edges, notes and text.
- Non-orthogonal edges for label probing (the solve is general, only tested on orthogonal routes).

## UI: "seeing is believing" (2026-11-20)

```
tools/capella/scripts/fresh.sh pm-app 8642 workbench   # puppet on a scratch copy of IFE
core/app/dev.sh                               # backend :8710 + frontend :5173 -> http://localhost:5173
```

- **Model tree:** loaded lazily, one `GET /tree?id=` per expanded level, paginated at 200 with "load more". Each item
  carries a child count. Representations hang under their target element, as in Capella's project explorer. On a
  drill-down step the puppet spends under 1 ms of UI-thread time, and ids resolve in O(1) through the resources' XMI id
  maps, so this scales to large models. A "Diagrams" tab lists all diagrams grouped by kind, with a filter.
- **Diagram:** the puppet's SVG shown as an image, with an overlay from `GET /svgmap` (figure geometry cropped exactly
  like the export: GMF's `DiagramImageUtils.calculateImageRectangle`, 10 px margin; its size matches the SVG viewBox).
  The SVG needs no element ids. Hit-test order: ports, edges, then the innermost node. Wheel zooms, drag pans.
- **Selection both ways:**
  - **Diagram click:** selects the semantic object (a Part resolves to its Component, as in Capella), reveals it in
    the tree (loading only the pages on its path) and shows its properties.
  - **Tree selection:** highlights every view of the object on the open diagram.
- **Properties:** `GET /object?id=` returns the containment path (breadcrumb), non-derived attributes, and references
  including derived ones. Reference chips and breadcrumb entries select their target and reveal it in the tree.
- **Icons:** the same as Capella's Project Explorer, because the puppet asks Capella's own `CapellaNavigatorLabelProvider`.
  Each distinct image is encoded to PNG once and served at `/icon?key=<content hash>` as immutable, so identical
  icons are sent once. Every diagram shares one icon, because Sirius picks a diagram's icon by representation type.
- **Description:** Capella's rich-text HTML, sanitised with DOMPurify. `/object` resolves every `hlink://<id>` in it
  to an element, a diagram (the id can be a descriptor uid or the diagram's own uid) or "missing". Links become
  in-app navigation with the target's icon. Images (`<project>/images/x.png`) come through `/file`, which serves image
  types only, from open projects, with no `..`; if the project was renamed it falls back to the model's own project.
  Rich-text attributes are exempt from the 2,000-character truncation that applies to other attribute values.
- **Explorer structure and filters:** the tree is Capella's Project Explorer, not raw `eContents`.
  - **Structure:** the puppet runs Capella's `CapellaNavigatorContentProvider`. The Project node is skipped under the
    `.aird`, Parts get implicit views, representations hang under their targets, and Sirius viewpoint folders appear.
    Non-model nodes get stable synthetic ids `x:<hash>`.
  - **Filters:** the Explorer's own filter service (`NavigatorContentServiceFactory` for `capella.project.explorer`):
    66 user-facing filters (35 active by default) plus internal always-on ones (`visibleInUI=false`), including any
    an add-on contributes. `/treeFilters` lists them. `/tree?filters=` takes the active set (absent means Capella's
    defaults). Child counts are filtered (unfiltered above 2,000 children), and each level reports how many it hides.
  - **Reveal:** `/object` returns a `treePath`, the containment chain reduced to real Explorer nodes, with the filters
    hiding each step. Reveal goes as far as the nearest visible ancestor, and a non-modal notice offers "Show it
    (disable filter)", like Capella's Show in Project Explorer. It's a notice, not a dialog, because diagram clicks
    land on filtered ports and links all the time. The properties header has an explicit "Show in tree" button.
  - **Filter menu:** the ⧩ button next to the tree tabs (orange when not Capella's defaults), with "Capella defaults" and
    "Show everything". The choice is remembered per browser; Capella keeps it per workspace.
- **Semantic browser:** a section of the properties panel computed by Capella's own Semantic Browser. `/browse?id=` runs
  the same content providers its view uses (`SiriusSemanticBrowserContentProviderFactory`: Referencing / Current /
  Referenced), so categories and queries are Capella's ("Deployed Physical Components", "Involving Capabilities",
  "All Related Diagrams", ...), including any an add-on contributes. It returns one level: categories and
  sub-categories with their elements. About 25–55 ms on IFE, loaded alongside the properties. Clicking an element
  browses to it (select, reveal, properties); clicking a diagram opens it. Raw EMF references moved to a collapsed
  "EMF references" section.
- **Properties sections:** Description, Attributes, Semantic browser, EMF references, and "Diagrams of this element"
  (the diagrams whose target is the element). Each one collapses, and the state is remembered per browser.
- **Project name:** `tools/capella/scripts/fresh.sh` no longer renames the scratch copy's project to `IFE`. Workspace-relative paths
  (Sirius image styles, rich-text images) contain the project name, and the rename showed actors as "Image not found".
  The model is now `/In-Flight Entertainment System/In-Flight Entertainment System.aird`.
- **ELK layout / Undo:** the button runs notation, then ELK, then `/layout` on the open diagram in about 0.3–0.5 s,
  then re-renders. One Undo reverts the whole layout.

ELK write-back ran without errors on every non-sequence diagram kind in IFE: 27 kinds (OAB, OEBD, SAB, SDFB, LAB,
LDFB, PAB, PDFB, breakdowns, class diagrams, mode/state machines, functional chains, EPBS, ...), each 110–490 ms.
Only the PAB has been through the editor round trip.

Seen on the LAB, all layout-quality issues rather than write-back risks:
- Notes and text aren't moved (they are GMF-only views, not diagram elements).
- Some edge labels wrap, because they keep their old drawn width.
- Breakdown diagrams get ELK's left-to-right default instead of top-down.

## Multiplayer M1: live change feed (2026-11-20)

Goal and plan: one live puppet session per model, edits serialised through one queue, presence, git as the historian
(see the memory notes and the discussion). M1 is the base: every client sees every change.

- **Puppet `ChangeFeed`:** a post-commit `ResourceSetListener` per open session. A request is tagged on the HTTP
  thread (route, `X-Puppet-User`, `X-Puppet-Client`), and the tag is carried onto the UI thread. All transactions of
  one request become one entry: an ELK apply is 4 transactions, a tool plus its refresh is 2. Each entry has a global
  `seq`, its time and tag, the touched semantic objects with their features, the tree levels to reload (the parent of
  each touched object, plus the object itself when a containment changed), and the affected representations (GMF
  views or Sirius elements mapped to their descriptor uid).
  - Transactions from read-only routes (the lazy refresh during `/svg` and similar) are not published, so a render can
    never trigger another render.
  - `/changes?since=&timeoutMs=` is a long poll on an HTTP thread. A client ahead of the puppet's `seq` gets an
    immediate `reset`, which means the puppet restarted.
- **Backend:** one upstream long-poll task, fanned out to every browser over SSE at `/api/events`, with a heartbeat. It
  survives puppet restarts by broadcasting a reset. Mutating calls pass the tab's `X-Client-Id`.
- **UI:** each tab has an id; footer shows a "● live" indicator and the last change ("#4 tool by viktor · 2 objects, 1
  diagrams"). On each event:
  - The open diagram re-renders, debounced, when the event names it or touches anything shown on it. The tab's own
    ELK and undo already re-render, so their events are skipped.
  - The properties and semantic browser refetch when the selected object was touched.
  - The loaded tree levels in `treeParents` reload.
- **Measured with two browser contexts:** A's ELK reaches B's diagram in about 0.7 s, including the re-render. A rename
  through the puppet as user "viktor" reaches B's properties, tree row and diagram label in about 0.23 s.
- **Save and commit cost on IFE:** save takes 180–330 ms (only dirty resources are written), and `git add` plus commit
  of the 20 MB `.aird` takes about 140 ms with a clean 84-line diff. A commit per operation is realistic. A
  capellambse-style serializer is not needed at this size; revisit for much larger models (fragments and EMF save
  options first).

## Multiplayer M2: identities and presence (2026-11-20)

- **Identity:** a display name chosen once per browser (a "Who are you?" dialog), with a colour derived from the name,
  so a person looks the same in every tab. It is sent percent-encoded as `X-User`, passed to the puppet as
  `X-Puppet-User`, and decoded again in the feed. Change entries carry the person: "layout by Anna Müller". Real
  authentication later comes from the deployment's identity provider; the backend currently trusts the header.
- **Presence lives in the backend, not the puppet.** Per tab it holds the user, the open diagram, the selection
  (id and name) and when they joined.
  - **Updates:** clients POST `/api/presence` on every move and as a 10 s heartbeat.
  - **Leaving:** a tab is gone 35 s after its last heartbeat, or immediately when its SSE stream (`?client=`)
    disconnects.
  - **Broadcast:** full snapshots go over the same SSE stream as model changes; a new subscriber gets one right away.
  - **Pointers:** `/api/cursor` events (client-throttled to about 12 per second) are relayed but not stored.
- **UI:**
  - **Header:** an avatar per person, with diagram and selection in the tooltip. Clicking one *follows* that person
    (opens their diagram, selects and reveals their element). Clicking your own avatar renames you.
  - **Diagram:** other people's selections are dashed outlines in their colour with a name tag, and their pointers
    are coloured arrows with names. Both are drawn in the hit-test overlay, so they line up with the SVG at any zoom.
  - **Tree and Diagrams tab:** coloured dots on rows that someone has selected or open.
  - **Properties:** avatars plus "also has this selected".
- **Tested with two browser sessions (Anna, Bob):** Anna saw Bob's avatar, selection outline and pointer. Anna's ELK
  layout reached Bob attributed to "Anna Müller". Following Bob worked. Bob's avatar disappeared within 2 s of
  closing his tab.

## Multiplayer M3: property editing through the queue (2026-11-20)

- **Puppet `/set`** (`PropertyOps`): one EMF.Edit `SetCommand` on the session's command stack, so Capella's own
  triggers fire. Renaming a Component renames its Part in the same transaction; the change entry lists both, credited
  to one author.
  - **Types:** values are parsed by EMF's own factory (string, number, boolean); enums by literal name; single
    references by id.
  - **Refused:** derived, unchangeable, transient, many-valued, containment, ID attributes, and read-only resources.
    `/object` returns per attribute `editable`, `kind` and `literals`.
- **Versions:** the change feed records, per object, the `seq` of its last change, and `/object` returns it.
  - **Checked on the UI thread:** `/set` carries `baseVersion`; if the object changed since, the puppet answers 409
    with the current value and who changed it. The check runs inside the serialised UI work, so it is atomic with
    the edit.
  - **No stale overwrites:** an edit can never silently overwrite a change it did not see, whatever path the other
    change took (another tab, a desktop-style client calling the puppet directly, a script).
- **Leases (backend):** element-level, 30 s, renewed every 10 s while an editor is open, and dropped on save, cancel
  or tab disconnect. Broadcast over SSE as `locks`.
  - **On `/api/set`:** an edit is refused with 423 while someone else holds the element.
  - **On `/api/lock`:** a lock request is refused with 409 and the holder's name and field.
- **UI:**
  - **Text fields:** rename in the header (✎); text and number attributes edit inline (click, Enter saves, Esc
    cancels). Checkboxes and drop-downs apply immediately.
  - **Empty attributes:** they can be shown, so e.g. `summary` can be filled in.
  - **Description:** a small rich-text editor (contentEditable: bold, italic, underline, lists). It keeps `hlink://`
    links as they are, shows workspace images through `/api/file`, and saves their original paths.
  - **Others:** see "🔒 Anna is editing name" and get no edit controls.
  - **Conflicts:** a banner ("name was changed by Carol while you were editing to …") with *Overwrite with mine*
    (re-sent against the new version) or *Keep theirs*. The draft stays in the field.
  - **Guards:**
    - An editor keeps the version it started from, so live updates while typing can't hide a conflict.
    - Enter followed by blur doesn't send twice, an unchanged value sends nothing, and a pending conflict blocks
      implicit saves.
    - Blur doesn't save when only the browser window lost focus.
- **Tested in two browser sessions plus a direct puppet client:**
  - Anna's rename shows Bob the lock, then the new name, credited "set by Anna Müller", with the Part renamed too.
  - Anna's description edit appears for Bob live.
  - Carol renames through the puppet while Bob is typing; Bob's save gets the conflict banner, and "Overwrite with
    mine" lands as "set by Bob Builder" on Anna's screen.
- **Not yet:**
  - Undo is still one global stack (M5: per-user undo).
  - References can't be edited in the UI yet (needs a picker).
  - Many-valued features aren't editable.

## Multiplayer M4: git as the historian (2026-11-20)

- **Repo:** the model's working copy is a git repo. `tools/capella/scripts/fresh.sh` creates one on the scratch copy, with a
  `.gitattributes` setting `eol=lf` for `.capella/.aird/.afm`: the sample ships CRLF and the puppet writes LF, which
  would otherwise make the first save rewrite every line. Plus an initial "Import" commit. The backend runs git on the
  host path (`PUPPET_MODEL_DIR`, the directory mounted into the container). In production this belongs next to the
  puppet.
- **Historian** (`core/app/backend/benchwrap/historian.py`): fed by the change feed.
  - **Grouping:** consecutive operations by the same person form a group, closed after `HISTORY_QUIET_S` (1.5 s)
    of quiet or when someone else's operation arrives.
  - **Commit:** for each group it asks the puppet to `/save` (only dirty resources are written), appends every
    operation to `.puppet/journal.jsonl` in the repo, and commits with `--author "<name> <slug@puppet.local>"`.
    The committer is "BenchWrap".
  - **Exact attribution:**
    - `/save` returns the feed `seq` at the moment of saving, read on the puppet's single UI thread, so a commit
      knows exactly which operations its files contain.
    - Another person's operation that slipped into the same save is listed in the commit body and that person
      becomes `Co-authored-by`, never silently absorbed.
    - The author is whoever did the first operation actually included.
  - **Messages** come from details the puppet now adds to each entry: attribute changes with old and new values (rich
    text reduced to plain text, at most 140 characters) and contained elements added or removed, with names and
    types. The element the user acted on comes first (`target`); Capella's side effects follow, e.g. "Rename
    PhysicalComponent “CMU Processor” → “CMU Processor (Anna)” (+1 more)" (the Part). Layouts read "Lay out diagram
    “…”"; undo is a normal commit, "Undo: …". Body: one line per operation with element ids, plus trailers
    `Puppet-Seq: a..b` and `Co-authored-by:`.
  - **Safety:** `/save` and other read-only routes don't publish feed entries, so saving can't trigger more commits.
    A failed commit is broadcast, and the live session carries on regardless.
- **Cost on IFE:** about 60 ms per commit when only the `.capella` changed; about 0.3–0.5 s when the 20 MB `.aird`
  changed (layouts). Diffs stay small because objects are edited in place.
- **UI:** a History tab (git log via `/api/history`) that updates live on `commit` events. Each commit shows the
  author's avatar, subject, age, short hash and diff stat, and expands to the per-operation lines with links to the
  elements and diagrams. The footer shows "⎇ committed 1b2b5d5 · Bob Builder · 62 ms".
- **Not yet:**
  - Branches, push and pull, and the supervised import of desktop or git changes (M5).
  - Exact per-person commits even under sub-second interleaving would need the puppet to save at each change of
    author (about 250 ms of the UI thread each). Today such a case becomes an honest co-authored commit.
  - Per-user undo (M5).

## Multiplayer M5: per-user undo, push, importing outside work (2026-11-20)

**Per-user undo** (`UndoOps`, puppet `/undoMine`, the UI's "Undo mine" button). It picks the caller's latest
operation that is not itself an undo and not already undone, then:
- **Refuses** if a later operation by someone else touched the same elements or diagrams ("changed since by Bob
  Builder (#5)"). An operation that was undone, together with its undo, cancels out and no longer blocks.
- **Stack undo** if it is the latest operation overall. Anything can be undone this way: layouts, creations,
  deletions.
- **Exact inverse** otherwise, if it consists only of attribute or single-reference sets. The change feed keeps the
  real old values in memory per operation, not the 140-character previews. The inverse runs as a new
  `CompoundCommand` of `SetCommand`s and names the operation it undoes.
- **Refuses** otherwise: a structural change buried under other people's work needs an explicit revert.
- **History:** every undo is an ordinary operation and commit ("Undo: …"), so history stays linear.

Tested: an independent older change is undone by inverse; an undo is blocked by a later overlapping edit; the
latest change is undone from the stack, which then unblocks the earlier one; a buried layout is refused; "nothing
of yours to undo".

**Push:** `fresh.sh` adds a bare `origin` (standing in for the team's shared remote, e.g. on GitLab). The historian
pushes after every commit (about 40 ms locally). Failures are broadcast and retried with the next commit; the live
session never waits for the remote. The History tab shows `⎇ main → origin ✓ in sync`, or what is still to push or
incoming.

**Importing outside work** (`ImportOps`, `/api/branches`, `/api/import/preview`, `/api/import/merge`):
- **Source:** work done on a branch outside the live session (desktop Capella, scripts). `tools/capella/scripts/desktop_branch.py`
  simulates it with capellambse as "Eve Desktop": rename, rich-text description, new component, and a rename that
  collides with a live edit. capellambse's save gives an 11-line diff.
- **Preview:** the backend fetches and writes the incoming and merge-base `.capella` outside the repo. The puppet
  runs a 3-way EMF Diff/Merge comparison with Capella's own `CapellaScope` and match, diff and merge policies:
  target is the live session, reference the branch, ancestor the merge base.
  - Scopes must be `load()`ed explicitly, otherwise everything looks like a live-only change.
  - A change counts as incoming when `presenceRole == REFERENCE` XOR `isAlignedWithAncestor()`.
  - Implied differences (containment, order, the old side of a single value) are folded away.
  - On IFE it found exactly Eve's 5 changes and flagged the CMU name conflict; 6 live-only changes were kept out.
    It took about 0.3–0.4 s.
- **Import:** the chosen changes are merged in one transaction through the queue (conflicts are off by default),
  attributed to the importing user, and committed by the historian ("Import 5 changes from desktop/eve"). After that
  commit is written, the branch is recorded as merged with git plumbing (`commit-tree` with two parents and
  `update-ref`, which never touches the working tree; `merge -s ours` failed with "stash failed"). Then it is pushed,
  so the next import from that branch starts from the right base.
- **UI:** "Incoming work" at the top of the History tab: branch, author and commits, then Review with checkboxes,
  ⚠ conflicts unchecked by default, and element links, then "Import N selected".
- **Limits:** semantic model only (diagram layouts on the branch aren't imported; diagrams refresh from the merged
  model). Fragments and libraries are untested. A conflict is either taken or left; there is no "take theirs into
  live" UI yet.

Backend restarts: `core/app/backend/restart.sh` (two historians would commit twice; it kills by an anchored command line,
so it never matches the calling shell).

## Palette and diagram editing (2026-11-20)

Capella's palette in the browser, plus moving, resizing, renaming on the diagram, deleting, and creating new diagrams.
Same posture as before: Capella and Sirius decide everything, the puppet only says which tool and where.

- **Palette** (`/palette`, `PaletteOps.palette`): the puppet runs Sirius' own `ToolManagement.updateTools`, the same
  `UpdateToolRecordingCommand` the desktop editor runs when it opens. So sections, tool groups, layer activation and
  Capella's tool filters (mono-part / multi-part, "Reuse …") come out exactly as on the desktop. Labels go through
  Sirius' `MessageTranslator` (odesigns carry NLS keys such as `%pa.pab.physical.link`). Icons come from Sirius'
  `PaletteImageProvider` (an internal class: a tracked touchpoint) and are served like the tree icons.
- **Where a tool applies** (`/toolTargets`): for every element on the diagram, plus the background, the puppet builds the
  tool's command and asks `canExecute()`, after the editor's own guards (`NodeCreationDescriptionQuery.canCreateIn`,
  `EdgeCreationDescriptionQuery.isValidAsSourceElement` / `canBeAppliedOn`). So the odesign preconditions and
  Capella's rules decide, not us. This takes 0–7 ms per tool on the IFE diagrams. Edge tools check twice: valid
  starts first, then, once a source is picked, valid ends.
- **Creating at the click point**: `/tool` with `x,y` in absolute diagram coordinates. Sirius creates the element and
  its view, and the puppet then places the new top-level view there (`LayoutOps.apply`, labelled `puppet: place`).
  It is one request, so it is one change-feed entry, one commit, and one undo that takes creation and placement back
  together.
- **Capella's dialogs**: "show/hide" tools open Capella's transfer dialog (`TransferTreeListDialog`). The first run
  reports its available and shown elements, with icons, and cancels. The browser shows a picker, and the second run
  answers with `show`/`hide` ids. `CapellaDialogs` then presses the real buttons, so Capella's own handlers apply the
  result.
- **Edits on the diagram**:
  - `/move`: drag the selected element, or resize it with its corner handle.
  - `/directEdit`: F2 or double-click runs the mapping's `labelDirectEdit` tool (Capella renames the Part along with
    its component). It respects property-editor locks: 423 if someone else is editing that element.
  - `/delete`: Delete opens a dialog with "Remove from diagram" or "Delete from model" (Capella's
    `CapellaDeleteCommand`, with its cleanup). On a mono-part diagram the history names the component, not the Part.
- **New diagrams**: `/diagramKinds?id=` (Sirius `getAvailableRepresentationDescriptions` plus `canCreate`) and
  `/createDiagram` (Sirius `CreateRepresentationCommand`, which runs the odesign's initial operation; Capella-style
  name such as "[PAB] IFE System"). In the UI this is "+ New diagram…" under "Diagrams of this element".
- **Housekeeping fixes**:
  - A tool whose dialog was cancelled still put an empty command on the stack, so a later stack undo would have
    popped it instead of the user's operation. It is now taken off again (`noop`).
  - `isLatest` now treats stack-undone operations as gone, so you can undo several of your own steps in a row.
- **Multiplayer for free**: palette edits go through the same queue, change feed and historian. Another user's view
  re-renders by itself, in about 1.7 s end to end in the test. Commits read like "Add PhysicalComponent “PC 4” to “IFE
  System”", "Move elements in diagram …", "Create diagram “[PAB] IFE System”".

Not yet:
- Selection-wizard tools (`SelectionWizardDescription`, `PaneBasedSelectionWizardDescription`); none in the PAB/LAB
  palettes.
- Edge reconnect and bendpoint editing; drag-and-drop from the model tree onto a diagram (Sirius drop tools).
- Multi-selection.
- Sequence diagrams: editing is off there, because they need Sirius' sequence layout rules.

## Placement, re-allocation and computed edges (2026-11-21)

The division of labour: **people decide meaning and placement, the machine draws the lines.** No manual bendpoints.

- **Drag to re-allocate** (`/dropTargets`, `/drop`, `DropOps`): dragging the selected box into another container
  runs Capella's own drop tools (`ContainerDropDescription`). The puppet chooses the tool with Sirius' best-tool
  lookup (drag source, old and new container), so moving a function into another component re-allocates it, as on
  the desktop. While dragging, the containers that accept it are outlined. Releasing over a child box drops into the
  nearest container that accepts it. Dropping in the box's own container is a plain move. The lookup helper is
  internal Sirius API (`DDiagramElementContainerWithInterpreterOperations.getBestDropDescription`): a tracked
  touchpoint.
- **Drag from the model tree** onto a diagram: the same drop tools, with source `PROJECT_EXPLORER` (HTML5
  drag-and-drop; `dnd.ts` lets the diagram show targets while hovering).
- **Reconnect edges** (`/reconnectTargets`, `/reconnect`): a selected edge shows handles at both ends; drag one to
  another element. The tool choice replicates the editor's private `getBestTool` with public pieces (reconnection
  kind, `TaskHelper.checkPrecondition`, `ReconnectEdgeDescriptionQuery.isEndAuthorized`).
- **Pins are Sirius pins**: moving or resizing a box pins it (`PinHelper`: KEEP_LOCATION, KEEP_SIZE, KEEP_RATIO), so
  the desktop's pin badge and Arrange All agree with us. Finding: desktop Capella pins whatever was placed by hand,
  so older diagrams come mostly pinned (32 of 50 elements on the test PAB; about 7,000 constraints in the IFE
  `.aird`). Hence the "pinned" chip on the selection and "Unpin all (N)" next to Fit.
- **Edges are computed** with libavoid (the router ELK uses for "keep the boxes, route the edges"), via
  [libavoid-js](https://github.com/Aksem/libavoid-js) 0.4.5 (LGPL-2.1, used unmodified as a separate npm module) in
  a long-lived node process (`core/app/router/route.mjs`, line protocol like elkjs):
  - **Ports**: attach on the side facing away from their component, or inward when the other end is inside the same
    component (Capella's internal physical path links).
  - **Nesting**: boxes containing an edge's end are not obstacles for that edge.
  - **Shared pins**: connection pins are made non-exclusive; libavoid pins are exclusive by default, which silently
    broke the second edge on a port.
  - **Speed**: 13 edges in 17–22 ms.
- **After every gesture** (create, move, resize, drop, reconnect) the backend re-routes only the edges attached to
  what it touched, including ports of containers that grew. Hand-made routes elsewhere stay. This runs as an
  `/autoRoute` request marked auxiliary: it lands in the same commit, and per-user undo takes it back together with
  the gesture (stack housekeeping, `puppet: route`).
- **"Route edges"** re-routes every edge around the boxes as they are, as one undoable operation.
- **Containers make room**: a placed box that does not fit grows its containers right and down, and the boxes to
  their right and below shift along, level by level. This happens in the same command, so it is one undo step.
- **ELK respects pins**:
  - A pinned box stays.
  - Its containers stay, or it would leave its frame.
  - Inside a box that keeps any child, all children stay.
  - Kept boxes keep their ports.
  - ELK only re-arranges subtrees that are entirely unpinned, which move along with their kept container.
  - Unpinned top-level boxes take ELK's place, pushed clear of kept ones.
  - Edges touching kept boxes are routed by libavoid instead of ELK.

  On a mostly pinned desktop diagram ELK therefore only re-routes. "Unpin all" then ELK gives a full re-layout.
- **History** reads like the gesture: "Move PhysicalFunction “Decode Video Packets” into “PVDU Audio Decoder”",
  "Reconnect PhysicalLink “BUS connector” to “PP 3”". The puppet publishes a one-line `summary` per gesture, and
  auto-routes are folded into the subject.
- **Background**: the canvas is unbounded (the export is cropped to content). When the crop origin moves because
  content grew left or up, the view pans by the same amount, so the drawing stays put on screen.

- **Selecting**: a toolbar along the top of the diagram has ✋ Pan / ⬚ Select (H / V; hold Space to pan in any mode),
  Fit, a sheet toggle (the drawing on a white page, or bare on the infinite canvas; remembered per browser), zoom
  (click for 100%), "Auto layout" (ELK, pins respected), "Route edges" and "Unpin all". Icons are Lucide
  (`lucide-react` 1.67.0, ISC). In Select mode a drag on the background draws a selection rectangle. In either
  mode, Ctrl/⌘/Shift+click adds or removes a box and Ctrl/⌘/Shift+drag draws a rectangle. A multi-selection gets
  "Unpin N" / "Pin N" in its bar. Clicks near an edge that crosses a box select the box.

Limits:
- Notes and texts are GMF-only views (not Sirius elements): ELK does not see them, so they can overlap.
- "Make room" only pushes right and down.
- Edge labels keep their GMF offset after re-routing (no label placement for libavoid routes yet).
- Moving a multi-selection together, and deleting several elements at once, are not done (it is used for pinning).

## Notes, and a safe subset for sequence diagrams (2026-11-21)

- **Notes and texts** are GMF-only views (no model element), addressed as `gmf:<xmi:id>` (`NoteOps`).
  - They are listed in `/svgmap` with their text, and note attachments are listed as edges.
  - Edits: `/noteCreate`, `/noteText`, `/noteMove`, `/noteDelete`. Deleting a note also removes its attachments.
  - In the UI: a "Note" tool in a "General" palette section on every diagram. Click a note to select it; F2 or
    double-click opens a multi-line editor (Ctrl+Enter saves). Drag to move, use the corner handle to resize,
    Delete removes (with a short confirmation).
  - Each edit is one undoable operation with a history line ("Edit note in diagram …").
- **Sequence diagrams**: vertical position is the order of events. The desktop editor keeps that consistent by
  running Sirius' sequence layout after every change (`RefreshLayoutTrigger`, installed by the editor's
  `SequenceDiagramEditPart`). Headless nobody did, so the puppet now runs the same business-level
  `RefreshLayoutCommand` after each change on a sequence diagram, as housekeeping of that operation (internal Sirius
  class: tracked touchpoint).
  - Allowed: notes, rename (the mapping's direct edit), delete from the model (Capella's delete), and properties.
  - Off: palette tools, moves, drops, reconnects, pins, auto layout, edge routing.
  - Found and fixed on the way: rendering a sequence diagram offscreen activates Sirius' sequence edit part, which
    runs its own "Refresh graphical layout" command on the undo stack. Per-user undo took that for the user's
    operation and undid it instead. It now counts as housekeeping, like `puppet: …` commands.
  - Next for sequences (a plan, not done): the editor maps a click's height to "after event X"
    (`SequenceGraphicalHelper.getEndBefore`, which only uses business classes). With that, the sequence tools can
    run headless through Sirius' `ToolCommandBuilder`:
    - new lifelines (`InstanceRoleCreationTool`, predecessor from x);
    - messages (`MessageCreationTool`, start/finish predecessors from y);
    - executions and states (two heights);
    - combined fragments and interaction uses (a rectangle over lifelines);
    - re-ordering via Sirius' `ReorderTool`, rather than free moves.
- **Test stack**: `tools/capella/scripts/restart-puppet.sh <name> <port> <mode>` restarts a puppet on its existing model (keeps
  the model and history). A second stack for tests: puppet `pm-test` (8643), backend on 8711 (`PUPPET_URL`,
  `PUPPET_MODEL_DIR`), and Vite on 5199 (`VITE_PORT`, `BACKEND_URL`). The live instance is never reset by tests.

## Next

- Palette follow-ups: multi-select, selection wizards, edge-label placement for routed edges, notes as obstacles.
- Production hardening: authentication via a fronting identity provider, one puppet per model behind a router, persisting
  the journal and versions across restarts, branch-per-session options, conflict resolution UI (take theirs or
  merge text).

- A check by a person in desktop Capella on `out/roundtrip*/1-elk-saved.aird`: open, look, close, save, diff.
- Constraints loop: pinned nodes (`interactiveLayout`/fixed positions), layer/partition constraints, port sides,
  passed through the puppet as ELK options.
- Other diagram kinds (LAB, SAB, functional dataflow, sequence diagrams are out of scope for ELK).
- One offscreen viewer per apply instead of four; long-lived elkjs next to the puppet.
- Pin the GMF default font (Segoe UI or a metric-compatible font) in the image, and normalise CRLF on save.
- Root-cause the two bounded retentions from 2b with a heap dump (MAT). Candidate: `DiagramEventBroker.startListening`, which every offscreen viewer calls.

### Scenario step outline (2026-11-21)

Scenario diagrams get a **Steps** panel (next to Palette): the scenario read as Capella orders it, not as it is drawn.
The Capella odesign computes a scenario diagram's layout from two ordered semantic lists:
`instanceRolesOrdering = ownedInstanceRoles` (lifelines, left to right) and
`endsOrdering = ownedInteractionFragments ∩ eventEnds` (events, top to bottom). So a step list *is* the scenario.

- Puppet `GET /scenario?uid=` (`ScenarioOps.outline`, read only) walks `ownedInteractionFragments` in order and
  emits rows: `message` (call/async/reply/create/delete/timer, from/to lane, invoked exchange, exchange items,
  executions it opens/closes, `returnsTo` for replies), `state` (state/mode/function fragment on a lifeline),
  `open`/`operand`/`close` (combined fragments with guards and covered lanes), `ref` (interaction use), and
  execution `start`/`end`. Every row carries its semantic id and diagram views; `unmapped` lists anything the walk did
  not consume (fidelity check). On the IFE model: 13 scenario diagrams, 80 messages, 0 unmapped.
- Backend `GET /api/diagram/{uid}/scenario`; frontend `ScenarioOutline.tsx`: lifeline chips, numbered rows with a
  lane gutter (execution bars, arrow sender→receiver), fragment headers and guards; a row click selects the element
  (diagram + properties), a selection elsewhere highlights and scrolls to its row. **Text** shows a deterministic
  plain-text form (`L4 -> L2 : "Audio Stream"`, `par over …` / `branch` / `and` / `end`) for agents and diffs.
- Next: edits as operations on the ordered lists (rename, delete, move up/down, wrap in fragment, insert message after
  step N), each followed by the Sirius refresh and sequence layout; the text form becomes the agent's proposal format,
  applied as the same operations.

### Home: Capella's activity explorer as the index (2026-11-21)

The app starts on **Home** (house button in the header) instead of a hardcoded diagram. Home is Capella's own home screen,
the Activity Explorer, read as data: the puppet's `GET /home` (`HomeOps`) walks the extension registry
(`org.eclipse.amalgam.explorer.activity.ui.pagesProvider` / `sectionsProvider` / `activitiesProvider`), so pages
(OA, SA, LA, PA, EPBS), sections (the method's steps) and activities come in Capella's order and wording and follow
Capella upgrades. Each "New … diagram" activity is matched to its representation description through the activity's
own adapter (`getRepresentationNames`) and lists the existing representations of that kind *in that layer*; the rest
of a layer goes to "Other diagrams". Activities are keyed by adapter class (Capella reuses some activity ids).

- **New** runs `POST /createDiagram?activity=<adapter class>`: the adapter's `getModelElement` gives Capella's default
  owner; when the desktop would ask (a dialog; cancelled here by the watchdog) the caller gets `needsTarget` with
  candidates and the browser asks. Scenario activities pick a capability and run Capella's
  `NewScenarioRepresentationCommand` (a new Scenario in the capability, the diagram on it, Capella's title expression
  for the name) — as the desktop does.
- Transitions, generators and matrices (tables) are listed greyed as "desktop" so the method stays complete.
- Above the layers: recently opened diagrams (per browser) and who is working on which diagram now.

### Diagram filters and optional layers (2026-11-21)

The diagram toolbar's filter button lists the diagram description's Sirius filters ("Hide Functional Exchanges",
"Hide Functions", "Show Exchange Items on …", 34 on a SAB) and optional layers, with their state (`GET /filters`,
`FilterOps`). A toggle (`POST /filter`) is the editor's own `FilterUpdateTask` / `ChangeLayerActivationCommand` in one
undoable command; filtered elements are hidden, not deleted. The editor recomputes visibility through listeners it
installs itself (FilterListener → composite filter applications, VisibilityUpdater → `DDiagramElement.visible`,
NotationVisibilityUpdater → GMF views); headless nobody installs them, so `FilterOps.updateVisibility` runs the same
steps inside the command (Sirius `CompositeFilterApplicationBuilder`, `DisplayService.computeVisibility`). Hidden
elements drop out of the map, the render, ELK and routing.

### Tables: Capella matrices and edition tables (2026-11-21)

Tables open in the browser like diagrams (Home, the Diagrams list, "open representation" in properties).
`GET /table` (`TableOps`) refreshes the table as the editor does on open, then returns visible columns, the line tree
(depth, parent), cells with labels and Capella's colours, and per cross-table cell whether it is editable
(`TableToolHelper.canEdit`, i.e. the intersection's tools and preconditions). A matrix cell click is `POST /tableCell`:
the table editor's own path, `buildCreateCellFromTool` on an empty cell or `buildSetCellValueFromTool` on a filled one,
with "X" / "" — in Capella's traceability matrices "X" creates the trace link and "" deletes it (odesign direct edit).
One undoable step, summarised in the history ("Set “X” in cell “line” × “column” of table …").
Edition tables (feature columns) are read-only in the browser for now.

## Demo lobby (core/lobby/)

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
| `GET /lobby/api/models[/<id>]` | `{enabled, capacity:{running,max}, models:[{id,title,tool,description,state,users,startedAt?,error?,copy?,idleStopIn?,kept?}]}`; state = stopped, starting, running, stopping, error; `copy` (running) = fresh \| resumed; `idleStopIn` = seconds to an idle stop, only within `BENCHWRAP_IDLE_WARN` of it; `kept:{stoppedAt,until}` = a stopped instance's work that the next join resumes |
| `POST /lobby/api/models/<id>/join[?fresh=1]` | 202 `{state:"starting",path,copy}` (starts it if stopped, resuming its kept work unless `fresh`; concurrent joins share one start), 200 `{state:"running",path}`, 409 `{error:"in use"}` (fresh while others are in it), 503 `{error: capacity\|disabled\|full}`, 429 + Retry-After |
| `POST /lobby/api/models/<id>/keepalive` | "I'm still here": activity for the idle reaper; 409 when not running |
| `GET /lobby/api/me` | `{user}`: `X-Forwarded-Email` from a trusted proxy, else null |
| `GET /lobby/api/legal` | the catalog's `[legal]` entries that are set (`operator`, `contact`, `imprint`, `privacy`, `terms`, `source`, `log_retention`, `assistant_host`) plus `idle_minutes`, `retain_hours`, `tools`, `assistant:{offered,label}` (from the backends' `BENCHWRAP_PUBLIC_AGENT` / `AGENT_LABEL`) |
| `* /m/<id>/api/<rest>` | streamed reverse proxy to that instance's backend (SSE unbuffered); 503 `{state}` when not running. The trusted `X-Forwarded-Email` becomes `X-User`, else the client's `X-User` (guest name) passes |

A start copies the catalog's pristine `source` to `$BENCHWRAP_STATE/instances/<id>/` (git remotes removed; a source
without a repository is git-initialised, so the historian works), runs `podman run -d --name bw-<id> --label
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

Deployment: rootless podman with the puppet images, uv, the backend synced (`uv sync` in `core/app/backend`) and the
frontend built; `benchwrap-lobby.service.example` is a systemd user unit.

"Report an issue" (lobby and workbench header): an anonymous report goes to `<root>/report/`, where the proxy routes
it to `core/reporter/`, a small relay (Go, standard library only) that rate-limits it, defangs links and mentions,
and posts it as a plain notice to one Matrix room. The button shows only where `<root>/report/token` answers. Build,
limits, the Matrix bot account and what to do on abuse: `core/reporter/SETUP.md`.

## Licence, third-party content and releases

benchwrap is licensed under the Apache License 2.0 (`LICENSE`, `NOTICE`); every file says who holds it and under
which licence, following [REUSE](https://reuse.software) (`reuse lint`). A handful of the web frontend's build
configuration files come from the Vite project template and stay under MIT with their own copyright: `REUSE.toml`
lists them, and they never get our header.

The repository contains no third-party software and no models: Eclipse Capella (`vendor/`) and the sample model
(`models/`) are installed locally and ignored by git. The pre-commit guard (`core/scripts/check_third_party.py`) refuses
those directories, jars and archives, Capella/Sirius model files, and a new file that carries our SPDX header next to
someone else's copyright or licence notice (reused files are listed in `REUSE.toml` instead).

    prek install          # once per clone (or: pre-commit install)
    prek run -a           # all hooks over all files, e.g. before a release

A release is source only, so it redistributes nothing. `core/scripts/sbom.py <version>` writes its bill of materials to
`dist/sbom/<version>/`: an SPDX document with every file's copyright and licence (`reuse spdx`), and a CycloneDX
document with what benchwrap needs at run time (npm and PyPI packages from their registries, Eclipse bundles from
the user's Capella installation), each marked as not distributed. Built artefacts would change that: a bundled web UI
carries its libraries and needs their notices beside it, and the puppet's container image contains Capella itself,
so its publication is a redistribution of Capella: see "Releases" below.

### Releases

A tag `v<version>` runs `.github/workflows/release.yml`: REUSE and third-party checks, the puppet image built as
above and pushed to `ghcr.io/vik-works/benchwrap/puppet-capella:<version>-capella-7.0.1`, and a GitHub release with
the bills of materials: the repository's SPDX document, the CycloneDX of what benchwrap needs and what the image
installs, a scan of the whole image (OS packages included; also attached to the image as an attestation), Capella's own
`bom.json`, and `capella-contents.txt`. The image carries `LICENSE`, `NOTICE`, `LICENSES/` and `capella-contents.txt`
in `/usr/share/benchwrap/`; Capella and each add-on keep their own licence files under `/opt/capella`.

## Trademarks

Eclipse, Capella and Papyrus are trademarks of the Eclipse Foundation, Inc. All other product, project and
model names on this page are trademarks of their respective owners. benchwrap is an independent project: it is
not affiliated with, endorsed by or supported by the Eclipse Foundation or any of those owners, and it uses these
names only to say which tools it works with.
