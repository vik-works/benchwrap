<!-- SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt) -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# Papyrus puppet (`benchwrap.papyrus.puppet`)

Headless Eclipse Papyrus Desktop 7.1.0 with SysML 1.6 (2.4.0), driven over HTTP with the same contract as the Capella
puppet (`core/docs/puppet-api.md`), so the BenchWrap app can drive either. GMF (notation) diagrams only; Papyrus' Sirius
diagrams and tables are never used.

Build and run:

```sh
PAPYRUS_HOME=vendor/papyrus tools/papyrus/scripts/build-papyrus.sh      # bundle jar against a local Papyrus (tools/papyrus/docker/install-papyrus.sh)
tools/papyrus/scripts/image-papyrus.sh                                   # image papyrus-puppet:latest
podman run -d --name pm-papyrus -p 8650:8642 -v $PWD/models/papyrus:/models papyrus-puppet:latest
curl -XPOST 'localhost:8650/import?path=/models/SysMLDemo'
curl -XPOST 'localhost:8650/open?model=/SysMLDemo/SysMLDemo.di'
tools/papyrus/scripts/smoke_papyrus.py http://localhost:8650             # contract smoke test (mutations are undone again)
```

`podman stop` works: the entrypoint turns SIGTERM into `/shutdown`.

## Identifiers

