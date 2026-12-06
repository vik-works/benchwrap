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
| `GET /svg?uid` | GMF `DiagramSVGGenerator` export, cropped (figures + 10 px), no scaling; compartment scroll bars hidden |
| `GET /svgmap?uid` | `{width, height, origin, elements:[MapElement]}` + `diagram`, `context`; MapElement `{uid, name, targetId, semanticId (= targetId), type, icon, depth, parent, kind: node\|port\|edge\|note, box\|points, source?, target?, metaclass, stereotypes, viewType}` |
| `POST /set` body `{id, feature, value, baseVersion?, force?}` | `{id, feature, value, version, ms, interactions}`; 409 `{error:"conflict", conflict:{id, feature, baseVersion, version, value, by, route}}` |
| `POST /deleteElement?id` | `{executed, interactions}` (Papyrus edit service `DestroyElementRequest`; views go with it) |
| `POST /delete?uid&element[&fromModel=false]` | ToolResult `{op, commandLabel, undoLabel, executed, noop, ms, added, removed, semanticDelta, dirty, interactions}` |
| `POST /move?uid` body `{nodes:{viewUid:{x,y,w?,h?}}}` (absolute) | `{nodes, shifted:[], edges:0, portsSnapped:0, labelsMoved:0, unknown, ms, dirty, applied, pinned:[], interactions}` |
| `POST /undo` | `{undone, label, housekeeping, operations, interactions}` |
| `POST /undoMine` | `{undone, seq, how: stack\|inverse, reason?, result?\|sets?}` (Capella's rules) |
| `GET /changes?since&timeoutMs` | `{seq, reset, entries}`; entry as Capella plus `model` and `op` (below) |
| `GET /creatable?id` | `{id, types:[{type, label, group, icon, eClass, role?}]}` (new) |
| `POST /create?parent&type[&name][&role]` | `{created:[id], element, interactions}` (new); `type` = an element type id from `/creatable` |
| `GET /diagramKinds?id` | `{id, kinds:[{name, label, diagram:true, id, icon}]}` |
| `POST /createDiagram?id&kind[&name]` | `{uid, name, kind, ms, elements, diagram, interactions}`; `kind` = name, id or short kind (`BlockDefinition`) |
| `POST /drop?uid&id&target&x&y` | ToolResult + `placed`; `id` may be a comma list; `target` = view uid ("" = background); `x, y` absolute |
| `GET /palette?uid` | `{diagram, sections:[{id, label, icon, tools:[{name, label, kind: node\|edge, group, enabled, icon, doc}]}]}` |
| `POST /tool?uid&tool` + `container?, x, y` or `source, target`; `name?` | ToolResult |
| `GET /menu?where=tree\|diagram&target[&uid]` | `{ms, items:[{sep?, label, enabled, mode, icon, id?, children?}]}` (Capella's shape; see "Context menu" below); `target` = element or diagram uid (tree) or view uid (diagram) |
| `POST /menuRun?where&target[&uid]` body `{path:[label,…], value?}` | `{changed, created:[id], selection:[id], text:null, interactions}`; only items of mode `run`, `rename` (`value` = the new name) and `newDiagram` (`value` = optional name) run here |
| `GET /stack` | debug: the undo history with the route that pushed each operation |
| `GET /resources` | the model as a federation of files: `{model, resources:[{uri, path, name, kind, readOnly, dirty, roots:[{id,name,type,icon}], rootCount, parent?}]}`; `kind` = `model` (the .di's .uml), `fragment` (a controlled package, `parent` = the file it was controlled from), `import` (another workspace .uml the model references; `parent` = its model for a fragment of an import), `profile`, `library` (pathmap/plugin), `diagrams` (.notation/.di, `parent` = their .uml); `readOnly` = the editing domain's answer (Papyrus' read-only handlers) |
| `POST /sample?dir[&name][&federation=false]` | builds the SysML demo model (spike route); unless `federation=false`, also (idempotently, also on an existing model) a package `Interfaces`, a package `Subsystems` controlled into `Subsystems.uml/.notation/.di`, and a second root model `Fleet` in the project that imports `Interfaces` and types a part by `Vehicle` |

`features` advertised: `tree, object, search, diagrams, svg, set, undo, changes, move, delete, creatable,
createDiagram, drop, palette, resources, menus`.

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
- `/move`: no pinning (Papyrus has none), so `pinned` is always `[]`; edges are re-anchored by GMF, not by the request.
- `/drop`: only model elements (`id`); moving an existing view into another container (`element=`) is refused (400).
- `/dropTargets`: for a model element (`id`), the background (`""`) and the shapes where Papyrus' drop would show it
  (its owner's shape, or a part typed by its owner), asked of the edit parts without executing; drops Papyrus accepts
  that change the model instead (a Block on a part re-types the part) are left out. `element=`: always `[]`.
- `/tool`: the IBD "Part" tool asks for the part's type in a dialog; headless, the dialog is cancelled and the tool
  does nothing (the response lists the dialog in `interactions`). Create the property with `/create` and drop it.
- `/menu`, `/menuRun`: not the real SWT menu (see "Context menu"); `checked` is never set and there is no
  `desktop` item.
- Not implemented: `/notation`, `/layout`, `/route`, `/autoRoute`, `/pin`, `/toolTargets`,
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
- Control mode: `ControlModeManager.getInstance().getControlCommand(new ControlModeRequest(domain, package, uri))`
  (`org.eclipse.papyrus.infra.services.controlmode`, public), no dialog; only the sample uses it.
- Fragment and import classification is generic EMF (a resource root's `eContainer()` in another resource); the
  `.di`-is-a-fragment test in `/models` reads the project's `.uml` files as text (no model loading).
- Each model is its own session with its own copy of the files it imports: after `Fleet` is open, edits saved in
  `SysMLDemo` are not seen by `Fleet`'s read-only copy until that session is reopened.
