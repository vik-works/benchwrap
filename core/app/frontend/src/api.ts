// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

export type TreeItem = {
  kind: 'object' | 'representation' | 'group'
  id: string
  name: string | null
  type: string | null
  childCount?: number
  /** false: childCount only says whether there are children (1), not how many */
  countKnown?: boolean
  icon?: string | null
  /** applied stereotypes (UML profiles), qualified: "SysML::Blocks::Block" */
  stereotypes?: string[]
  /** URI of the file it lives in (feature "resources": fragments, imported models, profiles, libraries) */
  resource?: string | null
}

export type TreePage = { parent: string | null; offset: number; total: number; hidden?: number; items: TreeItem[] }

export type TreeFilter = { id: string; name: string; description: string | null; activeByDefault: boolean }

export type TreeStep = Ref & { hiddenBy?: string[] }

export type Ref = { id: string; name: string | null; type: string; icon?: string | null }

export type Link = { kind: 'object' | 'representation' | 'missing'; id: string; name?: string | null; type?: string | null; icon?: string | null }

export type ObjectProps = {
  id: string
  name: string | null
  type: string
  icon?: string | null
  package: string
  containingFeature: string | null
  path: Ref[]
  version: number
  attributes: {
    name: string
    value: string | null
    type: string
    kind: 'string' | 'boolean' | 'integer' | 'number' | 'enum' | 'reference' | 'other'
    editable: boolean
    literals?: string[]
  }[]
  references: { name: string; derived: boolean; many: boolean; count: number; targets: Ref[] }[]
  representations: { id: string; name: string; type: string | null; icon?: string | null }[]
  links: Record<string, Link>
  treePath: { steps: TreeStep[]; complete: boolean }
  childCount: number
  stereotypes?: string[]
  /** the puppet has no /object yet: only what its tree tells (name, type, stereotypes) */
  partial?: boolean
  /** URI of the file it lives in, and whether that file is read-only in this model (feature "resources") */
  resource?: string | null
  readOnly?: boolean
  /** the element's metaclass (Papyrus: "Transition", "State"; type may be a stereotype) */
  metaclass?: string
}

/** A reference inside a state machine text: length characters from start are the name of element id. */
export type StmRef = { start: number; length: number; id: string | null; name?: string | null; type?: string | null }
/** One text of a transition or state (feature "stmTexts"); host = the element holding it (none: no such part yet). */
export type StmText = { text: string; refs: StmRef[]; host?: string | null }
export type StmTrigger = StmText & { kind: 'change' | 'signal' | 'time' | 'call' | 'other' | 'none'; event?: string; more?: number }
export type StmTransition = { id: string; source: Ref | null; target: Ref | null; internal: boolean; trigger: StmTrigger; guard: StmText; effect: StmText }
/** A name usable in the texts: the owning block's ports, properties, operations, the model's signals, "External" elements. */
export type StmCandidate = { id: string; name: string; metaclass: string; type: string | null; scope: 'block' | 'signal' | 'external' }
export type StmTexts = (
  | ({ kind: 'transition'; readOnly: boolean } & StmTransition)
  | { kind: 'state'; id: string; name: string | null; readOnly: boolean; entry: StmText; do: StmText; exit: StmText; internal: StmTransition[] }
) & { candidates?: StmCandidate[]; changed?: string[]; noop?: boolean }
export type StmPart = 'trigger' | 'guard' | 'effect' | 'entry' | 'do' | 'exit'
export type StmEdit = { text: string; refs: { start: number; length: number; id: string }[]; kind?: 'change' | 'signal' | 'none' }

/** One file of the model federation (/api/resources). */
export type ResourceKind = 'model' | 'fragment' | 'import' | 'profile' | 'library' | 'diagrams'
export type ModelResource = {
  uri: string
  /** workspace path; null for pathmap:// and plugin resources */
  path: string | null
  name?: string
  kind: ResourceKind
  readOnly: boolean
  dirty: boolean
  roots: Ref[]
  rootCount?: number
  /** the resource it was controlled from (fragment) or belongs to (diagrams, a fragment of an import) */
  parent?: string | null
}
export type Resources = { model: string; resources: ModelResource[] }
export type RootModel = { model: string; name: string; project: string; open: boolean; current: boolean }

export type BrowseItem =
  | { category: string; items: BrowseItem[]; total: number }
  | { kind: 'object' | 'representation' | 'value'; id?: string; name: string | null; type?: string | null; icon?: string | null }

export type BrowseResult = {
  id: string
  element: Ref
  referencing: BrowseItem[]
  current: BrowseItem[]
  referenced: BrowseItem[]
  ms: number
}

export type DiagramInfo = { uid: string; name: string; kind: string | null; targetId: string | null; icon?: string | null; diagram?: boolean }