- element `id`: `EcoreUtil.getID`, else the URI fragment in its resource (the xmi:id of `.uml`/`.notation`); a
  just-deleted object keeps its id (EMF's detached-id map), so feed entries can name it.
- diagram `uid`: the GMF `Diagram`'s xmi:id. View `uid` (svgmap, /move, /delete, /tool): the GMF `View`'s xmi:id.
- model handle: the workspace path of the `.di` (`/SysMLDemo/SysMLDemo.di`). Every route takes it as `model`, `di`
  or `aird`; a sibling `.aird` path maps to the `.di`.
- `type` (tree, object, search, refs, svgmap) is the first applied stereotype's name (`Block`, `Requirement`), else
  the UML metaclass; `metaclass` and `stereotypes` (qualified names) are extra fields.

## Routes

Same dispatch as Capella: by path only, every model route serialized on the UI thread, one request = one change-feed
entry = one undo step. Errors: `{error, trace, interactions}` with 400 (bad parameter, unknown id, refused edit),
404 (unknown route), 409 (`/set` conflict), 504 (UI timeout), 500 otherwise. Attribution: `X-Puppet-User` /
`X-Puppet-Client` (also `X-User` / `X-Client-Id`), opaque and echoed verbatim.

| Route | Shape (as Capella unless noted) |
|---|---|
| `GET /health` | `{ok, mode:"headless", product:"papyrus"}` |
| `GET /capabilities` | `{tool:"papyrus", toolName:"Papyrus SysML", toolVersion:"7.1.0", modelHandle:"di", modelFiles:[".di"], features}` |
| `GET /stats`, `POST /gc`, `POST /shutdown` | as Capella |
| `POST /import?path` | `{project, models[]}` (Capella: `airds[]`) |
| `GET /models` | `[{model, aird, di, open, editor}]` (`aird` = `di` = `model`) |
| `POST /open`, `POST /close`, `POST /save` | `/open`: `{model, aird, di, openMs, representations, …}`; `/save`: `{saved, seq, ms, interactions}` |
| `GET /tree?id&offset&limit` | `{parent, offset, total, hidden:0, items:[{kind: object\|representation, id, name, type, childCount, icon, metaclass, stereotypes}]}`; no id = the model root; diagrams hang under their owner; unnamed elements get the model explorer's label |
| `GET /object?id` | Capella's shape (`version`, `attributes`, `references`, `representations`, `treePath`, …); stereotype attributes appear as `"<Stereotype>::<attr>"` (e.g. `Requirement::text`) with a `stereotype` field; `links` is `{}` |
| `GET /search?q&type&limit` | `{query, type, total, scanned, results:[{id, name, type, path, layer, metaclass, icon}]}`; `type` matches metaclass, UML supertypes, stereotypes and their generals; `layer` = top-level package (or null) |
| `GET /icon?key` | PNG, `Cache-Control: immutable`; key = first 12 hex of SHA-1 of the PNG, from Papyrus' `LabelProviderService` (SysML stereotype icons) and representation-kind icons |
| `GET /diagrams` | `[{uid, name, kind, diagram:true, loaded:true, targetId, icon, kindId, shortKind, gmfType, gmf, ownerId, nodes, edges}]`; `kind` = representation kind name ("SysML 1.6 Block Definition Diagram") |
| `GET /svg?uid` | GMF `DiagramSVGGenerator` export, no scaling, cropped to the diagram's frame + 6 px if it has one (and grown to anything visible outside it), else to the figures + 10 px (see "Cropping"); compartment scroll bars hidden |
| `GET /svgmap?uid` | `{width, height, origin, elements:[MapElement]}` + `diagram`, `context`; MapElement `{uid, name, targetId, semanticId (= targetId), type, icon, depth, parent, kind: node\|port\|edge\|note, box\|points, source?, target?, metaclass, stereotypes, viewType}`; `width`, `height`, `origin` = the `/svg` crop exactly; a SysML diagram frame is a `note` (viewType `PapyrusDiagramFrame`, `name` = its title), listed last |
| `POST /set` body `{id, feature, value, baseVersion?, force?}` | `{id, feature, value, version, ms, interactions}`; 409 `{error:"conflict", conflict:{id, feature, baseVersion, version, value, by, route}}` |
| `POST /deleteElement?id` | `{executed, interactions}` (Papyrus edit service `DestroyElementRequest`; views go with it) |
| `POST /delete?uid&element[&fromModel=false]` | ToolResult `{op, commandLabel, undoLabel, executed, noop, ms, added, removed, semanticDelta, dirty, interactions}` |
| `POST /move?uid` body `{nodes:{viewUid:{x,y,w?,h?}}}` (absolute) | as `/layout` (nodes only) + `pinned:[]`; regions follow their state (see Layout) |
| `GET /notation?uid` | `{diagram, uid, nodes:[{uid, kind: node\|port, name (a diagram frame's: its title), visible, targetId, targetType, type, viewType, parent, border, abs[4], notation[4], frame[2]}], edges:[{uid, kind, name, targetId, targetType, viewType, source, target, routing, sourceAnchor, targetAnchor, bendpoints[[sx,sy,tx,ty]], points}], labels:[{id:"<owner>:<viewType>", uid, owner, viewType, text, offset[2], abs[4], width?, visible?}]}`; `abs`/`points` = drawn, absolute (svgmap box + `origin`); `notation` = stored Bounds (relative); `frame` = absolute origin of the Bounds' coordinate system |
| `POST /layout?uid` body `{nodes:{viewUid:{x,y,w?,h?}}, edges:{edgeUid:{points \| bendpoints, source?, target?, routing?}}, labels:{labelId:{x?,y?,w?}}}` (absolute) | `{nodes, shifted:[], edges, portsSnapped:0, labelsMoved, unknown, ms, dirty, applied:{edges:[{uid, points, routing}], labels:[{id, uid, abs, text}]}, regions, corrected?, interactions}` |
| `POST /route?uid`, `POST /autoRoute?uid` | body and answer as `/layout`; `/autoRoute` is auxiliary: undone together with the request before it |
| `POST /undo` | `{undone, label, housekeeping, operations, interactions}` |
| `POST /undoMine` | `{undone, seq, how: stack\|inverse, reason?, result?\|sets?}` (Capella's rules) |
| `GET /changes?since&timeoutMs` | `{seq, reset, entries}`; entry as Capella plus `model` and `op` (below) |
| `GET /creatable?id` | `{id, types:[{type, label, group, icon, eClass, role?}]}` (new) |
| `POST /create?parent&type[&name][&role]` | `{created:[id], element, interactions}` (new); `type` = an element type id from `/creatable` |
| `GET /diagramKinds?id` | `{id, kinds:[{name, label, diagram:true, id, icon}]}` |
| `POST /createDiagram?id&kind[&name]` | `{uid, name, kind, ms, elements, diagram, interactions}`; `kind` = name, id or short kind (`BlockDefinition`) |
| `POST /drop?uid&id&target&x&y[&classes]` | ToolResult + `placed`; `id` may be a comma list; `target` = view uid ("" = background); `x, y` absolute; `classes` (comma list) = Papyrus' "CSS class" style on every new view (see "Drop into a shape") |
| `GET /palette?uid` | `{diagram, sections:[{id, label, icon, tools:[{name, label, kind: node\|edge, group, enabled, icon, doc}]}]}` |
| `POST /tool?uid&tool` + `container?, x, y` or `source, target`; `name?` | ToolResult |
| `GET /menu?where=tree\|diagram&target[&uid]` | `{ms, items:[{sep?, label, enabled, mode, icon, id?, children?}]}` (Capella's shape; see "Context menu" below); `target` = element or diagram uid (tree) or view uid (diagram) |
| `POST /menuRun?where&target[&uid]` body `{path:[label,…], value?}` | `{changed, created:[id], selection:[id], text:null, interactions}`; only items of mode `run`, `rename` (`value` = the new name) and `newDiagram` (`value` = optional name) run here |
| `GET /stmTexts?id` | a state machine Transition's or State's texts with their references, and the names usable in them (feature `stmTexts`, see "State machine texts" below) |
| `POST /stmTexts?id` body `{trigger?, guard?, effect?, entry?, do?, exit?}` | edits those texts in one undo step; answers like `GET` (without `candidates`) plus `changed:[part]`, `noop`, `ms` |
| `POST /sequenceViews?uid` body `{elements:[id…], classes?:{id:[cssClass…]}, nodes?, edges?, labels?}` | shows an Interaction's existing lifelines, fragments, operands, interaction uses, comments, constraints and messages on its sequence diagram, then places them like `/layout` (keys: element ids, `"<id>:<viewType>"` for a child view or label); `{views:{id: viewUid}, shown, refused:{id: reason}, layout, ms, interactions}` (feature `sequenceViews`, see "Sequence diagrams" below) |
| `GET /diagramFrame?uid` | the diagram's SysML frame: `{diagram, frame: {uid, title, kind, explicitTitle, bounds:[x,y,w,h]} \| null}` (feature `diagramFrame`, see "Diagram frames" below) |
| `POST /diagramFrame?uid` body `{title?, kind?, x?, y?, w?, h?, fontName?, fontHeight?, remove?}` | adds the frame (if there is none) and sets what is given, or removes it (`remove: true`); one undo step; `{diagram, frame, created, removed, ms, interactions}` |
| `GET /stack` | debug: the undo history with the route that pushed each operation |
| `GET /resources` | the model as a federation of files: `{model, resources:[{uri, path, name, kind, readOnly, dirty, roots:[{id,name,type,icon}], rootCount, parent?}]}`; `kind` = `model` (the .di's .uml), `fragment` (a controlled package, `parent` = the file it was controlled from), `import` (another workspace .uml the model references; `parent` = its model for a fragment of an import), `profile`, `library` (pathmap/plugin), `diagrams` (.notation/.di, `parent` = their .uml); `readOnly` = the editing domain's answer (Papyrus' read-only handlers) |
| `POST /sample?dir[&name][&federation=false]` | builds the SysML demo model (spike route); unless `federation=false`, also (idempotently, also on an existing model) a package `Interfaces`, a package `Subsystems` controlled into `Subsystems.uml/.notation/.di`, and a second root model `Fleet` in the project that imports `Interfaces` and types a part by `Vehicle` |

`features` advertised: `tree, object, search, diagrams, svg, set, undo, changes, move, delete, creatable,
createDiagram, drop, palette, resources, notation, layout, route, menus, stmTexts, sequenceViews, diagramFrame`.

### Context menu (`menus`)

Papyrus' Model Explorer is a page-book view: it has a page (a tree and its popup menu) only for an active Papyrus
multi-diagram editor, and its handlers (Delete, Rename, the creation menus) are enabled only while that view is the
active part. The puppet's sessions are headless (no editor), so `showView` gives the explorer's empty default page and
there is no menu to read. With `/open?editor=true` the real menu is there (tried: Navigate, New Child, New
Relationship, SysML 1.6 Child, SysML 1.6 Relationship, UML for SysML 1.6, New Diagram, New Sirius Diagram, New Table,
Delete, Undo/Redo, Cut/Copy/Paste, Profiles, Model refactor ▸ Rename, Import, Export, Switch Architecture …,
Validation), but the app opens models headless. So `/menu` builds the explorer's menu from the services it is
built from, with the same labels and order:

- tree, a model element: one submenu per creation-menu root folder (`New Child` for UML, `SysML 1.6 Child`, …;
  sub-folders nested), the same entries as `/creatable` (Papyrus' folders, filters, element types and edit-service
  check); an element type that fits more than one containment of the parent is a submenu `As <feature>` (as
  Papyrus' `CreationMenuFactory`), mode `run` (`/create`, `created` = the new element); `New Diagram` ▸ the kinds of
  `/diagramKinds`, labelled by kind name, mode `newDiagram`; `Delete`, mode `delete` (the browser confirms, then
  `/deleteElement`; disabled for a resource's root, as in Papyrus); `Rename`, mode `rename` (the browser asks for
  the name; Papyrus opens a dialog here), set through the edit service.
- tree, a diagram: `Delete` (mode `delete`), `Rename` (mode `rename`, sets the notation `Diagram`'s name).
- diagram, a view of a model element: `Select in Model Explorer` (`select`), the creation submenus and `New Diagram`
  for its element, `Delete from Diagram` (`deleteFromDiagram`), `Delete from Model` (`delete`). The background, notes
  and comment links: no items.
- On an element of a read-only file (an import, a profile, a library) every item is listed disabled.
- Left out: relationships (they need a target picked in a dialog), New Sirius Diagram, New Table, cut/copy/paste,
  navigation, validation, import/export and the other dialog-driven commands. `/menu` changes nothing (it is a
  read-only route here, unlike Capella's).

Model federation (feature `resources`): `/tree` and `/object` items carry `resource` (the file's URI), `/object` also
`readOnly`; `/tree` without `id` takes `external` (csv of resource URIs, or `all`) and lists those files' top roots
after the model root; `/models` items carry `project`, `name` and `fragment` (the .di of a controlled package: some
other .uml of the project holds its root through a containment `href`). `/set`, `/create` and `/deleteElement` on
an element of a read-only file (an import, a profile, a library) answer **403** `{error: "read-only: …", readOnly:
{id, resource, kind}, trace, interactions}` before anything runs. Element lookup falls back from workspace files to
profiles and libraries (ids there are their own xmi:ids, e.g. `SysML`).

### Drop into a shape

`/drop` with a `target` shape asks, in this order, the shape's list compartments (attributes, operations, enumeration
literals, SysML's proxy ports …), its shape compartments (an IBD block's or part's structure), then the shape itself,
and executes the first command that can execute: a property lands in a class's attributes, a reception in its
operations, a literal in its enumeration, a part in the structure compartment, and a port on its block's (or part's,
or port's) border, which Papyrus' structure compartment refuses (before, `/drop` asked only the first shape
compartment, so ports could not be dropped onto an IBD's frame block, nor attributes into a BDD class). `/dropTargets`
asks the same candidates. `classes` adds a `cssClass` `StringListValueStyle` to the new views (as `/sequenceViews`), in
a second command of the same request (one undo step), for the project's style sheet: e.g. EULYNX's fills per element
kind (`.eulynx-fill-00ff00 { fillColor: #00FF00; }`), as a client that builds diagrams from another tool's geometry
gives them.

Known limits met there (Papyrus 7.1, offscreen edit parts): a dropped AssociationClass fails in Papyrus'
`CommonDeferredCreateConnectionViewCommand` (the new node's edit part is not in the viewer's registry yet when its
link is created); a part of a part's type dropped into the part's structure compartment is refused (SysML IBD);
`ResizablePortEditPart` sizes a port's figure from the notation only when the edit part is made (at least 20 px), so a
resized port shows its size after the model is reopened.

### Layout (`LayoutOps`)

`/layout`, `/route`, `/autoRoute` and `/move` write absolute diagram coordinates (the SVG's coordinates plus svgmap's
`origin`, the same as `/notation`'s `abs`) into the GMF notation. Phases, each a command on the model's stack, the
request one undo step: nodes (parents before children), edges (against the boxes as drawn after the nodes), label
widths, label positions (against the edges as drawn).

- **Nodes**: Bounds are relative to the frame their parent figure gives them (compartment origins, insets): measured on
  the live figures (`abs - Bounds`), carried along when the parent moves in the same request. `w`/`h` absent = keep,
  -1 = auto size.
- **Edges**: `points` is the whole polyline, first and last point on the source and target boxes (Capella's
  contract); or `bendpoints` (interior points) with optional `source`/`target` end points, else each end is put on
  the box straight across from its neighbour (the box centre if none is level with it). End points on an orthogonal
  segment are moved onto the facing side. Written as `RelativeBendpoints` (each point relative to the first and the
  last point, every point including the ends, as GMF stores them), `IdentityAnchor`s `(fx,fy)` relative to the
  anchors' owner figures (measured, they can be a pixel off the drawn shape; aimed 0.1 px past the point because GMF
  truncates), and `routing` on the edge's `RoutingStyle` (the `Connector` itself; Papyrus' CSS notation marks a set
  value as forced). Accepted: `rectilinear` (`orthogonal`, `manhattan`), `oblique` (`straight`, `manual`), `tree`.
  `applied.edges` is what GMF then draws.
- **Labels**: id `"<owner uid>:<viewType>"` (e.g. `<edge>:Transition_GuardLabel`, as `/notation` lists them) or the
  label view's uid. `x, y` = the drawn label's top-left. Edge labels: the `Location` offset is solved with Papyrus'
  own `PapyrusLabelHelper.offsetFromRelativeCoordinate` against the locator's reference point (what Papyrus' label
  drag policy does, incl. the text-alignment shift), with one settle pass; node labels: plain translation.
  `w` = wrap width (`Transition_GuardLabel` and, on sequence diagrams, the messages' name labels
  `Message_{Synch,Asynch,Reply,Create,Delete,Lost,Found}NameLabel`, see "Sequence diagrams"; `null` or 0 removes it):
  stored as the annotation of DB InfraGO's
  EULYNX Papyrus plugin (source `com.eulynx.papyrus.statemachine.labels.labelWidth`, detail `width`), shown by
  `WrapGuardLabelEditPart` (registered for `Transition_GuardLabel` with priority Highest), which breaks the displayed
  text at token boundaries (see "State machine label colours"; a longer unbreakable token stays wider). The guard
  text is never changed; `/notation`'s `text` is the label as painted, with these line breaks. A notation label width
  would not do: Papyrus places edge labels with a non-resizable locator (size = preferred size).
- **Pseudostate names**: `/notation` lists every pseudostate's name label (`Pseudostate_*FloatingNameLabel`, id
  `"<pseudostate view>:<viewType>"`) of a shown pseudostate, also with an empty name (Papyrus then draws a blank
  label; other labels with blank text are left out) or hidden (`visible: false`), and `/layout` moves it like any
  node label (top-left, absolute). Its text is the bare name: Papyrus' `FloatingLabelHelper.getCustomLabel` writes
  `" " + name` (a separator blank also when nothing precedes the name), so `" Initial0"` started one blank right of
  the label's left edge, also in the SVG (Batik keeps the blank). `PseudostateNameLabels` (an edit policy provider)
  replaces the floating label's mask policy on `Pseudostate_*FloatingNameLabel` edit parts by one that drops that one
  leading blank after Papyrus has set the text (the name, direct edit and the label's position are untouched).
- **State machines**: a State/StateMachine shape is a name-label zone over a region compartment, and Papyrus'
  `CustomStateNameEditPart.refreshVisuals` (and `CustomStateMachineNameEditPart`) re-imposes `shape height = label
  zone + compartment height` on every refresh, with an unprotected resize outside the command stack. A resize here
  writes what Papyrus' `CustomStateResizeCommand` writes (name label width/height, compartment y/width/height), with
  the label-zone height measured the way that edit part measures it (compartment figure top − shape top + 1) on the
  figure laid out at the new size, so the invariant holds and nothing is rewritten afterwards (`corrected` lists
  shapes where it still disagreed and was put back). The **regions follow**: one region fills the compartment (at
  0,0, as Papyrus' editor normalises on opening); several keep their relative split (proportional to their drawn
  boxes, sides that touch the compartment stay on it). A Region view given in the same request wins; Papyrus' region
  zones (`RegionAnnotationKey`/`RegionZoneKey`, T/B/L/R cuts, read by its interactive region resize) are recomputed
  from the bounds.
- **Why states shrank after a later drop** (before this, `/move` was a bare `SetBoundsCommand` on the shape): the
  compartment kept its old height (0 after a drop of a simple state), so the name edit part's next refresh made the
  label zone fit and set `compartment = height − label zone` (negative), and the refresh after that, typically from
  the next drop, set `height = label zone + compartment`, e.g. 36 + (−86) = −50, drawn at the 10 px minimum.
- **Region views under the State shape**: GMF's drop policy wraps the drop between `ToggleCanonicalModeCommand`s.
  Turning canonical mode back on makes Papyrus' canonical edit policy sync the new State's semantic children
  (Papyrus' `StateSemanticConnectionsStrategy`: every owned element). That sync is what adds the entry/exit/do
  labels, but it also put one Region view per region directly under the State_Shape. Those views were outside the
  region compartment, zero size at (−10,−10), and came back when deleted. Content dropped "into the region" by
  element id could land in them and vanish. `StateChildrenStrategy` (priority 100 for `StateEditPart`) leaves
  Regions to the region compartment.

### State machine label colours

State machine texts are painted the way the published EULYNX specifications print them (measured in the PDFs):
names the model marks as references blue `#0000FF` in the label's font; string literals red `#E00000` and
`TRUE`/`FALSE` purple `#990099` in the monospaced font; operators and keywords (`:= = <> <= >= == != AND OR NOT XOR`)
in the monospaced font, in the label's colour; the rest (`when(`, `)`, `[`, `]`, `/`, `entry`, `;`) plain. The label's
font comes from the notation/CSS (the model's style sheet, e.g. "Arimo", 7: Arial's metrics); the monospaced font
is "Cousine" (Courier New's metrics, advances of 600/1000) at the same height, "Liberation Mono" where that is not
installed (same metrics). The first of the two that both SWT and AWT know is used; the log says which ("state machine
labels: monospaced font …"). The image has Google's Croscore fonts 1.31 (Arimo, Cousine, Tinos; Apache-2.0) and
DejaVu, no Liberation: a style sheet that names "Liberation Sans/Mono/Serif" (older models) gets the metric twin
Arimo/Cousine/Tinos (Liberation 2 is derived from them), through fontconfig for SWT and `FontAliases` for the
figures' fonts, which the SVG export hands to AWT by name (AWT knows no alias and would write `'Dialog'`).

- **Labels**: `Transition_GuardLabel` (trigger, guard and effect; `WrapGuardLabelEditPart`) and the texts inside a
  State (`ColouredStateLabels`, priority Highest, subclasses of the edit parts Papyrus uses):
  `Behavior_EntryBehaviorLabel`, `Behavior_ExitBehaviorLabel`, `Behavior_DoActivityBehaviorLabel`,
  `Transition_InternalTransitionLabel`. Their figure is `ColouredLabel`, a `PapyrusWrappingLabel` (so direct edit,
  `getText()` and Papyrus' layouts see a normal label) that lays the text out and paints it itself in runs (one
  `drawString` per stretch of one kind, so the SVG has a `<text>` per run with its own `fill` and `font-family`).
- **References** come from the model, not from guessing: DB InfraGO's EULYNX plugin keeps, on each element holding a
  text, an EAnnotation `com.eulynx.papyrus.statemachine.labels.textReferences` with details `text` and `refs` (lines
  `start:length:uri`). For a label, `TextReferences` reads it on the label's element, everything it contains (a
  transition's guard specification and effect) and its triggers' events (a ChangeEvent's change expression), and
  collects the referenced substrings; tokens equal to one of them (whole words, outside string literals) are blue.
  This does not depend on how Papyrus composes the label (`when( … )`, `[…]`, `/…`, `/entry …`). A label whose hosts
  carry no such annotation is drawn plain (a non-EULYNX model looks as Papyrus draws it).
- **Wrapping**: at newlines (multi-line bodies) and, beyond the limit, after blanks, before `[`, after `/`, after `)`
  or `]`; a chunk wider than the limit on its own breaks between any two tokens; wrapped lines drop leading blanks.
  The limit is the smaller of the guard label's wrap width and the width the parent offers (the label's bounds when
  painting), and the preferred size is computed by the same layout, so bounds and painting agree. Papyrus' State
  layout (`AutomaticCompartmentLayoutManager`) asks for the height at the State's width − 40 and then gives the
  label the full width; the label answers for the full width so that the height fits what it paints.
- **Widths are measured for the SVG**: GMF's SVG export turns a 7 pt SWT font into an AWT font of `(int) (7 * 96 / 72)`
  = 9 px (not SWT's 9.33 px), so the runs are measured with AWT at that size (fractional metrics), else the runs of a
  line would drift apart in the SVG by 3–4 %. On an SWT canvas (not used headless) the text would be that much wider.
- **Fonts travel with the SVG**: a viewer without Arimo or Cousine (a Mac, Windows) would draw the
  runs in other fonts and leave gaps or overlaps between them. `/svg` therefore puts a `<style>` with `@font-face`
  rules into the SVG, the fonts as data URIs, only for the families (and bold/italic only if) the SVG uses: Latin
  WOFF2 subsets without hinting and without kerning/ligature tables (the runs are measured without kerning), built
  into the image by `tools/papyrus/docker/svg-fonts.sh` into `/usr/share/benchwrap/fonts` (13–16 KB each, a state
  machine diagram grows by ~40 KB). Each `font-family` names the family, then the embedded subset where its name
  differs, then its metric twin as fallback (`'Arimo', Arial, Helvetica, sans-serif`; `'Cousine', 'Courier New',
  Courier, monospace`; a text that still names `'Liberation Sans'` gets `'Liberation Sans', 'Arimo', Arial, …`).
  Licence: Apache-2.0, like benchwrap; the subsets keep all name records (copyright, trademark, licence), and
  `svg-fonts.sh` refuses a font whose licence record declares a Reserved Font Name. See `NOTICE`.
- Texts are still centred in States (Papyrus' `CenteredWrappedLabel`) and use Papyrus' composition (`/entry …`, not
  the PDFs' `Entry/…`). A State drawn at the PDF's size can be too small for the monospaced runs (they are wider
  than Arimo): the text is clipped at the State's bottom, as Papyrus clips any overflowing text.

### State machine texts (`stmTexts`, `StmTextOps`)

What the app's "Transition" / "State" section of the properties edits: a Transition's trigger, guard and effect, a
State's entry, do and exit, as texts with live references (DB InfraGO's TextReferences, see "State machine label
colours"). One route, by method (the only one here that looks at it): `GET` reads, `POST` writes.

- `GET /stmTexts?id=<Transition>` → `{kind:"transition", id, source, target (refs {id,name,type,icon}), internal,
  readOnly, trigger:{kind: change|signal|time|call|other|none, text, refs, host, event?, more}, guard:{text, refs,
  host}, effect:{text, refs, host}, candidates}`; `refs` = `[{start, length, id, name, type}]` (`id` null and `uri`
  set for a reference that no longer resolves), `host` = the element holding the text (its annotation), `more` = triggers
  after the first (only the first is shown). A State: `{kind:"state", id, name, readOnly, entry, do, exit, internal:
  [transition as above without kind], candidates}`; internal transitions = kind internal, source the state, in its
  region or its own regions.
- `candidates`: `[{id, name, metaclass, type, scope: block|signal|external}]`, sorted by name: the attributes and
  operations (inherited too) of the state machine's context (the block whose classifier behaviour or owned behaviour it
  is), every Signal of the workspace's .uml files, and every named element inside a package named `External` (the
  EULYNX models' stand-ins for other documents).
- `POST /stmTexts?id` body: any of `trigger`, `guard`, `effect` (Transition) or `entry`, `do`, `exit` (State), each
  `{text, refs:[{start, length, id}], kind?}` (trigger `kind`: `change`, `signal`, `none`; default: `signal` when the
  text is one reference to a Signal, else `change`). The text is trimmed; a reference whose range is not exactly its
  element's name is dropped (the plugin's rule for stale references); overlaps are dropped. Only parts whose text or
  references differ are written; none: `noop`. Everything else is one `RecordingCommand` on the model's stack (one
  change-feed entry, attributed to the request's user, summary "Edit guard of transition A → B"; `/undo`, `/undoMine`
  revert it). Read-only resources: 403.
- How the UML is written (as the EULYNX models hold it): change trigger = a `ChangeEvent` in the transition's nearest
  package, named `when(<expr>)`, whose change expression is an `OpaqueExpression` with body 0 = the expression
  (language `EULYNX`) and body 1 = `when( <expr> )` (language `Natural Language`); an event of that package with the
  same expression is reused. Signal trigger = a `SignalEvent` of the signal (reused per package). The transition keeps
  its first `Trigger` (its event re-pointed), further triggers go; old events nothing references any more are deleted
  (as the plugin's TransitionContentEditor does). Guard = a `Constraint` owned by the transition (`ownedRule`, set as
  `guard`) with an `OpaqueExpression` specification (body 0, language `EULYNX`). Effect, entry, do, exit =
  `OpaqueBehavior`s (body 0, language `EULYNX`; new ones named `entry`, `doActivity`, `exit`). An empty text removes
  the part (trigger, constraint, behaviour).
- References: each host (the change expression, the guard's specification, the behaviour) gets the annotation in the
  plugin's format: source `com.eulynx.papyrus.statemachine.labels.textReferences`, detail `text` (a copy of the text),
  detail `refs` (lines `start:length:uri`, sorted, the URI as `EcoreUtil.getURI` gives it, e.g.
  `platform:/resource/LightSignal/LightSignal.uml#_KAZh…`); no references: no annotation. A signal trigger has none
  (its signal is the reference). The labels re-render coloured from it.
- Change feed: a change inside a Transition's or State's texts (guard, effect, triggers, entry/do/exit, their
  annotations) also lists that Transition or State in `objects` (feature: the part's containment, e.g. `ownedRule`),
  so its version moves and a diagram showing it re-renders.

### Sequence diagrams (`sequenceViews`, `SequenceOps`)

Papyrus' GMF sequence diagram ("SysML 1.6 Sequence Diagram", `org.eclipse.papyrus.uml.diagram.sequence` 7.3; not the
Sirius one) for an Interaction whose lifelines, messages and fragments are already in the model (an importer wrote
them). Probed headless, as of Papyrus 7.1:

- `/createDiagram` on an Interaction works: the frame (`Interaction_Shape` with its `Interaction_SubfragmentCompartment`),
  nothing inside.
- `/drop` of a Lifeline, Message, CombinedFragment or InteractionUse is refused, on the frame and on the background.
  `CInteractionInteractionCompartmentEditPart` (7.1, bug 582412, meant to stop operands being dragged) replaces the
  compartment's drop policy (`CustomDiagramDragDropEditPolicy`, which knows lifelines and messages) by a plain GMF
  `DragDropEditPolicy`, so a model element dragged onto the frame finds no command; the diagram background's policy
  has no visual id for a lifeline outside a frame. This is Papyrus, not the headless session: the desktop editor has
  the same edit parts.
- Palette tools (`/tool` with `…sequence.Lifeline`, `…MessageAsync`) would create new model elements, not show the
  existing ones.

`/sequenceViews` therefore makes the views itself, the way Papyrus' view providers make them: `ViewService.createNode`
with the visual id that Papyrus' `UMLVisualIDRegistry` gives for the container and the element (so labels,
compartments and styles are those of a drop or a tool), in the owner's compartment first, else in the owner's shape
(a lifeline, combined fragment, interaction use, comment or constraint into the Interaction's compartment, an operand
into its fragment's compartment, a nested fragment into its operand's shape); a message is a
`ViewService.createEdge` on the diagram with the visual id `getLinkWithClassVisualID` gives for its sort
(`Message_AsynchEdge` …), from the lifeline its send event covers to the one its receive event covers. Papyrus'
generated view provider accepts an edge only when the semantic adapter also adapts to its `IElementType` (as GMF's
connection creation hands it over), so the adapter gives both. Elements already shown are left alone. `classes`
adds Papyrus' "CSS class" style (`cssClass`) to a new view for the project's style sheet. One undo step for the
views; then `nodes`/`edges`/`labels` go through `LayoutOps` (`/layout`'s phases and coordinates) with the element ids
replaced by the new views (a second step). Then, as drawn:

- Lifelines: `Lifeline_Shape` bounds = header box down to the end of the dashed line; the name is Papyrus'
  `LifelineCustomParsers`: `<represents name> : <type>` (no mask applies: Papyrus 7.1 ships a `LifelineLabelEditPolicy`
  but installs it nowhere, and the parser ignores masks anyway). The header is a plain box; actors get no stick man.
- Messages: `edges` with two points at the same height on the lifelines' centre lines give straight horizontal
  messages at that height (anchors `(x, y/height)` relative to the lifeline figure); Papyrus' grid policies leave them
  there. The name label ("  Name()" for a signal: `SignalUtil` always appends the parentheses) moves with `labels`
  (`"<message>:Message_AsynchNameLabel"`). Arrow heads come from the CSS theme, which styles only `asynchCall`,
  `synchCall`, `reply`, create and delete: an `asynchSignal` message has none unless the project's style sheet says
  `SequenceDiagram Message[messageSort="asynchSignal"] { targetDecoration: open_arrow; }`.
- Message labels wrap: a signal's label lists its attributes (`  Msg_X(attr: Type, …)`, far wider than the PDFs'
  bare names), so `labels` takes a wrap width `w` for the message name labels as for a transition's guard (the EULYNX
  plugin's `labelWidth` annotation on the label view, the same token-boundary breaks). `SequenceLabels` (edit part
  provider, priority Highest, sequence diagrams only) subclasses Papyrus' `CustomMessageName*EditPart`s. The label's
  figure is not its edit part's: `MessageFigure` makes a `PapyrusWrappingLabel` and hands it over (`setLabel`), and
  Papyrus' `StereotypedElementLabelHelper` (run by `MessageLabelEditPolicy`) sets its text directly, past the edit
  part. So `setLabel` puts a plain `ColouredLabel` (no references) in that label's place in the message figure (same
  index and locator constraint; `MessageFigure.messageLabelFigure` re-pointed by reflection), which lays out whatever
  text it gets with the line breaks. `/notation`'s `text` has them; the message's name and direct edit are untouched.
- Interaction header: the Interaction's name label (`Interaction_NameLabel`) draws the SysML 1.6 header
  `sd [Interaction] <name> [<diagram name>]` (the bracket left out when the diagram is named like the Interaction, as
  a client may name them; the EULYNX scenario names end in their id). Only the drawn text (`SequenceLabels.InteractionHeader`):
  notation and model are unchanged, a desktop Papyrus (with or without the EULYNX plugin) shows the plain name. A
  header wider than the frame is cut off with "..." as Papyrus cuts any tab label.
- Combined fragments: the operands are stacked in the fragment's compartment under a header band of 15 px, by their
  heights only (an operand's own y is ignored): give the first operand the top `fragment top + 15`. The fragment draws
  a dashed line above every operand, the first one too (just under the header), a few pixels past its right side;
  neither the operand's `lineColor` nor `displayBorder` changes it. The guard is a child node
  (`"<operand>:InteractionOperand_Guard"` in `nodes`), drawn in the SVG export's default font.
- Interaction uses (`InteractionUse_Shape`), comments and constraints (pre-/postconditions) are plain nodes.
- Not available: execution specifications for messages that have none in the model, the system boundary of other
  tools, time constraints on lifelines (not tried: no model at hand had them).

- **Grid management off** (`SequenceGrid`): Papyrus' `GridManagementEditPolicy` (on every sequence diagram's edit part)
  listens to its diagram and to the global operation history and, after any operation anywhere, rewrites every
  lifeline's `coveredBy` and every operand's fragments (`ComputeOwnerHelper.updateOwnedByInteractionOperand`) through
  `GMFUnsafe`, whose notifications Sirius' `DRepresentationChangeListener` filters and Papyrus' label providers fan
  out again. The puppet keeps every rendered diagram's edit parts, so the cost grew with the number of sequence
  diagrams: building the Light Signal's 8 state machine and 40 sequence diagrams in one session stalled at the fifth
  sequence diagram (UI thread past 60 s, `/createDiagram` 504). An operand's `ConnectRectangleToGridEditPolicy` also
  queues that update whenever it activates (`createRowTolisten`). On the offscreen edit parts the policy stays
  installed (other sequence policies read its rows and columns) but its listeners are replaced by one that only
  re-reads rows and columns, and its update executor drops the update (the first dropped request is logged). The
  client sets message heights and operand ownership itself, which the policy left alone anyway. Checked again on each
  use of the edit parts, in case the policy was re-activated.
- **Saves without Sirius' reload**: Sirius' `ResourceSetSync` on Papyrus' model set took every `/save` (Papyrus'
  `ModelSet.save`, not Sirius' own save) for an outside change and reloaded the resource in a command of its own (the
  "housekeeping" operation after every save; 1–1.5 s with a few diagrams, past 60 s with 30 sequence diagrams open).
  Sirius' own remedy (`savedResources`, consumed by a file's first delta) does not hold: a large file is written in
  several flushes, each a delta. `ModelService.write` takes Sirius' `SessionResourcesSynchronizer` off the sync's
  clients while the files are written and puts it back after; outside changes are still `FileWatch`'s.
- Stress test: `tools/papyrus/scripts/stress_sequence.py` writes a synthetic project (`--write DIR`: 8 state machines
  of 12 states with guards and effects, 40 Interactions with 4 lifelines, 6 messages and an alt fragment; sizes are
  options), imports it (`--import`, the directory as the puppet sees it) and builds every diagram in one session the
  way a client that lays out diagrams from another tool's geometry does: `/createDiagram`, `/drop`, `/layout` (label
  wrap widths), `/route`, `/stmTexts`, `/svg` and `/save` per state machine, `/createDiagram`, `/sequenceViews` and
  `/save` per Interaction. It fails if any request took more than `--max-ms` (5000) on the UI thread, answered 5xx,
  if the UI-thread time per diagram grows with the diagrams already built (last quarter over first quarter of a
  phase, above `--max-growth`, 2), or the container log (`--log-cmd 'podman logs --since {since} <container>'`) shows
  an exception since the start;
  `--record` writes every request's timings (JSON lines). Before the fixes (measured with such a client, 8 state
  machine and 40 sequence diagrams): a 504 at the sixth sequence diagram's `/createDiagram` (UI thread busy in the
  grid update), then (grid fixed) `/save` growing from 1 s to past 60 s; after: 705 requests, at most 269 ms on the
  UI thread, no exception. The synthetic run: 360 requests, at most about 430 ms (a `/drop`), no exception, flat
  time per diagram; with the grid policy left alone the time per sequence diagram grows 2.75x over the 40 (fails).

### Diagram frames (`diagramFrame`, `FrameOps`, `DiagramFrameEditPart`)

A SysML diagram frame (a rectangle with a name tab, `stm [State Machine] … [ … ]`), as the EULYNX specifications draw
around their diagrams, in the notation of DB InfraGO's EULYNX Papyrus plugin (`com.eulynx.papyrus.specification.frame`,
Apache-2.0; `DiagramFrameEditPart` is adapted from it, see `NOTICE`): a notation `Shape` of type `PapyrusDiagramFrame`
without element, with `Bounds`, a `ShapeStyle` and an EAnnotation `com.eulynx.papyrus.statemachine.labels.frameKind`
(detail `kind`: `stm`, `bdd`, `ibd`, `uc`, …), first among the diagram's children (behind the content, so that in a
desktop editor clicks inside the frame reach the content). A model framed here shows its frames in a desktop Papyrus
with their plugin, and their frames show here.

- Title: their plugin computes it, `<kind> [<owner metaclass or Block>] <diagram name>`. The EULYNX PDFs' titles say
  more (`stm [State Machine] F_Control_Signal_Aspect - Behaviour [Functional Viewpoint - Subsystem Requirements -
  Functional Entity STD 1]`), so `title` is stored in an annotation of ours on the frame view
  (`benchwrap.papyrus.diagramFrame`, detail `title`); without it the computed title shows. Their plugin ignores it (a
  desktop Papyrus with their plugin shows the computed title).
- Drawing (`DiagramFrameEditPart.Figure`): the border in the line colour, a white tab with the lower right corner
  cut, the title at 4/3 px padding in the frame's font (`ShapeStyle`, set by the project's CSS `*` rule or
  `fontName`/`fontHeight`); the tab is as wide as the title measured the way the SVG export draws it (AWT). The body is
  not filled.
- `POST /diagramFrame?uid` adds the frame if there is none (default bounds: around the content, 10 px off), then sets
  `title` (null or "" = back to the computed title), `kind`, `x, y, w, h` (absolute = its Bounds: the frame lies on
  the diagram), `fontName`, `fontHeight`; `remove: true` deletes it. `/layout`/`/move` move and resize it like any node.
- A state machine diagram drawn like the PDF: the frame at the PDF's outer rectangle, the StateMachine shape at the
  same bounds, which the project's style sheet leaves without name, fill and rounded corners, so
  its border coincides with the frame's and the tab shows the title. Block definition, internal block and use case
  diagrams get one at the PDF's outer rectangle. Sequence diagrams get no SysML frame: the
  Interaction's frame already is one (its tab shows the SysML header, see "Sequence diagrams"), and the PDFs draw
  none around their scenarios.

### Cropping

`/svg` and `/svgmap` crop with one function (`RenderOps.crop`), so svgmap's `width`, `height` and `origin` are the
SVG's size and the diagram coordinate of its (0,0), always.

- A diagram with a frame (top-level views of type `PapyrusDiagramFrame`, `Interaction_Shape` or
  `StateMachine_Shape`): the frames' union + 6 px, grown to anything visible outside it: a shape, an edge or a label
  (with text) whose figure shows and has a size. Compartments and other non-shape helpers do not count (their content
  does).
- Otherwise GMF's `calculateImageRectangle` (every top-level figure and connection + 10 px), as before.
- What made the white space: GMF counts every top-level figure, painted or not. A sequence diagram has Papyrus' grid
  compartment (`GRILLING`, `GrillingEditpart`, the helper of its grid management) as a child of the diagram; its
  figure paints nothing in the export but `refreshVisuals` gives it the bounds (0, 0, 50, 1000), so every sequence
  diagram was exported from (0, 0) down to y = 1010 (e.g. LS SD 2.1.1: 812×1020 px for a 772×292 frame at 20,20;
  now 785×304). State machine diagrams lost the 10 px margin (6 now) and anything invisible outside the state
  machine. A scenario whose postcondition note hangs below the Interaction frame keeps it (it is visible).

### Change feed

Entries carry every Capella field (`seq, time, aird, route, user, client, objects, treeParents, diagrams, details,
target, undoes, branch, summary`) plus `model` (= `aird`) and a stable `op`: the route without its slash, except
`/undoMine` → `undo` and the spike's `/diagram` → `createDiagram`; a change outside any request is `external`.
Semantic objects are those of the `.uml` resources; a stereotype application is reported as its base element with the
feature named `"<Stereotype>::<attr>"` (as in `/object`), annotations as their element's `eAnnotations`. Notation
changes map to their diagram's uid. Read-only routes are not published.

## Deviations from the contract

- `/tree`: no tree filters (`hidden` is always 0, `/treeFilters` is absent).
- `/object`: `links` is always empty (no `hlink://` rich text in UML).
- `/svgmap`: `semanticId` = `targetId` (a SysML part is a model element of its own; Capella maps Part → type).
- ToolResult `added[].kind` is `node`/`edge` (Capella: the Sirius EClass, `DNode…`/`DEdge`); see the report about
  DiagramEditor.tsx:130.
- `/move`, `/layout`: no pinning (Papyrus has none), so `pinned` is always `[]` and `shifted` is `[]` (containers are
  not grown or siblings pushed aside as in Capella); `portsSnapped` is 0. Edges not in the request are re-anchored
  by GMF.
- `/drop`: only model elements (`id`); moving an existing view into another container (`element=`) is refused (400).
- `/dropTargets`: for a model element (`id`), the background (`""`) and the shapes where Papyrus' drop (into one of
  their compartments or onto the shape, as `/drop` tries them) would show it
  (its owner's shape, or a part typed by its owner), asked of the edit parts without executing; drops Papyrus accepts
  that change the model instead (a Block on a part re-types the part) are left out. `element=`: always `[]`.
- `/tool`: the IBD "Part" tool asks for the part's type in a dialog; headless, the dialog is cancelled and the tool
  does nothing (the response lists the dialog in `interactions`). Create the property with `/create` and drop it.
- `/menu`, `/menuRun`: not the real SWT menu (see "Context menu"); `checked` is never set and there is no
  `desktop` item.
- Not implemented: `/pin`, `/toolTargets`,
  `/reconnect*`, `/directEdit`, notes, `/filters`, `/treeFilters`, `/file`, and the Capella-only routes.

## Internal or fragile touchpoints

- `XMLResourceImpl.DETACHED_EOBJECT_TO_ID_MAP` (protected static, EMF) for the ids of deleted objects.
- Offscreen GMF edit parts (`OffscreenEditPartFactory`) are kept per diagram for the session, like an open editor's.
  Recreating them per request makes Papyrus' edit policies rewrite notation outside the command stack.
- A `java.lang.reflect.Proxy` stand-in for `IMultiDiagramEditor` is registered in headless registries. It has no
  active editor, and it silences the ServiceNotFound log on every edit-part refresh. Turn it off with
  `-Dpuppet.noEditorStub=true`.
- Papyrus' `ResourceUpdateService` (reload the editor when the model's files change on disk) is stopped in headless
  sessions (`disposeService()`, public): it tells its own saves apart only by the editor's save events, so every
  `/save` looked like an outside change and asked the editor stand-in for its site (an NPE per saved file).
  `FileWatch` takes its place: a file of an open model rewritten or deleted by something else than the puppet's save
  is reported as an interaction `{type: "papyrus-reload", detail: [files]}` (the model stays as it is in memory).
  Workspace deltas can arrive after the request that caused them, so the interaction may come with the next one.
