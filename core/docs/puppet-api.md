<!-- SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt) -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# Puppet HTTP API: the contract a second puppet must meet

Status: this describes the Capella puppet as it is (`tools/capella/puppet/src/benchwrap/capella/puppet/`, formerly package
`modelspaces.capella.puppet`). It is the contract the Papyrus/SysML (GMF, no Sirius) puppet has to meet. Since then the
tool-independent parts moved into the core bundle (`core/puppet/src/benchwrap/puppet/core/`: `Server` = the HTTP
skeleton and error format, `Ui`, `Json`, `ChangeFeed` = journal and undo bookkeeping, `Undo` = `/undoMine`, `Search`,
`Properties`, `IconCache`, `Ids`), and each tool implements the `Tool` SPI (in its `PuppetServer.java`: routes,
`/capabilities`, the read-only route list, model handle). File and line references below are to the code before that
move.

Path references are relative to `tools/capella/puppet/src/benchwrap/capella/puppet/` for `*.java`, to `core/app/backend/benchwrap/`
(formerly `capella_app/`) for `*.py` (unless the path says `scripts/`), and to `core/app/frontend/src/` for `*.ts(x)`.

## 1. Routes

Dispatch is by path only (`PuppetServer.java:86-337`): **the puppet ignores the HTTP method**. "M" is the method
callers use. Every route except `/changes`, `/health`, `/stats`, `/gc` and `/shutdown` runs serialized on the single
SWT UI thread (`Ui.call`). That serialization is the session's edit queue. `aird` is required on every
model-scoped route (see §2.2).

Legend:
- **Class**: **G** = generic (means the same in any EMF/GMF tool); **GS** = gmf-generic-but-impl-sirius; **C** =
  capella-specific.
- **Impl**: what the current code actually binds to (EMF, GMF, Eclipse workspace, Sirius, Capella).
- **Feed**: **RO** = listed in `ChangeFeed.READ_ONLY` (`ChangeFeed.java:43-45`), so incidental transactions are
  suppressed. **W** = publishes one change-feed entry. **(W)** = not listed and not meant to mutate, so any
  incidental transaction *is* published.
- **Used by**: backend route (`main.py` line) → frontend feature. "—" = no caller.

### 1.1 Lifecycle, diagnostics

| Route | M | Params / body | Response (key fields) | Used by | Feed | Class | Impl |
|---|---|---|---|---|---|---|---|
| `/health` | GET | – | `{ok, mode}` | `/api/status` main.py:81 → status bar | RO | G | – |
| `/stats` | GET | – | `{mode, startupMs, heap*, openSessions, uiCalls, uiAvg*Ms, threads}` | — (**unused**) | RO | G | JVM |
| `/gc` | POST | – | same as `/stats` | tools/capella/scripts/smoke.py:69 only | (W) | G | JVM |
| `/shutdown` | POST | – | `{ok}` | — (operator only) | (W) | G | – |
| `/import` | POST | `path` (abs dir with `.project`) | `{project, airds[]}` | startup `ensure_open` main.py:72; scripts | (W) | G | Eclipse workspace (lists `.aird`) |
| `/models` | GET | – | `[{aird, open}]` | main.py:69, `/api/status` main.py:82 | RO | GS | `.aird` scan, Sirius `SessionManager` |
| `/open` | POST | `aird` | `{aird, openMs, representations, heapDeltaMbNoGc}` | main.py:73 | (W) | GS | Sirius session; attaches feed |
| `/close` | POST | `aird` | `{closed}` | — (**unused**) | (W) | GS | Sirius session |
| `/save` | POST | `aird` | `{saved, seq, ms, interactions}`, where `seq` = last feed seq contained in the save | historian main.py:758-761; `/api/save` main.py:577 (no frontend caller) | RO | G | Sirius `Session.save` |
| `/openEditor` | POST | `uid, settleMs?, keep?` | `{editor, openMs, sessionBefore/After, editorDirty, changeCount, byFeature, changes}` | tools/capella/scripts/roundtrip.sh only (diagnostic) | RO | GS | real Sirius editor in hidden workbench |

### 1.2 Model browsing and properties