export type MapElement = {
  uid: string
  name: string
  targetId: string | null
  semanticId: string | null
  type: string | null
  icon?: string | null
  depth: number
  parent?: string | null
  kind: 'node' | 'port' | 'edge' | 'note'
  /** notes / texts: their full text */
  text?: string | null
  /** Sirius pin (KEEP_LOCATION + KEEP_SIZE + KEEP_RATIO): automatic layouts leave it where it is */
  pinned?: boolean
  stereotypes?: string[]
  /** edges: their end views */
  source?: string | null
  target?: string | null
  box?: [number, number, number, number]
  points?: [number, number][]
}

export type PaletteTool = {
  name: string
  label: string
  kind: 'node' | 'container' | 'edge' | 'tool' | 'note'
  group: string | null
  enabled: boolean
  icon?: string | null
  doc?: string | null
}
export type PaletteSection = { id: string; label: string; icon?: string | null; tools: PaletteTool[] }
export type Palette = { diagram: string; sections: PaletteSection[] }
export type ToolTargets = { tool: string; kind: string; source: string | null; targets: string[]; ms: number }

export type DialogItem = { id: string; name: string | null; type: string; icon?: string | null }
export type Interaction =
  | { type: 'dialog'; dialog: string; title: string; available: DialogItem[]; shown?: DialogItem[]; action: string; moved?: string[]; picked?: string[] }
  | { type: 'callback' | 'capella-confirm'; question: string; detail: string | null; answer: unknown }

export type ToolResult = {
  op: string
  executed: boolean
  noop?: boolean
  ms: number
  added: { uid: string; kind: string; name: string | null; targetId: string | null; parent: string | null }[]
  removed: string[]
  semanticDelta: number
  placed?: string
  interactions: Interaction[]
}

export type RouteInfo = { edges: number; routerMs?: number; ms?: number; error?: string } | null

export type DiagramKind = { name: string; label: string; diagram: boolean }

/** The puppet's /capabilities (core/docs/puppet-api.md §4), completed by the backend's adapter. */
export type Capabilities = {
  tool: string
  toolName: string
  toolVersion?: string | null
  modelHandle: string
  modelFiles: string[]
  features: string[]
  diagramKinds?: { sequence?: string[] }
  diagramListRoutes?: string[]
}

export type Status = {
  /** model: null while a session started empty (BENCHWRAP_EMPTY) has no model yet */
  ok: boolean; puppet: string; tool?: string; model?: string | null; error?: string; capabilities?: Capabilities; feed?: 'ok' | 'down' | 'missing'
  /** importers are offered (BENCHWRAP_IMPORTERS and an installed plugin for this tool): "New model from…" */
  importers?: boolean
  /** "Download model" (BENCHWRAP_DOWNLOAD), and a model is open */
  download?: boolean
  /** "Share in the lobby" is offered (BENCHWRAP_LOBBY_SHARE, set by the lobby), and a model is open */
  share?: boolean
  /** BENCHWRAP_PUBLIC: a public sandbox, some routes are refused (403) */
  public?: boolean
  /** the modelling assistant: offered by this deployment, and its language model answering right now */
  assistant?: { enabled: boolean; available: boolean }
}

export type SvgMap = { width: number; height: number; origin: [number, number]; elements: MapElement[] }

/** Identifies this browser tab in the change feed (so a tab can tell its own changes from others'). */
export const clientId: string = (() => {
  try {
    let id = sessionStorage.getItem('puppet.clientId')
    if (!id) {
      id = Math.random().toString(36).slice(2, 8)
      sessionStorage.setItem('puppet.clientId', id)
    }
    return id
  } catch {
    return Math.random().toString(36).slice(2, 8)
  }
})()
import { getUser } from './identity'
import { apiFetch } from './base'

/** Who is acting: tab id + display name (percent-encoded: HTTP headers are latin-1). */
function who(): Record<string, string> {
  const u = getUser()
  return { 'X-Client-Id': clientId, ...(u ? { 'X-User': encodeURIComponent(u) } : {}) }
}
const mutating = () => ({ method: 'POST', headers: who() })

export type RemoteStatus = { remote: string | null; branch: string; ahead?: number | null; behind?: number | null }
export type HistoryInfo = {
  enabled: boolean; dir: string; commits: Commit[]; remote: RemoteStatus | null; push: { ok?: boolean; error?: string | null }
  /** the named versions on this line of history, newest first (also those older than the commits listed) */
  versions?: NamedVersion[]
}
/** current: the model's files are this version's */
export type NamedVersion = { name: string; hash: string; subject: string; time: number; by: string | null; current?: boolean }

export type Branch = { branch: string; commits: number; author: string; subject: string; time: number }
export type ImportDiff = { index: number; op: string; id: string; name: string | null; type: string; feature?: string; value?: string | null; parent?: string | null; conflict: boolean }
export type ImportPreview = { token: string; branch: string; differences: ImportDiff[]; incoming: number; liveOnly: number; ms: number; base: string; commits: string[] }