- Undo groups use the model's `IOperationHistory` (EMF Workbench, public). When Papyrus' own undo of a drop or tool
  rolls back, a recorded inverse is applied instead and the broken operations are removed with
  `IOperationHistory.replaceOperation`. This happens for stereotyped shapes, whose transient stereotype-comment views
  break the recorded change description.
- Creation menus: `CreationMenuRegistry` (`org.eclipse.papyrus.infra.newchild`) read without its SWT menu factory.
- Palettes: `PapyrusDiagram.getPalettes()` and `.paletteconfiguration` models. Node tools use
  `CreateUnspecifiedTypeRequest`; edge tools use the GEF connection start/end protocol, unwrapping Papyrus' compound
  start command to its `ICommandProxy`.
- `ViewPrototype.instantiateOn` returns false even on success in 7.1, so the new diagram is found by comparison.
- `-Dpuppet.debugTx=true` logs every transaction's notifications.
- Sequence grid (`SequenceGrid`): `GridManagementEditPolicy`'s role `GRID_MANAGEMENT`, its fields
  `operationHistoryListener` and `coveredUpdateExecutor`, `OneShotExecutor.pending`, its public `updateRowsAndColumns`
  (package `referencialgrilling`, not exported: reflection).
- Saves: Sirius' `ResourceSetSync$MarkerAdapter.getSync()` and `ResourceSetSync.clients` (reflection; Sirius
  is not a dependency of the bundle).