| Route | M | Params / body | Response (key fields) | Used by | Feed | Class | Impl |
|---|---|---|---|---|---|---|---|
| `/tree` | GET | `id?` (absent = root), `offset=0`, `limit=200`, `filters?` (csv; absent = defaults) | `{parent, offset, total, hidden, items:[{kind: object\|representation\|group, id, name, type, childCount, icon}]}` | `/api/tree` main.py:99 → ModelTree; agent `list_children` agent.py:217 | RO | G | **Capella** `CapellaNavigatorContentProvider` (Explorer.java:24,48) |
| `/treeFilters` | GET | – | `[{id, name, description, activeByDefault}]` | `/api/treeFilters` → FilterMenu | RO | G (CNF filters) | **Capella** viewer `capella.project.explorer` (TreeFilters.java:29) |
| `/object` | GET | `id`, `filters?` | `{id, version, name, type, icon, package, containingFeature, path[Ref], attributes[{name,value,type,kind,editable,literals?}], references[{name,derived,many,count,targets[Ref]}], representations[], links{hlinkId→Link}, treePath{steps,complete}, childCount}` | `/api/object` → Properties; agent agent.py:177,251,288,441 | RO | G | EMF reflective; icons, `hlink://` and treePath are Capella |
| `/search` | GET | `q`, `type?` (EClass or supertype name), `limit=25` | `{query, type, total, scanned, results:[{id,name,type,path,layer}]}` | agent `find_elements` agent.py:171; `/api/search` main.py:487 (no frontend caller) | RO | G | EMF scan; `layer` = Capella `HomeOps.layerOf` (SearchOps.java:63) |
| `/browse` | GET | `id` | `{id, element, referencing[], current[], referenced[], ms}` (category trees) | `/api/browse` → SemanticBrowser, **fetched on every selection** (App.tsx:157) | RO | C | Capella Semantic Browser providers |
| `/set` | POST | body `{id, feature, value, baseVersion?, force?}` | `{id, feature, value, version, ms, interactions}`; **409** `{error:"conflict", conflict:{id,feature,baseVersion,version,value,by,route}}` | `/api/set` main.py:708 → Properties; agent apply agent.py:408,415 (`force:true`) | W | G | EMF.Edit `SetCommand` |
| `/file` | GET | `path` (workspace-relative) | raw bytes, content type from extension | `/api/file` → RichText/RichEditor images | RO | G | Eclipse workspace |
| `/resources` | GET | – | `{model, resources:[{uri, path, kind: model\|fragment\|import\|profile\|library\|diagrams, readOnly, dirty, roots[Ref], parent?}]}`; feature `resources`. `/tree` items and `/object` carry `resource`, `/object` `readOnly`; `/set` and `/deleteElement` (and Papyrus `/create`) answer **403** `{error:"read-only: …", readOnly:{id, resource}}` on read-only files | `/api/resources` → Resources tab, tree badges | RO | G | EMF resource set (fragment = root's container in another resource); read-only: editing domain + Sirius permission authority + Capella library access policy |
| `/icon` | GET | `key` | `image/png`, `Cache-Control: immutable` | `/api/icon/{key}` → Icon.tsx, ContextMenu, RichText | RO | G | **Capella** `CapellaNavigatorLabelProvider` (Icons.java) |

### 1.3 Diagrams: listing, rendering, geometry

| Route | M | Params / body | Response (key fields) | Used by | Feed | Class | Impl |
|---|---|---|---|---|---|---|---|
| `/diagrams` | GET | – | `[{uid, name, kind, diagram:bool, loaded, targetId, icon}]` (`diagram:false` = table) | `/api/diagrams` → App/DiagramList; historian names main.py:752 | RO | GS | `DRepresentationDescriptor`s |
| `/svg` | GET | `uid` | `image/svg+xml` (export, cropped, no scaling) | `/api/diagram/{uid}/svg` → DiagramView | RO | GS | `DialectUIManager.export` (ModelService.java:169-187) |
| `/svgmap` | GET | `uid` | `{width, height, origin:[x,y], elements:[MapElement]}` (§2.8) | `/api/diagram/{uid}/map` → DiagramView hit-testing | RO | GS | GMF figures + Sirius `DDiagramElement` uids; Part→type (LayoutOps.java:291) is Capella |
| `/notation` | GET | `uid` | `{diagram, uid, nodes:[{uid,kind,mapping,name,visible,targetId,targetType,viewType,parent,border,pinned?,notation[4],abs[4],frame}], edges:[{uid,…,source,target,routing,sourceAnchor,targetAnchor,bendpoints,points}], labels:[{id:"<owner>:<viewType>",owner,viewType,text,offset,abs}]}`. Papyrus: same shape without `mapping`/`pinned`; `targetType` = metaclass, `routing` = what the figure draws (`oblique`\|`rectilinear`\|`tree`), labels add `uid` (the label view) and `width` (wrap width, if set) | backend only: elk main.py:162, auto_route :327, route_all :349 | RO | GS | GMF notation + Sirius uids/mappings |
| `/elements` | GET | `uid` | `[{uid, kind (Sirius EClass), mapping, name, visible, targetId, targetType, parent, source?, target?, gmf}]` | agent `current_diagram` agent.py:200; scripts | RO | GS | Sirius `DDiagramElement` dump (debug-grade) |
| `/scenario` | GET | `uid` | `{id,name,kind,diagram,precondition,postcondition,lifelines[],rows[],messages,unmapped[]}` | `/api/diagram/{uid}/scenario` → ScenarioOutline | RO | C | Capella `Scenario` |
| `/table` | GET | `uid` | `{uid,name,kind: cross\|edition,description,headerWidth,editableCells,hint,columns[],lines[{…,cells[]}]}` | `/api/table/{uid}` → TableView | RO | C | Sirius tables (Capella matrices) |
| `/filters` | GET | `uid` | `{filters:[{name,label,active}], layers:[{name,label,active}]}` | `/api/diagram/{uid}/filters` → DiagramFilters | RO | GS | Sirius filters / optional layers |
| `/diagramKinds` | GET | `id` | `{id, kinds:[{name,label,diagram}]}` | `/api/kinds/{id}` → NewDiagram | RO | GS | Sirius `RepresentationDescription`s for element |
| `/home` | GET | – | `{pages:[{id,label,title,layer,short,doc,sections[{activities[]}]}], other{layer→reps}}` | `/api/home` → Home (start page) | RO | C | Capella Activity Explorer |

### 1.4 Diagram editing

| Route | M | Params / body | Response (key fields) | Used by | Feed | Class | Impl |
|---|---|---|---|---|---|---|---|
| `/palette` | GET | `uid`, `all?` | `{diagram, sections:[{id,label,icon,tools:[{name,label,kind: node\|container\|edge\|tool,group,enabled,icon,doc}]}]}` | `/api/diagram/{uid}/palette` → Palette/DiagramEditor | RO | GS | Sirius tool descriptions |
| `/toolTargets` | GET | `uid, tool, source?` | `{tool, kind, source, targets:[viewUid\|""], ms}` (`""` = background) | `/api/diagram/{uid}/targets` → armed tool highlighting | RO | GS | Sirius preconditions (dry-run) |
| `/tool` | POST | `uid, tool`, `container?` \| `source&target` \| `element`, `x?, y?` (abs), `name?`, `show?/hide?` (csv answers to transfer dialog), `pick?` (csv ids chosen in a selection dialog; enumeration literals such as a combined fragment's operator by name), scenarios: `after?` (the event the new one follows), `cover?` (instance role ids) (§1.7); javadoc also `confirm, sync` | ToolResult `{op, commandLabel, undoLabel, executed, noop, ms, added:[{uid,kind,name,targetId,parent}], removed[], semanticDelta, dirty, placed?, place?, interactions}` | `/api/diagram/{uid}/tool` main.py:297 (+auto_route) → palette click | W | GS | Sirius `IDiagramCommandFactory` |
| `/tools` | GET | `uid` | `[{name,label,type,mappings[]}]` | tools/capella/scripts/mutate.py only (superseded by `/palette`) | RO | GS | Sirius |
| `/delete` | POST | `uid, element` (view uid), `fromModel=true`, `via?`, `dialogs?` | ToolResult | `/api/diagram/{uid}/delete` main.py:407 → Delete dialog | W | GS | Sirius hide; model delete via Capella `CapellaDeleteCommand` |
| `/directEdit` | POST | `uid, element, text` | ToolResult | `/api/diagram/{uid}/rename` main.py:397 → F2 | W | GS | Sirius direct-edit tool |
| `/move` | POST | `uid`, body `{nodes:{uid:{x,y,w?,h?}}}` (abs) | layout result + `pinned` (moved boxes get pinned) | `/api/diagram/{uid}/move` main.py:313 (+auto_route) → drag/resize | W | GS | GMF Bounds + Sirius pin |
| `/layout` | POST | `uid`, body `{nodes:{uid:{x,y,w?,h?}}, edges:{uid:{points}}, labels:{id:{x,y}}}` (abs; `points` = the whole polyline, first/last on the boxes). Papyrus also takes per edge `routing` (`rectilinear`\|`oblique`\|`tree`; `manhattan`/`straight` accepted) and, instead of `points`, `bendpoints` (interior) with optional `source`/`target` end points (else computed on the boxes); per label `w` (wrap width, transition guard labels) and the label view's own uid as id | `{nodes, shifted[], edges, portsSnapped, labelsMoved, unknown[], ms, dirty, applied:{edges}, interactions}`; Papyrus adds `applied.labels`, `regions` (region views that followed their state), `corrected?` | `/api/diagram/{uid}/elk` main.py:170 → ELK button | W | GS | GMF Bounds/bendpoints/anchors, Sirius uids |
| `/route` | POST | `uid`, body `{edges:{uid:{points}}}` | as `/layout` | `/api/diagram/{uid}/route` main.py:351 → Route button | W | GS | = `/layout` |
| `/autoRoute` | POST | as `/route` | as `/layout` | backend `auto_route` main.py:338 after tool/move/drop/reconnect | W (auxiliary: undone with the preceding op, ChangeFeed.java:106) | GS | = `/layout` |
| `/pin` | POST | `uid, elements` (csv view uids), `pinned=true` | `{changed, pinned}` | `/api/diagram/{uid}/pin` → pin badge, Unpin all | W | GS | Sirius arrange constraints |
| `/dropTargets` | GET | `uid`, `element` (view) \| `id` (model element) | `{element, id, targets[], ms}` | `/api/diagram/{uid}/dropTargets` → drag feedback | RO | GS | Sirius DnD tools (dry-run) |
| `/drop` | POST | `uid`, `element`\|`id`, `target` (`""` = background), `x, y` | ToolResult + `placed`, `place` | `/api/diagram/{uid}/drop` main.py:362 → tree→diagram, re-parent | W | GS | Sirius DnD tools |
| `/reconnectTargets` | GET | `uid, edge, end: source\|target` | `{edge, end, targets[], ms}` | → edge-end drag feedback | RO | GS | Sirius reconnect tools |
| `/reconnect` | POST | `uid, edge, end, to` | ToolResult | `/api/diagram/{uid}/reconnect` → edge-end drop | W | GS | Sirius reconnect tools |
| `/noteCreate` | POST | `uid, x, y, text?` | `{uid, interactions}` | `/api/diagram/{uid}/note` → Note tool | W | G | pure GMF notation |
| `/noteText` | POST | `uid, view`, body `{text}` | `{ok, interactions}` | `…/note/text` | W | G | pure GMF |
| `/noteMove` | POST | `uid, view, x, y, w?, h?` | `{ok, interactions}` | `…/note/move` | W | G | pure GMF |
| `/noteDelete` | POST | `uid, view` | `{ok, interactions}` | `…/note/delete` | W | G | pure GMF |
| `/filter` | POST | `uid, name, on, kind: filter\|layer` | `{changed, interactions}` | `/api/diagram/{uid}/filter` → DiagramFilters | W | GS | Sirius filters / layers |
| `/tableCell` | POST | `uid, line, column, value` | `{executed, interactions}` | `/api/table/{uid}/cell` → TableView | W | C | Sirius table cell tools |
| `/createDiagram` | POST | `id, kind, name?` **or** `activity, id?, name?` | `{uid, name, kind, ms, elements}` or `{needsTarget, kind, what, candidates[]}` | `/api/diagrams` POST main.py:558 → NewDiagram (kind), Home (activity) | W | GS (kind) / C (activity) | Sirius `DialectManager`; Capella activities |
| `/sync` | POST | `uid` | `{ms, missingBefore, missingAfter}` | tools/capella/scripts/mutate.py only | (W) | GS | GMF canonical sync of Sirius |
| `/refresh` | POST | `uid` | `{ms, elementsBefore, elementsAfter}` | — (**unused**; renders refresh lazily via `ensureFresh`) | (W) | GS | Sirius refresh |

### 1.5 Menus, model-level ops, undo, feed, import

| Route | M | Params / body | Response (key fields) | Used by | Feed | Class | Impl |
|---|---|---|---|---|---|---|---|
| `/menu` | GET | `where: tree\|diagram`, `target?`, `uid?` | `{ms, items:[{sep?, label, enabled, mode: run\|copy\|delete\|deleteFromDiagram\|select\|newDiagram\|rename\|sub\|desktop, checked, icon, id, children}]}` | `/api/menu` → ContextMenu (tree + diagram); agent `_creatable` agent.py:190 | **(W)** Capella: not in READ_ONLY; RO Papyrus | C / P | Capella: real SWT menus of Capella explorer/editor; modes by label (MenuOps.java:151-190, RUN list :185). Papyrus: the model explorer's menu built from its services (papyrus MenuOps.java), see tools/papyrus/puppet/README.md |
| `/menuRun` | POST | `where, target?, uid?`, body `{path:[label,…], value?}` | `{changed, created[ids], selection[ids], text, interactions}` | `/api/menu/run` → menus; **agent create** agent.py:400 | W | C / P | Capella: clicks the SWT item. Papyrus: runs the item (`value` = the new name for mode `rename`) |
| `/stmTexts` | GET / POST | `id` (Transition or State); POST body `{trigger?, guard?, effect?, entry?, do?, exit?}`, each `{text, refs:[{start,length,id}], kind?}` | GET: `{kind: transition\|state, …texts {text, refs:[{start,length,id,name,type}], host}, readOnly, candidates:[{id,name,metaclass,type,scope}]}`; POST: the same without candidates + `changed`, `noop` | `/api/stmTexts/{id}` (GET, POST; POST under the element's lease, 423) → Properties "Transition"/"State" (StmTexts.tsx, ExprField.tsx) | W (POST) | P | Papyrus only, feature `stmTexts`; the one route that dispatches on the method. UML as the EULYNX models hold it, references in DB InfraGO's TextReferences annotation: tools/papyrus/puppet/README.md "State machine texts" |
| `/deleteElement` | POST | `id` | `{executed, interactions}` | `/api/element/{id}/delete` → tree delete; agent agent.py:420 | W | G | Capella `CapellaDeleteCommand` |
| `/undoMine` | POST | header `X-Puppet-User`; `from?, to?` (a group of change-feed seqs) | `{undone, seq, how: stack\|inverse\|group, reason?, result?\|sets?}`; a group: `{group:{from, to, undone, seqs}, complete}` | `/api/undo` with user (with the user's latest scenario build as from/to) | W | G | feed op log + command stack (core `Undo`) |
| `/undo` | POST | – | `{undone, label, housekeeping, interactions}` | `/api/undo` anonymous main.py:570 | W | G | command stack |
| `/flushUndo` | POST | – | `{flushed, globalOperationsDisposed}` | tools/capella/scripts/soak_mutate.py only | (W) | G | command stack |
| `/stack` | GET | – | `{stackClass, …, undoHistory\|commands}` | — (**unused**, debug) | RO | G | command stack |
| `/changes` | GET | `since=-1`, `timeoutMs=25000` | `{seq, reset, entries[]}` (§2.5). HTTP thread, long poll | `feed_loop` main.py:597 → SSE `/api/events` → App.tsx:173; historian | RO | G | EMF `ResourceSetListener` |
| `/importCompare` | GET | `incoming, ancestor` (container paths of `.capella` files), `branch` | `{token, branch, differences:[{index,op,id,name,type,feature?,value?,parent?,conflict}], incoming, liveOnly, ms}` | `/api/import/preview` main.py:804 → Incoming | (W) | C | EMF Diff/Merge + Capella policies |
| `/importMerge` | POST | body `{token, indices?}` | `{merged, chosen, branch, ms, seq, interactions}` | `/api/import/merge` main.py:821 → Incoming | W | C | EMF Diff/Merge |
| `/undoCommit` | POST | body `{before, after, commits, subject, expectSeq}` (semantic files before / after the commits) | `{undone, how: history, merged, differences, seq, ms}` or `{undone: false, reason, details}` | `/api/undo` main.py (undo from the history, core/docs/undo-after-resume.md) | W | C | EMF Diff/Merge, refused on conflicts |

**Dead or unused:**
- `/probe` is in `READ_ONLY` (ChangeFeed.java:45) but no route has that name. The entry is dead.
- Routes with no caller in the backend, frontend or scripts: `/stats`, `/close`, `/refresh`, `/stack`, `/shutdown`
  (operator only).
- Routes used by scripts only: `/tools`, `/sync`, `/flushUndo`, `/gc`, `/openEditor`, `/elements` (also the agent).
- Backend routes with no frontend caller: `/api/search` and `/api/save`.
- `/menu` is missing from `READ_ONLY`, although listing a menu selects the element and opens a hidden editor. Any
  transaction that causes is published. This is probably an oversight.

### 1.6 Model relations and connections (LinkOps.java)

What Capella keeps as link elements (involvements, allocations) or as many-valued references, and the exchanges and
transitions its diagrams draw as edges: plain model operations, no diagram involved. `/set` refuses all of them
(derived, containment or many-valued features). Each write is **one** EMF `RecordingCommand` on the session's command
stack (`/unlink` of a link element: Capella's `CapellaDeleteCommand`, which also removes the views showing it), so it
is one attributed change-feed entry with a `summary` and a `target` (the source; for `/connect` the new element), and
`/undoMine` takes it back on the stack. Feature: `link`, `connect` in `/capabilities`.

| Route | M | Body | Response (key fields) | Used by | Feed | Class | Impl |
|---|---|---|---|---|---|---|---|
| `/link` | POST | `{relation, source, target, dryRun?}` | `{ok, relation, source, target, link (id of the link element, null for a reference), linkType, summary, version, ms, interactions}`; `dryRun`: `{ok, dryRun, summary}` and nothing changes | `/api/link` → assistant `link` step (and its plan check, dry run), showcase_golden.py | W | C | Capella metamodel: factories + owning containments (below) |
| `/unlink` | POST | `{relation, source, target, dryRun?}` | `{ok, relation, source, target, removed (link id or null), summary, ms, interactions}`; **404** no such link | `/api/unlink` | W | C | `CapellaDeleteCommand` on the link element; reference remove |
| `/connect` | POST | `{kind, source, target, name?, trigger?, dryRun?}` | `{ok, kind, id, type, name, source, target, ports[] (the exchange's ends), container, summary, version, ms, interactions}` | `/api/connect` → assistant `connect` step, showcase_golden.py | W | C | Capella helpers `FunctionalExchangeExt`, `ComponentExchangeExt`, `CapellaElementExt.creationService` |

Relations (`/link`, `/unlink`), source → target:

| relation | source | target | creates (owned by the source) |
|---|---|---|---|
| `involves` | any capability (`AbstractCapability`) | function (`AbstractFunction`) | `AbstractFunctionAbstractCapabilityInvolvement` in `ownedAbstractFunctionAbstractCapabilityInvolvements` |
| `involves` | any capability | `FunctionalChain` | `FunctionalChainAbstractCapabilityInvolvement` |
| `involves` | SA `Capability` | `SystemComponent` (actor or the system) | `CapabilityInvolvement` in `ownedCapabilityInvolvements` (`involvedSystemComponents` is derived from them) |
| `involves` | `OperationalCapability` | `Entity` (or operational actor) | `EntityOperationalCapabilityInvolvement` |
| `involves` | `CapabilityRealization` (LA/PA) | component (`CapabilityRealizationInvolvedElement`) | `CapabilityRealizationInvolvement` |
| `involves` | `Mission` | `SystemComponent` | `MissionInvolvement`; `Mission` → `Capability`: `CapabilityExploitation` |
| `allocates` | component, actor, entity (`Component`) | leaf function | `ComponentFunctionalAllocation` in `ownedFunctionalAllocation` (sourceElement = component, targetElement = function) |
| `available_in` | capability, function or functional chain | `State` or `Mode` | adds to the many-valued `availableInStates` (no link element) |

Connections (`/connect`):

| kind | source → target | creates |
|---|---|---|
| `functional_exchange` | leaf function → leaf function (not the same) | `FunctionalExchangeExt.createFunctionalExchange`: an output `FunctionPort` on the source, an input port on the target, the exchange in their common ancestor function (what the SAB/SDFB edge tool does); `name` |
| `component_exchange` | component/actor → component/actor (each with a Part) | as the architecture blank tool: a `FLOW` `ComponentPort` OUT on the source and IN on the target, a `FLOW` `ComponentExchange` in the default container (`ComponentExchangeExt.attachToDefaultContainer`); entities (OA): a `CommunicationMean` without ports |
| `transition` | state/mode/pseudo state → state/mode in the **same region** | `StateTransition` in the region; `name`; `trigger` sets `triggerDescription` (what the mode/state machine diagram shows as the trigger when no event is referenced) |

Refusals, all before anything changes: **400** wrong metaclass pair, ends in different Arcadia layers
(`BlockArchitecture`s), non-leaf function for `allocates`/`functional_exchange`, a transition across regions, into an
initial or out of a final state, a mode to a state; **409** duplicate (already involved / allocated / available; the
same named exchange between the same functions; the same transition and trigger), a function allocated to another
component already (`unlink` it first); **403** read-only resource (`ResourceOps.checkWritable` on the element that
changes: the source, the exchange's functions and container, the region). `dryRun: true` runs exactly these checks.
`/connect` returns the new element's id for later steps (the assistant's `$ref`).

Backend (main.py): `POST /api/link`, `/api/unlink`, `/api/connect` pass the body on (same fields), refuse with 423
while someone else holds a lease on either end (like `/api/set`), and are open in the public sandbox (its body and
field size caps apply). `POST /api/diagrams/compose {target, kind, name?, elements:[ids], layout?}` (or `{uid,
elements}` for an existing diagram) is a composition of existing routes, not a puppet route: `/createDiagram`, then
per element not yet shown a `/drop` as a person drags it from the tree (`/dropTargets`: on the background; a function
only onto the box of a component it is allocated to, since a drop elsewhere would allocate or move it), the dropped
boxes unpinned, then the backend's ELK (`/api/diagram/{uid}/elk`). Contextual diagrams show related elements by
themselves (a CC its involved actors, an MSM the region's states and transitions). Answer `{uid, created, name, kind,
shown[], dropped[], notShown:[{id, name, reason}], layout}`; each drop is its own change-feed entry.

Reading them back: `/object` lists the derived references (`involvedSystemComponents`, `involvedAbstractFunctions`,
`involvedFunctionalChains`, `availableInStates`, `allocatedFunctions` on a component, `allocatingSystemComponents` /
`allocationBlocks` on a function, `outgoing`/`incoming` exchanges).

### 1.7 Building scenarios (SequenceOps.java, ScenarioOps.java)

A scenario is built from Capella's own tools, one ordered call each, as a person would on the diagram (the backend's
`POST /api/scenario/build` runs the steps `scenario_dsl.compile` makes from scenario text; core/docs/scenario-dsl.md
§4):

| step | route | notes |
|---|---|---|
| scenario + diagram | `/createDiagram activity=<home-screen activity> id=<capability> name=` | e.g. `…sa.NewExchangeScenarioAdapter`: Capella's `NewScenarioRepresentationCommand` makes the Scenario (kind) and its diagram in one command; on an ES Capella adds the system's lifeline, which the builder deletes (`/delete fromModel=true`) so that the lanes follow the text |
| lifeline | `/tool tool=add.multiple.lifelines.for.an.existing.actor\|…component pick=<part>` | appended at the right; the `actors` tool (insert/remove dialog) orders by the model instead |
| message | `/tool tool=functional.exchange source=<view> target=<view> pick=<exchange> after=<event>` | source/target: the sender's / receiver's innermost open execution view, else the lifeline's default execution (`/scenario` lifeline `views[1]`); Capella opens an execution on the receiver (in `opens`) |
| function / mode / state | `/tool tool=allocated.function\|state.mode container=<view> pick=<function\|mode> after=` | on an execution: inside it |
| combined fragment | `/tool tool=alt\|loop\|par cover=<roles> after=`, others `tool=other.combined.fragment pick=OPT\|CRITICAL\|…` | `added` has the fragment and its first operand |
| operand | `/tool tool=operand container=<fragment view>` | a new last operand; events go in with `after=<operand>` (at its top) |
| guard, pre/postcondition | `/scenarioCondition {id, which: guard\|pre\|post, text}` | below |

`after=` takes the id of a message (after its last end), an execution (after its end), a state fragment, a combined
fragment (after its end), an interaction use, or an operand (inside it, at its top); without it the new element goes
after everything. Each tool call is one change-feed entry; a scenario of n events is about n + lifelines + 3
entries (sunny-day showcase: 24, rainy day: 31).

`POST /scenarioCondition {id, which, text}` (feature `scenarioCondition`): a scenario's `preCondition` /
`postCondition` or an interaction operand's `guard`, as Capella stores them: a `Constraint` owned by the element
(`ownedConstraints`) whose `ownedSpecification` is an `OpaqueExpression` (`bodies=[text]`,
`languages=[capella:linkedText]`, as the IFE sample's guards). A constraint the element owns is rewritten; an empty
text removes it. One `RecordingCommand`, one attributed change-feed entry (summary, target = the element); 400 for a
`which` that does not fit the element, 403 read-only. Answer `{ok, id, which, constraint, text, summary, ms}`. `/set`
cannot do this (containment).

**Grouped undo** (feature `undoGroup`): `/undoMine?from=A&to=B` — if the caller's latest operation has a seq in
[A, B], all the caller's operations in that range are undone, latest first, each as its own undo entry (the usual
rules: refused if someone else changed the same elements since; stops at the first refusal, `complete: false` with its
`reason`); otherwise it is the ordinary `/undoMine`. The backend keeps, per user, the seq range of each scenario it
built (`/api/scenario/build`, in memory) and passes the latest on `/api/undo`, so one undo removes a whole scenario
(0.1 s for 31 entries) and the next one whatever came before.

## 2. Implicit contract

### 2.1 Identifiers

| Id | What it is now | Where | Papyrus equivalent / note |
|---|---|---|---|
| element `id` | `EcoreUtil.getID(o)`: Capella's `id` EAttribute (UUID). Resolved by `Resource.getEObject(id)` over the semantic resources, then over all resources | ModelTree.java:46-60 | **UML has no ID attribute, so `EcoreUtil.getID` returns null.** One helper for both tools: `getID(o)`, else `o.eResource().getURIFragment(o)` (the in-memory xmi:id for XMI resources, no XML parsing; for Capella it equals the `id`). Resolve with `Resource.getEObject(id)` as today. The feed drops objects without an id (ChangeFeed.java:252-255), and so does search (SearchOps.java:51). |
| diagram `uid` | Sirius `DRepresentationDescriptor.getUid()`. This is not the `DDiagram` uid and not the GMF `Diagram` id | ModelService.java:149, ChangeFeed.java:418-432 | the GMF `Diagram` xmi:id in `.notation` |
| view `uid` (svgmap/notation/tool targets) | Sirius `DDiagramElement.getUid()` for nodes, ports and edges | LayoutOps.java:168,299 | GMF `View` xmi:id |
| note `uid` | the GMF `View` XMI id (no Sirius element) | NoteOps.java:47 | same scheme. NoteOps is already the Papyrus model |
| label id | `<owner view uid>:<GMF view type>`, e.g. `…:6001` | LayoutOps.java:233 | the visual IDs differ per GMF editor |
| tree group id | `x:` + SHA-1(parentKey\|class\|label), kept in memory only. Invalid after a restart | Explorer.java:58-87 | any opaque id. The client reloads on `reset` |
| `targetId` vs `semanticId` | `targetId` = what the view represents. `semanticId` = what the user means (Capella Part → its type) | LayoutOps.java:288-302 | usually equal (UML Property → type is optional) |
| representation in tree/object | `kind:"representation"`, `id` = diagram `uid` | Explorer.java:123, ModelTree.java:133 | same |

Diagram uids and element ids share one namespace on the client. `RichText` links (`hlink://<id>`) can resolve to
either (ModelTree.java:160-175). A diagram `kind` is the Sirius description name. The frontend treats a kind
matching `/scenario|sequence/i` as a sequence diagram (App.tsx:390,568).

### 2.2 `aird` = model handle
- `aird` holds the **workspace path of the session file** (`/Project/Model.aird`), and it is the session key
  (ModelService.java:99-109). The frontend never sends it. The backend injects it into every call
  (main.py:56,717,752,759,813,825), from `PUPPET_AIRD` (main.py:39).
- Proposal: rename the parameter to **`model`** (an opaque handle: the workspace path of the model's root resource,
  `.aird` for Capella, `.di` for Papyrus). Rename the `/models` item field `aird` to `model` too, and the
  change-feed field `aird` likewise. Accept `aird` as an alias during the transition. Rename the env var
  `PUPPET_AIRD` to `PUPPET_MODEL`.
- Done: both puppets take **`model`**, with `aird` and `di` as aliases (old clients keep working); the backend sends
  `model` (only `aird` to a Capella puppet too old for `/capabilities`) and reads `PUPPET_MODEL`, `PUPPET_AIRD` still
  honoured. The `/models` and change-feed fields are unchanged (Capella: `aird`; Papyrus: `model`, `aird`, `di`).

### 2.3 Attribution headers
- Browser → backend: `X-Client-Id` (a per-tab random id, api.ts:121-132) and `X-User` (the display name,
  **percent-encoded UTF-8**, api.ts:136-139).
- Backend → puppet: `X-Puppet-Client` and `X-Puppet-User`, forwarded verbatim, so the user is still encoded
  (main.py:53-55,716,823). The puppet stores them opaquely and tags the request with them (PuppetServer.java:82-83).
  It puts them into feed entries and into `/undoMine` ownership (PuppetServer.java:178).
- Decoding happens downstream: main.py:612,722 and UndoOps.java:44. The agent marks its writes as
  `"<user> (assistant)"`, re-encoded (agent.py:388).
- Contract: treat both values as opaque strings, compare them byte-for-byte, and echo them unchanged.

### 2.4 Concurrency, locking, conflicts
- One UI thread serializes all model work. The default timeout is 60 s (`puppet.callTimeoutMs`), and a timeout
  returns **504** (Ui.java:56,126). `/importCompare`, `/importMerge` and `/undoCommit` allow 300 s.
- **One request = one feed entry**: transactions inside a request are merged and flushed when the request ends
  (Ui.java:109; ChangeFeed.java:286-309).
- Optimistic versions are enforced in the **puppet**, on `/set` only. `version(id)` = the seq of the last feed
  entry that touched the object. `/object.version` exposes it. If `baseVersion < version` and `force` is not set,
  the puppet returns **409** with the current value and the last writer (PropertyOps.java:61-66). `/set` flushes
  before it returns, so the returned `version` is the edit's own seq.
- Leases live in the **backend** only (main.py:664-705). `/api/lock` returns 409 when someone else holds the
  lease. `/api/set`, rename, delete, menuRun, deleteElement and agent apply return **423** `{error:"locked", holder}`
  when the `targetId` is leased (main.py:288-294). The puppet knows nothing about leases.
- No other mutating puppet route checks versions.

### 2.5 Change feed
- `GET /changes?since=S&timeoutMs=T` waits while `seq == S`, then returns `{seq, reset, entries}`. `reset` is true
  if `S > seq` (the puppet restarted) or if the entries after `S` were evicted (the ring holds 2000)
  (ChangeFeed.java:435-451). `since=-1` answers immediately. The backend restarts at the new `seq`, and broadcasts
  `{type:"reset"}` when `d.seq < since` (main.py:604).
- Entry fields (ChangeFeed.java:377-379):

| Field | Meaning |
|---|---|
| `seq`, `time` | global sequence number; epoch ms |
| `aird` | model handle |
| `route` | **puppet route path** that caused the change (null for background jobs). **Consumers branch on it**: App.tsx:217 (`/createDiagram`, `/delete` → reload the diagram list), historian.py:160-177 (`/layout`, `/createDiagram`, `/route`, `/autoRoute`, `/pin`, `/move`, `/undo*`, `/import*`), ChangeFeed.java:106-111 (`/autoRoute` is auxiliary; `/undo*` is an undo). **Route names are part of the contract.** |
| `user`, `client` | the opaque headers from §2.3 |
| `objects` | `{elementId: [featureName…]}`, semantic objects only |
| `treeParents` | element ids whose tree level must reload; `""` = root |
| `diagrams` | diagram `uid`s whose picture changed (notation-only changes) |
| `details` | ≤100 of `{op:"set",id,name,type,feature,old,new}` / `{op:"add"\|"remove",id,name,type,parent,parentName,feature}`; rich text stripped, 140 chars |
| `target` | the element the user acted on (side effects come second) |
| `undoes`, `branch`, `summary` | undo of seq N; import branch; a one-line gesture description (drop, reconnect, menu run) |

- "Semantic" is decided per resource: the `.capella`, `.capellafragment` and `.melodymodeller` file extensions, or
  any resource in the session's semantic resources (ChangeFeed.java:404-415). Papyrus: `.uml` plus the profile
  applications. Notation objects map to their diagram uid through `representationOf` (Sirius-specific,
  ChangeFeed.java:418-432).
- Undo per user (UndoOps.java) depends on the op log. If the latest op is still on top of the stack, undo pops the
  stack. Otherwise it applies the exact inverse of single-valued sets. A structural or notation op that is no
  longer on top cannot be undone. The undo is refused if a later op overlaps the same objects or diagrams.

### 2.6 Errors and side-channel
- Puppet errors return `{error: String(e), trace, interactions}`. The status is **400** for
  `IllegalArgumentException` (missing parameter, `no object <id>`, a refused tool), **504** for a UI timeout,
  **500** otherwise, and **404** `{error:"no route …"}` for an unknown path (PuppetServer.java:334-351). A route
  the tool version has no API for answers **501** `{error, notAvailable:true}` (NotAvailable.java; Capella 5.1:
  creating a scenario, src-5/.../Compat.java).
- The agent relies on "unknown id ⇒ any 4xx" to validate ids (agent.py:250-255).
- The backend re-raises errors as FastAPI `{detail}` with the same status (main.py:57-62). The frontend reads
  `.detail` (api.ts:255-266). A puppet that is down gives **502** (main.py:895-897).
- `interactions` (most mutating responses carry it) lists dialogs and callbacks that were answered headlessly:
  `{type:"dialog",dialog,title,available,shown,action,moved?}`, `{type:"callback"|"capella-confirm",question,detail,answer}`
  (api.ts:98-100). The frontend re-asks the transfer dialog in the browser (DiagramEditor.tsx:123-128).
- Response headers `X-Puppet-Total-Ms`, `X-Puppet-Ui-Queue-Ms` and `X-Puppet-Ui-Work-Ms` carry timings. The
  backend relays the total for `/svg` as `X-Puppet-Ms` (main.py:128).

### 2.7 Icons
- `key` = the first 12 hex chars of SHA-1(PNG bytes), so it is content-addressed and the cache is immutable
  (Icons.java:46-47).
- Keys are registered **in memory when a response first hands them out**. A key the puppet has not emitted since its
  last start returns 400, which the backend turns into 404 (main.py:131-137).
- `icon` may be null. The frontend then shows a two-letter badge built from the type name (Icon.tsx, ModelTree.tsx:205).
- Icons appear on tree items, `Ref`s, objects, diagrams, svgmap elements, palette tools and sections, and menu
  items.

### 2.8 SVG and svgmap (what DiagramView assumes)
- The SVG is shown as an opaque `<img>` blob (DiagramView.tsx:150-153,688). **No ids, classes or structure inside
  the SVG are used.** All interaction runs against `/svgmap`, drawn in a transparent overlay `<svg>` of size
  `width×height` (DiagramView.tsx:83-85,689).
- `/svgmap` must be in **the SVG's pixel space**:
  - `width`/`height` equal the exported image.
  - The export uses no scaling (1 diagram unit = 1 px) and is cropped like the GMF export (content bounds + 10 px)
    (LayoutOps.java:265-278). The Papyrus puppet crops a diagram that has a frame (SysML diagram frame, a sequence
    diagram's Interaction, a StateMachine) to the frame + 6 px, grown to anything visible outside it; svgmap's
    `width`/`height`/`origin` are that same rectangle (tools/papyrus/puppet/README.md, "Cropping").
  - `origin` = the diagram coordinate of SVG (0,0). Element coordinates are `abs − origin`.
- Every coordinate the client sends back (`/tool x,y`, `/move`, `/drop`, notes) is **absolute** = map + origin
  (DiagramView.tsx:31,298). When `origin` changes, the client pans to compensate (DiagramView.tsx:155-160).
- `MapElement` = `{uid, name, targetId, semanticId, type, icon, depth, parent, kind: node|port|edge|note, text?,
  pinned?, source?, target?, box?:[x,y,w,h] | points?:[[x,y]…]}` (api.ts:63-82). The client uses it like this:
  - Hit-test order: ports, then edges (by polyline distance), then nodes and notes, innermost first (by `depth`
    descending, then smallest area) (DiagramView.tsx:252-280).
  - Selection sync: a view matches when `semanticId` or `targetId` equals the selected id (DiagramView.tsx:313,602).
  - `onLoaded` collects these ids to decide which feed entries re-render the diagram (App.tsx:219-223).
  - Every diagram operation addresses views by `uid`.
- The ToolResult `added[].kind` is the Sirius EClass name. The frontend skips `"DEdge"` when it picks what to
  select (DiagramEditor.tsx:130). The agent does the same (agent.py:204).

## 3. Capella hard-coding outside the puppet

| Where | What |
|---|---|
| main.py:38-44 | `PUPPET_AIRD` default IFE `.aird`, `PUPPET_PROJECT`, `BENCHWRAP_TOOL="Capella"` |
| main.py:56,66-75,85 | `aird` injected into every call; startup `import`/`open` by `.aird`; `/api/status` returns `aird` (shown in the UI, App.tsx:473,705) |
| ~~main.py:31-32; core/scripts/elk_layout.py:20-21~~ | done: ELK runs on plain elkjs (`core/app/router/elk.mjs`); text extents via Pillow; no capellambse dependency in core |
| core/scripts/elk_layout.py:79-82 | port offset rule for Sirius border nodes ("10px port 2px outside") |
| core/scripts/elk_layout.py:104 | edge name label picked by GMF visual ID suffix `":6001"` (Sirius `DEdgeNameEditPart`) |
| main.py:179-263, router.py:284-316 | keep_pinned/routing need notation fields `border`, `parent`, `pinned`, `abs`, `visible`, `source`, `target` (generic, but they must exist) |
| main.py:297-310 | `show`/`hide` = answers to Capella's transfer dialog |
| main.py:552-563 | `/api/home`, `activity` creation (Capella Activity Explorer) |
| main.py:773-815 | `CAPELLA_FILE = <stem>.capella`; import writes `incoming.capella`/`ancestor.capella` |
| agent.py:50-70 | system prompt: "Capella model (Arcadia method)", layer names OA/SA/LA/PA |
| agent.py:78-79 | `type` hint examples `SystemFunction, LogicalComponent, AbstractFunction, Component` |
| agent.py:91,189-194,400-403 | "what can I create" = children of context-menu item **"Add Capella Element"**; create = `menuRun ["Add Capella Element", type]` |
| agent.py:172 | expects `layer` in search results |
| agent.py:200-207 | `current_diagram` via `/elements` (`targetId`, `targetType`, `kind=="DEdge"`) |
| historian.py:160-177 | commit messages branch on puppet route names |
| App.tsx:217 | reloads the diagram list on `route` `/createDiagram` or `/delete` |
| App.tsx:390,568 | sequence detection `/scenario\|sequence/i` on `kind` (disables ELK, shows ScenarioOutline) |
| App.tsx:550 | `diagram === false` → TableView (Sirius table) |
| App.tsx:121,443; Home.tsx:47,82 | start page = Capella home; default layer `'SystemAnalysis'` |
| App.tsx:157 | `/browse` (Capella Semantic Browser) on every selection |
| App.tsx:366; DiagramEditor.tsx:228,233 | menu labels `'Capella Select'`, `'Show Related…'` drive behaviour |
| DiagramEditor.tsx:130; agent.py:204 | `'DEdge'` |
| DiagramEditor.tsx:43-44,239 | Note tool injected client-side ("not a Sirius tool") |
| ContextMenu.tsx:16; api.ts:225-239 | `CapellaMenuItem` modes (`desktop` = "needs desktop Capella") |
| api.ts:100 | interaction type `'capella-confirm'` |
| api.ts:195-222; ScenarioOutline.tsx; Home.tsx; TableView.tsx | Home, Scenario and Table types (Capella or Sirius only) |
| Properties.tsx:107-108 | attributes `description` (rich text) and `summary` get special rendering |
| RichText.tsx:16-21,50; RichEditor.tsx:9-40 | `hlink://` links (Capella rich-text convention) |
| FilterMenu.tsx:15,50,55 | "Capella Project Explorer filters", "Capella defaults" |
| DiagramFilters.tsx:18,83 | Sirius filters / optional layers |
| dnd.ts:13 | MIME `application/x-capella-element` (internal only) |
| ModelTree.tsx:205 | badge assumes CamelCase metaclass names (works for UML/SysML too) |
| many `*.tsx` strings | "Capella did not …", "asking Capella…": cosmetic, replace with `status.tool` |

Inside the puppet, these Capella bindings carry over into anything copied as a template:
- `CapellaNavigator*Provider` in Explorer.java and Icons.java
- `capella.project.explorer` in TreeFilters.java:29 and MenuOps.java:65
- `CapellaDeleteCommand` (MenuOps.java:262, DiagramOps.java:330)
- `HomeOps.layerOf` in SearchOps.java:63
- the Part → type rule (LayoutOps.java:291, DropOps.java:182)
- the semantic file extensions (ChangeFeed.java:413)

## 4. Proposal: core set and tool selection

**Core routes a Papyrus puppet must implement (22, of which 2 are new):**

| Purpose | Routes |
|---|---|
| lifecycle | `/health`, **`/capabilities`** (new), `/models`, `/open`, `/save` |
| browse | `/tree`, `/object`, `/search`, `/diagrams`, `/icon` |
| view | `/svg`, `/svgmap`, `/changes` |
| edit | `/set`, `/undoMine`, `/undo`, `/deleteElement`, `/move`, `/delete` (view, `fromModel`) |
| assistant | **`/creatable?id`** → `{types:[…]}` and **`/create?parent&type`** → `{created:[id]}` (new). These replace the "Add Capella Element" menu path. `current_diagram` should use `/svgmap` instead of `/elements` |

**Next tier**:
- palette editing: `/palette`, `/toolTargets`, `/tool`, `/directEdit`
- layout: `/notation`, `/layout`, `/route`, `/autoRoute` (Papyrus: implemented, tools/papyrus/puppet/README.md "Layout")
- the remaining items:
  - `/pin`
  - `/drop*` and `/reconnect*`
  - notes (pure GMF, so they port almost as they are)
  - `/diagramKinds` and `/createDiagram` (kind form)
  - `/treeFilters`
  - `/file`

**Capella-only, not expected from Papyrus:** `/home`, `/scenario`, `/table*`, `/browse`, `/import*`. (`/menu` and
`/menuRun` exist in the Papyrus puppet too, feature `menus`: the model explorer's menu rebuilt from Papyrus' services,
see tools/papyrus/puppet/README.md. `/stmTexts`, feature `stmTexts`, is Papyrus-only: the texts of a state machine Transition or State with their references, for the properties' expression editor.)
`/filters` and `/filter` stay optional. The concept maps loosely to Papyrus filters/layers.

**Selecting tool-specific behaviour:**
1. Add `GET /capabilities` on the puppet:
   `{tool:"capella"|"papyrus", toolVersion, modelHandle:"aird"|"di", features:["palette","layout","notes","home","scenario","tables","browse","menus","import","treeFilters",…], diagramKinds:{sequence:[kind…]}, labelTypes:{edgeName:"6001"|…}}`.
   The backend relays it in `/api/status`, and the frontend gates its panels on `features`. This replaces:
   - the `kind` regex at App.tsx:390,568
   - the unconditional `/browse` at App.tsx:157
   - the Home start page
2. The backend gets one adapter module per tool (`adapters/capella.py`, `adapters/papyrus.py`), chosen from
   `capabilities.tool`. Each adapter provides:
   - the model-handle default and the startup open/import
   - the agent system prompt, type hints, and `creatable`/`create` (a menu path for Capella, routes for Papyrus)
   - ELK builder options (port offsets, label visual IDs)
   - the import file names (`.capella` vs `.uml`)
   - the route → history-message map

   `main.py`, `historian.py` and `router.py` stay tool-neutral.
3. Freeze the generic parts of §2 as the contract:
   - ids are opaque strings resolvable by `/object`
   - diagram `uid` ≠ view `uid`
   - the svgmap pixel space plus `origin`
   - the feed entry schema, with route names normalised to a stable `op` field (so consumers stop branching on
     paths)
   - the 400/409/504 semantics
   - opaque attribution headers