/** a named version (a git tag): who named it (the tagger) and when */
export type VersionName = { name: string; by: string | null; time: number }
export type Commit = { hash: string; author: string; time: number; subject: string; body: string; stat?: string; tags?: VersionName[] }
/** POST /api/restore: the new commit that brought the model back to `version` (by name if it has one: label) */
export type Restored = { restored: boolean; why?: string; hash?: string; version?: string; label?: string; subject?: string; by?: string; ms?: number }

export type Lock = { id: string; client: string; user: string; feature: string | null; since: number }

export type Conflict = { id: string; feature: string; baseVersion: number; version: number; value: string | null; by: string | null }

export type SetResult =
  | { ok: true; value: string | null; version: number }
  | { ok: false; conflict?: Conflict; holder?: Lock; error?: string }

export type Peer = { client: string; user: string; diagram: string | null; selection: string | null; selectionName: string | null; since: number }

/** An importer's parameter (core/docs/importers.md) */
export type ImporterParam = {
  id: string
  label: string
  type: 'choice' | 'file' | 'text'
  required: boolean
  help?: string
  default?: string
  accept?: string
  placeholder?: string
  choices?: { value: string; label: string; description?: string }[]
}
export type ImporterInfo = { id: string; label: string; tool: string; description: string; params: ImporterParam[]; postOpen: boolean }
/** One stage of an import job: phase run (the importer), open (the core: import, open, switch), post (after opening) */
export type ImportEvent = {
  stage: string
  status: 'running' | 'done' | 'failed' | 'warning'
  phase: 'run' | 'open' | 'post'
  message?: string
  counts?: Record<string, number | string>
  time: number
}
export type ImportJob = {
  id: string
  importer: string
  label: string
  user: string | null
  state: 'running' | 'opening' | 'post' | 'done' | 'failed' | 'cancelled'
  events: ImportEvent[]
  error: string | null
  model: string | null
  project: string | null
  /** what the importer says about the model (ctx.meta): its title and source document */
  meta?: { title?: string; source?: string }
  started: number
  finished: number | null
}
/** an import job that has not finished yet */
export const jobRunning = (j: ImportJob | null | undefined) => !!j && j.finished == null
/** "Share in the lobby": whether the session's lobby card shows the open model, and what it would show */
export type ShareState = {
  available: boolean
  shared: boolean
  title?: string
  source?: string
  importer?: string
  at?: string
  suggested: { model: string | null; title: string; source: string; importer: string }
}
export type Importers = { importers: ImporterInfo[]; uploads: boolean; maxUpload: number; job: ImportJob | null }

export type ChangeEvent =
  | { type: 'reset' }
  | { type: 'import'; job: ImportJob }
  | { type: 'share'; share: ShareState; by: string | null }
  | { type: 'model'; model: string; previous: string | null }
  | { type: 'presence'; peers: Peer[] }
  | { type: 'locks'; locks: Lock[] }
  | { type: 'commit'; hash: string; author: string; subject: string; seqs: number[]; ms: number; stat: string }
  | { type: 'commit-error'; error: string }
  | ({ type: 'restored' } & Restored)
  | { type: 'tag'; name: string; hash: string; by: string }
  | { type: 'push'; ok: boolean; remote: string | null; branch: string; ahead: number | null; behind: number | null; error: string | null; ms: number }
  | { type: 'cursor'; client: string; diagram: string | null; x: number | null; y: number | null }
  | {
      type: 'change'
      seq: number
      time: number
      route: string | null
      user: string | null
      client: string | null
      objects: Record<string, string[]>
      treeParents: string[]
      diagrams: string[]
    }

export type TableCell = { label: string | null; uid: string | null; targetId: string | null; bg: string | null; fg: string | null; edit?: boolean | null } | null
export type TableData = {
  uid: string; name: string; kind: 'cross' | 'edition'; description: string; headerWidth: number; editableCells: number
  /** what lines, columns and marks are, from the table's description ("Lines - Columns" title, mapping domain classes) */
  hint?: TableHint
  columns: { uid: string; label: string; width: number; type?: string | null; targetId: string | null; feature: string | null; bg: string | null }[]
  lines: { uid: string; label: string; parent: string | null; depth: number; children: boolean; type?: string | null; targetId: string | null; bg: string | null; cells: TableCell[] }[]
}
export type TableHint = {
  title: string; lines: string | null; columns: string | null; lineTypes: string[]; columnTypes: string[]
  marks: { what: string; direction: string | null }[]; doc: string | null
}
export type DiagramFilterState = { filters: { name: string; label: string; active: boolean }[]; layers: { name: string; label: string; active: boolean }[] }