- Layout (state machine diagram internals, `org.eclipse.papyrus.uml.diagram.statemachine`): `StateEditPart` /
  `StateMachineEditPart.getPrimaryShape()` and their compartment and name-label figures (label-zone measurement),
  the visual ids `*_NameLabel`, `*_RegionCompartment`, `Region_Shape`, `Transition_GuardLabel`, the region zone
  annotation keys, `CustomTransitionGuardEditPart`, `Custom{Entry,Exit,DoActivity}StateBehavior*EditPart` and
  `InternalTransitionEditPart` (subclassed; their figures replaced by `ColouredLabel`, which hides the
  `WrappingLabel` text flow and sets its protected `preferredTextSize`), `AutomaticCompartmentLayoutManager`'s
  width − 40 height query, GMF's SVG font size rule (`GraphicsToGraphics2DAdaptor.setFont`),
  `StateSemanticConnectionsStrategy` (subclassed,
  canonical strategy extension point of `org.eclipse.papyrus.infra.gmfdiag.canonical`),
  `PapyrusLabelEditPart.getPapyrusLabelLocator()` and `PapyrusLabelHelper` (infra.gmfdiag.common), GMF's internal
  `ForestRouter`/`OrthogonalRouter` classes (to report the drawn routing).
- Pseudostate names: `FloatingLabelHelper`'s separator blank and `MaskManagedFloatingLabelEditPolicy` under the
  role `IndirectMaskLabelEditPolicy.INDRIRECT_MASK_MANAGED_LABEL` (replaced through GMF's editpolicyProviders).
- Sequence labels: `CustomMessageName*EditPart`, `CustomInteractionNameEditPart` (subclassed),
  `MessageFigure.messageLabelFigure` (private field, reflection), the label helper setting the figure's text.
- The wrap-width annotation is the EULYNX plugin's (`com.eulynx.papyrus.statemachine.labels.labelWidth`/`width`);
  with that plugin installed in the same runtime both edit part providers claim `Transition_GuardLabel` at priority
  Highest (theirs draws the text uncoloured; which one wins is up to GMF).
- Control mode: `ControlModeManager.getInstance().getControlCommand(new ControlModeRequest(domain, package, uri))`
  (`org.eclipse.papyrus.infra.services.controlmode`, public), no dialog; only the sample uses it.
- Fragment and import classification is generic EMF (a resource root's `eContainer()` in another resource); the
  `.di`-is-a-fragment test in `/models` reads the project's `.uml` files as text (no model loading).
- Each model is its own session with its own copy of the files it imports: after `Fleet` is open, edits saved in
  `SysMLDemo` are not seen by `Fleet`'s read-only copy until that session is reopened.