/** Capella's home screen (Activity Explorer): layers, method steps, activities, existing representations. */
export type HomeRep = { uid: string; name: string; kind: string | null; diagram: boolean; targetId: string | null; target: string | null }
export type HomeActivity = { id: string; label: string; doc: string | null; kind: 'new' | 'action'; representations?: string[]; existing?: HomeRep[] }
export type HomeData = {
  pages: { id: string; label: string; title: string; layer: string; short: string; doc: string | null; sections: { id: string; label: string; doc: string | null; activities: HomeActivity[] }[] }[]
  other: Record<string, HomeRep[]>
}

/** A scenario as Capella orders it: lifelines (instance roles, left to right) and rows (interaction fragments, in time). */
type SRef = { id: string; name: string | null; type: string } | null
export type ScenarioLifeline = { index: number; id: string; name: string | null; instance: SRef; type: SRef; views: string[] | null }
export type ScenarioRow =
  | {
      k: 'message'; id: string; name: string | null; kind: 'call' | 'async' | 'reply' | 'create' | 'delete' | 'timer' | 'unset'
      from: number | null; to: number | null; exchange: SRef; items: SRef[]; depth: number; views: string[] | null
      opens?: { execution: string; lifeline: number | null }[]; closes?: { execution: string; lifeline: number | null }[]
      returnsTo?: string; arrivesAfter?: number
    }
  | { k: 'state'; id: string; kind: string | null; what: SRef; lifeline: number | null; depth: number; views: string[] | null }
  | { k: 'start' | 'end'; id: string; lifeline: number | null; depth: number }
  | { k: 'open'; id: string; op: string; name: string | null; covers: number[]; depth: number; views: string[] | null }
  | { k: 'operand'; id: string; of: string | null; guard: string | null; depth: number }
  | { k: 'close'; id: string; depth: number }
  | { k: 'ref'; id: string; name: string | null; scenario: SRef; covers: number[]; depth: number }
export type ScenarioOutline = {
  id: string; name: string; kind: string; diagram: string | null; precondition: string | null; postcondition: string | null
  lifelines: ScenarioLifeline[]; rows: ScenarioRow[]; messages: number; unmapped: { id: string; what: string; name: string | null }[]
}

/**
 * One item of the tool's own context menu (Capella: read from the real widgets; Papyrus: the model explorer's menu,
 * built from the same services). mode: what the browser does with it: run / copy: fired in the tool as is;
 * delete / deleteFromDiagram / select / newDiagram: the browser's own flow; rename: the browser asks for the name and
 * runs the item with it; sub: a submenu; desktop: opens a dialog or view of the tool, needs a desktop session.
 */
export type ToolMenuItem = {
  sep?: true
  label: string
  enabled: boolean
  mode: 'run' | 'copy' | 'delete' | 'deleteFromDiagram' | 'select' | 'newDiagram' | 'rename' | 'sub' | 'desktop'
  checked?: boolean
  /** Capella's image for the item, served at /api/icon/<key> */
  icon?: string | null
  id?: string | null
  children?: ToolMenuItem[]
}
export type MenuTarget = { where: 'tree'; target: string } | { where: 'diagram'; diagram: string; target: string | null; targetId?: string | null }
export type MenuRunResult = { changed: boolean; created?: string[]; selection: string[]; text: string | null; interactions: Interaction[] }

/** The modelling assistant (backend agent.py): plan -> approve -> apply -> verify. */
export type AgentStep = {
  op: 'create' | 'rename' | 'set' | 'delete' | 'link' | 'unlink' | 'connect' | 'diagram' | 'scenario'
  ref?: string; parent?: string; type?: string; name?: string; id?: string; feature?: string; value?: string; why?: string; label?: string
  /** link/unlink: involves | allocates | available_in; connect: kind = functional_exchange | component_exchange | transition; diagram: kind = the diagram kind */
  relation?: string; kind?: string; source?: string; target?: string; trigger?: string; elements?: string[]
  /** scenario: the scenario text the step builds */
  dsl?: string
}
/** A row of a scenario text's resolution table: what a name in the text is in the model, or what will be created */
export type ScenarioItem = { line: number; what: string; text: string; status: 'resolved' | 'create' | 'error' | 'warning'; id?: string; type?: string; detail?: string }
export type AgentTraceTurn = { turn: number; llm_s: number; out?: number; text: string | null; calls: { name: string; args: string }[]; plan_ok?: boolean; plan_problems?: string[] }
export type AgentNeeds = { understanding: string; assumptions: string[]; questions: string[]; elements?: { id: string; name?: string; type?: string; layer?: string }[] }
/** What the assistant's chain check (chain_to_scenario) found in a functional chain: shown with its reply as is */
export type ChainCheck = {
  chain: string | null
  layer: string | null
  findings: { check: string; severity: 'error' | 'warning' | 'info'; elements: string[]; suggestion?: string }[]
  /** element names -> ids (links) */
  ids?: Record<string, string>
}
export type AgentPlanResult =
  | { kind: 'confirm'; needs: AgentNeeds; chain_check?: ChainCheck; trace: AgentTraceTurn[]; usage: Record<string, number>; seconds: number; model: string }
  | {
      kind: 'plan'
      /** kind 'scenario': one step that builds scenario text (dsl), with its resolution table (items) */
      plan: { summary: string; steps: AgentStep[]; assumptions?: string[]; kind?: 'scenario'; dsl?: string; items?: ScenarioItem[]; table?: string }
      chain_check?: ChainCheck
      trace: AgentTraceTurn[]
      usage: Record<string, number>
      seconds: number
      model: string
    }
  /** elements: names of elements the answer mentions (from what the assistant looked up) -> their ids */
  | { kind: 'answer'; text: string; elements?: Record<string, string>; chain_check?: ChainCheck; trace: AgentTraceTurn[]; usage: Record<string, number>; seconds: number; model: string }
  | { kind: 'error'; error: string; trace: AgentTraceTurn[]; usage?: Record<string, number>; model?: string }
  /** the request was stopped (the client went away): nothing proposed */
  | { kind: 'cancelled'; trace: AgentTraceTurn[]; usage?: Record<string, number>; model?: string }
  /** several modelling steps: the assistant offers the guided workflow instead of one plan (nothing starts by itself) */
  | { kind: 'offer'; offer: WorkflowOffer; trace: AgentTraceTurn[]; usage?: Record<string, number>; seconds?: number; model?: string }
/** The guided workflow the assistant offers for a chat request (backend workflow.offer): the human decides. A plan or
 * a confirmation carries one too when the request reads like several steps but the model planned it in one go. */
export type WorkflowOffer = {
  goal: string
  capability_name: string | null
  /** stage ids proposed to leave out (never the capability) */
  skip: string[]
  stages: { id: string; title: string; skip?: boolean }[]
  /** the named capability is in the model already: the workflow takes it as it is */
  exists?: boolean
}
export type AgentApplied = {
  results: { step: number; ok: boolean; id?: string; error?: string; diagram?: string; notShown?: { id: string; name?: string; reason?: string }[]; changes?: number; verified?: boolean }[]
  refs: Record<string, string>
  done: boolean
  /** a workflow stage's plan that failed half-way: what it did was undone again */
  rolledBack?: { from: number; to: number; complete: boolean }
}
/** The staged assistant workflow (backend workflow.py): stages with their state, the dossier of what was decided. */
export type WorkflowEntity = { id: string; name: string; type?: string; allocated_to?: string; involved?: boolean; available?: boolean; source?: string; target?: string; diagram?: string; uid?: string }
export type WorkflowView = {
  id: string
  title: string
  goal: string
  status: 'open' | 'applied' | 'stopped' | 'done'
  stage: number
  current: string | null
  brief: string | null
  /** omit: left out when the workflow was started (skip) */
  stages: { id: string; title: string; state: 'done' | 'current' | 'next' | 'skipped' | 'stopped'; adopted?: boolean; omit?: boolean }[]
  capability_name?: string | null
  skip?: string[]
  dossier: {
    capability: WorkflowEntity | null
    system: WorkflowEntity | null
    actors: WorkflowEntity[]
    functions: WorkflowEntity[]
    exchanges: WorkflowEntity[]
    state_machine: WorkflowEntity | null
    modes: WorkflowEntity[]
    transitions: WorkflowEntity[]
    scenarios: WorkflowEntity[]
    diagrams: WorkflowEntity[]
    decisions: { stage: string; questions: string[]; answer: string }[]
  }
}
export type AgentVerified = { checks: { step: number; ok: boolean; detail: string }[]; ok: boolean; verdict: string | null }

async function json<T>(r: Response): Promise<T> {
  if (!r.ok) {
    let detail = r.statusText
    try {
      detail = (await r.json()).detail ?? detail
    } catch {
      /* not json */
    }
    throw new Error(`${r.status}: ${detail}`)
  }
  return r.json() as Promise<T>
}

async function post<T>(url: string, body: unknown, signal?: AbortSignal): Promise<T> {
  const r = await apiFetch(url, { method: 'POST', headers: { ...who(), 'Content-Type': 'application/json' }, body: JSON.stringify(body), signal })
  if (r.status === 423) {
    const d = await r.json()
    throw new Error(`${d.holder?.user ?? 'someone'} is editing this element right now`)
  }
  return json<T>(r)
}

export const api = {
  status: () => apiFetch('/api/status').then(json<Status>),
  tree: (id: string | null, offset = 0, limit = 200, filters?: string, external?: string[]) =>
    apiFetch(
      `/api/tree?${new URLSearchParams({ ...(id ? { id } : {}), offset: String(offset), limit: String(limit), ...(filters !== undefined ? { filters } : {}), ...(!id && external?.length ? { external: external.join(',') } : {}) })}`,
    ).then(json<TreePage>),
  resources: () => apiFetch('/api/resources').then(json<Resources>),
  models: () => apiFetch('/api/models').then(json<{ model: string; models: RootModel[] }>),
  openModel: (model: string) => post<{ model: string; previous: string; switched: boolean }>('/api/model/open', { model }),
  importers: () => apiFetch('/api/importers').then(json<Importers>),
  /** start an import: the file (if any) is the request body, the other parameters go in the query */
  startImport: async (id: string, params: Record<string, string>, file?: { param: string; file: File }) => {
    const url = `/api/importers/${encodeURIComponent(id)}/jobs`
    if (!file) return post<{ job: ImportJob }>(url, { params })
    const q = new URLSearchParams({ params: JSON.stringify(params), file: file.param })
    const r = await apiFetch(`${url}?${q}`, {
      method: 'POST',
      headers: { ...who(), 'Content-Type': file.file.type && file.file.type !== 'application/json' ? file.file.type : 'application/octet-stream', 'X-Upload-Name': encodeURIComponent(file.file.name) },
      body: file.file,
    })
    return json<{ job: ImportJob }>(r)
  },
  cancelImport: () => post<{ cancelling: string }>('/api/importers/job/cancel', {}),
  share: () => apiFetch('/api/share').then(json<ShareState>),
  setShare: (shared: boolean, title?: string) => post<ShareState>('/api/share', { shared, ...(title ? { title } : {}) }),
  treeFilters: () => apiFetch('/api/treeFilters').then(json<TreeFilter[]>),
  object: (id: string, filters?: string) =>
    apiFetch(`/api/object/${encodeURIComponent(id)}${filters !== undefined ? `?${new URLSearchParams({ filters })}` : ''}`).then(
      json<ObjectProps>,
    ),
  browse: (id: string) => apiFetch(`/api/browse/${encodeURIComponent(id)}`).then(json<BrowseResult>),
  diagrams: () => apiFetch('/api/diagrams').then(json<DiagramInfo[]>),
  svg: async (uid: string) => {
    const r = await apiFetch(`/api/diagram/${encodeURIComponent(uid)}/svg`)
    if (!r.ok) throw new Error(`${r.status}: ${(await r.text()).slice(0, 300)}`)
    return { blob: await r.blob(), ms: r.headers.get('X-Puppet-Ms') }
  },
  map: (uid: string) => apiFetch(`/api/diagram/${encodeURIComponent(uid)}/map`).then(json<SvgMap>),
  /** where each edge's labels are drawn (absolute diagram coordinates); [] without the tool's /notation */
  edgeLabels: (uid: string) =>
    apiFetch(`/api/diagram/${encodeURIComponent(uid)}/edgeLabels`).then(json<{ owner: string; abs: [number, number, number, number] }[]>),
  scenario: (uid: string) => apiFetch(`/api/diagram/${encodeURIComponent(uid)}/scenario`).then(json<ScenarioOutline>),
  elk: (uid: string) =>
    apiFetch(`/api/diagram/${encodeURIComponent(uid)}/elk`, mutating()).then(
      json<{ nodes: number; edges: number; labelsMoved: number; pinnedKept?: { pinned: number; kept: number; moved: number; rerouted: number } | null; timings: Record<string, number> }>,
    ),
  undo: () =>
    apiFetch('/api/undo', mutating()).then(
      json<{
        undone: boolean
        seq?: number | null
        how?: string
        reason?: string
        label?: string | null
        /** undo from the history (how: history): the commit's subject, and diagram-only commits it did not undo */
        subject?: string
        skipped?: { subject: string; reason: string }[]
      }>,
    ),
  set: async (body: { id: string; feature: string; value: unknown; baseVersion: number }): Promise<SetResult> => {
    const r = await apiFetch('/api/set', { method: 'POST', headers: { ...who(), 'Content-Type': 'application/json' }, body: JSON.stringify(body) })
    const d = await r.json()
    if (r.ok) return { ok: true, value: d.value, version: d.version }
    if (r.status === 409) return { ok: false, conflict: d.conflict }
    if (r.status === 423) return { ok: false, holder: d.holder }
    return { ok: false, error: d.detail ?? d.error ?? r.statusText }
  },
  lock: async (id: string, feature: string): Promise<{ locked: boolean; holder?: Lock }> => {
    const r = await apiFetch('/api/lock', { method: 'POST', headers: { ...who(), 'Content-Type': 'application/json' }, body: JSON.stringify({ id, feature }) })
    return r.json()
  },
  unlock: (id: string) =>
    apiFetch('/api/unlock', { method: 'POST', headers: { ...who(), 'Content-Type': 'application/json' }, body: JSON.stringify({ id }) }),
  history: () => apiFetch('/api/history').then(json<HistoryInfo>),
  /** bring the model back to a version of its history, for everyone (a new commit: nothing of the history is lost) */
  restore: (rev: string) => post<Restored>('/api/restore', { rev }),
  nameVersion: (rev: string, name: string) => post<{ name: string; hash: string; by: string }>('/api/tags', { rev, name }),
  branches: () => apiFetch('/api/branches').then(json<Branch[]>),
  importPreview: (branch: string) =>
    apiFetch('/api/import/preview', { method: 'POST', headers: { ...who(), 'Content-Type': 'application/json' }, body: JSON.stringify({ branch }) }).then(json<ImportPreview>),
  importMerge: (token: string, indices: number[]) =>
    apiFetch('/api/import/merge', { method: 'POST', headers: { ...who(), 'Content-Type': 'application/json' }, body: JSON.stringify({ token, indices }) }).then(
      json<{ merged: number; chosen: number; branch: string; ms: number }>,
    ),
  palette: (uid: string) => apiFetch(`/api/diagram/${encodeURIComponent(uid)}/palette`).then(json<Palette>),
  targets: (uid: string, tool: string, source?: string | null) =>
    apiFetch(`/api/diagram/${encodeURIComponent(uid)}/targets?${new URLSearchParams({ tool, ...(source ? { source } : {}) })}`).then(
      json<ToolTargets>,
    ),
  tool: (
    uid: string,
    body: { tool: string; container?: string; source?: string; target?: string; element?: string; x?: number; y?: number; show?: string[]; hide?: string[] },
  ) => post<ToolResult>(`/api/diagram/${encodeURIComponent(uid)}/tool`, body),
  move: (uid: string, nodes: Record<string, { x: number; y: number; w?: number; h?: number }>) =>
    post<{ nodes: number; portsSnapped: number }>(`/api/diagram/${encodeURIComponent(uid)}/move`, { nodes }),
  rename: (uid: string, element: string, targetId: string | null, text: string) =>
    post<ToolResult>(`/api/diagram/${encodeURIComponent(uid)}/rename`, { element, targetId, text }),
  remove: (uid: string, element: string, targetId: string | null, fromModel: boolean) =>
    post<ToolResult>(`/api/diagram/${encodeURIComponent(uid)}/delete`, { element, targetId, fromModel }),
  dropTargets: (uid: string, q: { element?: string; id?: string }) =>
    apiFetch(`/api/diagram/${encodeURIComponent(uid)}/dropTargets?${new URLSearchParams(q as Record<string, string>)}`)
      .then(json<{ targets: string[]; ms: number }>)
      .then((r) => r.targets),
  drop: (uid: string, body: { element?: string; id?: string; target: string; x: number; y: number }) =>
    post<ToolResult & { route?: RouteInfo }>(`/api/diagram/${encodeURIComponent(uid)}/drop`, body),
  reconnectTargets: (uid: string, edge: string, end: 'source' | 'target') =>
    apiFetch(`/api/diagram/${encodeURIComponent(uid)}/reconnectTargets?${new URLSearchParams({ edge, end })}`)
      .then(json<{ targets: string[] }>)
      .then((r) => r.targets),
  reconnect: (uid: string, edge: string, end: 'source' | 'target', to: string) =>
    post<ToolResult & { route?: RouteInfo }>(`/api/diagram/${encodeURIComponent(uid)}/reconnect`, { edge, end, to }),
  pin: (uid: string, elements: string[], pinned: boolean) =>
    post<{ changed: number; pinned: boolean }>(`/api/diagram/${encodeURIComponent(uid)}/pin`, { elements, pinned }),
  route: (uid: string) => post<{ edges: number; routerMs: number; ms: number }>(`/api/diagram/${encodeURIComponent(uid)}/route`, {}),
  noteCreate: (uid: string, x: number, y: number, text = '') =>
    post<{ uid: string }>(`/api/diagram/${encodeURIComponent(uid)}/note`, { x, y, text }),
  noteText: (uid: string, view: string, text: string) => post<{ ok: boolean }>(`/api/diagram/${encodeURIComponent(uid)}/note/text`, { view, text }),
  noteMove: (uid: string, view: string, x: number, y: number, w?: number, h?: number) =>
    post<{ ok: boolean }>(`/api/diagram/${encodeURIComponent(uid)}/note/move`, { view, x, y, w, h }),
  noteDelete: (uid: string, view: string) => post<{ ok: boolean }>(`/api/diagram/${encodeURIComponent(uid)}/note/delete`, { view }),
  kinds: (id: string) => apiFetch(`/api/kinds/${encodeURIComponent(id)}`).then(json<{ id: string; kinds: DiagramKind[] }>),
  home: () => apiFetch('/api/home').then(json<HomeData>),
  table: (uid: string) => apiFetch(`/api/table/${encodeURIComponent(uid)}`).then(json<TableData>),
  agentInfo: () => apiFetch('/api/agent').then(json<{ baseUrl?: string; model?: string; label?: string; thinking: boolean; override: boolean; models?: string[]; enabled?: boolean; available?: boolean; warm?: boolean | null }>),
  agentPlan: (body: {
    message: string
    history: { role: string; content: string }[]
    diagram: string | null
    selection: string | null
    /** what the user sees of the open diagram: elements in the window (null = all), the multi-selection */
    view?: { in_view: string[] | null; selected: string[] }
    phase: 'understand' | 'plan'
    workflow?: string
    /** "Just plan it in one go": no offer of the guided workflow for this request */
    no_workflow?: boolean
  }, signal?: AbortSignal) =>
    // signal: the assistant's Stop aborts the request; the backend sees the disconnect and stops its agent loop
    post<AgentPlanResult & { request?: string; workflow?: WorkflowView; offer?: WorkflowOffer }>('/api/agent/plan', body, signal),
  agentApply: (steps: AgentStep[], workflow?: string) => post<AgentApplied & { workflow?: WorkflowView }>('/api/agent/apply', { steps, ...(workflow ? { workflow } : {}) }),
  workflowStart: (body: { preset?: string; goal?: string; capability_name?: string | null; skip?: string[] }) => post<WorkflowView>('/api/agent/workflow', body),
  workflowAdvance: (id: string, action: 'next' | 'skip' | 'stop') => post<WorkflowView>(`/api/agent/workflow/${encodeURIComponent(id)}/advance`, { action }),
  agentVerify: (body: { request: string; steps: AgentStep[]; applied: AgentApplied }) => post<AgentVerified>('/api/agent/verify', body),
  menu: (t: MenuTarget) => {
    const q = new URLSearchParams({ where: t.where })
    if (t.target) q.set('target', t.target)
    if (t.where === 'diagram') q.set('diagram', t.diagram)
    return apiFetch(`/api/menu?${q}`, { headers: who() }).then(json<{ ms: number; items: ToolMenuItem[] }>)
  },
  /** value: what the item needs from the user (mode rename: the new name) */
  menuRun: (t: MenuTarget, path: string[], value?: string) =>
    post<MenuRunResult>('/api/menu/run', { ...t, targetId: t.where === 'tree' ? t.target : t.targetId, path, ...(value !== undefined ? { value } : {}) }),
  stmTexts: (id: string) => apiFetch(`/api/stmTexts/${encodeURIComponent(id)}`).then(json<StmTexts>),
  /** one undo step; 423 (someone else's lease) arrives as an Error */
  stmTextsSet: (id: string, edits: Partial<Record<StmPart, StmEdit>>) => post<StmTexts>(`/api/stmTexts/${encodeURIComponent(id)}`, edits),
  deleteElement: (id: string) => post<{ executed: boolean; interactions?: Interaction[] }>(`/api/element/${encodeURIComponent(id)}/delete`, {}),
  tableCell: (uid: string, body: { line: string; column: string; value: string }) => post<{ executed: boolean }>(`/api/table/${encodeURIComponent(uid)}/cell`, body),
  filters: (uid: string) => apiFetch(`/api/diagram/${encodeURIComponent(uid)}/filters`).then(json<DiagramFilterState>),
  setFilter: (uid: string, body: { kind: 'filter' | 'layer'; name: string; on: boolean }) =>
    post<{ changed: boolean }>(`/api/diagram/${encodeURIComponent(uid)}/filter`, body),
  createFromActivity: (activity: string, id?: string) =>
    post<{ uid: string; name: string; kind: string } | { needsTarget: true; kind: string; what?: string; candidates: { id: string; name: string | null; type: string; path: string }[] }>(
      '/api/diagrams',
      { activity, id },
    ),
  createDiagram: (id: string, kind: string, name?: string) =>
    post<{ uid: string; name: string; kind: string; ms: number; elements: number | null }>('/api/diagrams', { id, kind, name }),
  presence: (body: { diagram: string | null; selection: string | null; selectionName: string | null; visible?: boolean }) =>
    apiFetch('/api/presence', { method: 'POST', headers: { ...who(), 'Content-Type': 'application/json' }, body: JSON.stringify(body) }),
  cursor: (body: { diagram: string; x: number | null; y: number | null }) =>
    apiFetch('/api/cursor', { method: 'POST', headers: { ...who(), 'Content-Type': 'application/json' }, body: JSON.stringify(body) }),
}
