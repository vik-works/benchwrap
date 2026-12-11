// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

import { useCallback, useEffect, useRef, useState } from 'react'
import { Boxes, Check, CircleAlert, Copy, Download, FilePlus2, LogIn, Loader2, Users } from 'lucide-react'
import { lobbyApi, lobbyRoot } from './base'
import { formatHash } from './deeplink'
import { Avatar } from './Avatar'
import { getUser, setUser } from './identity'
import { LEGAL_HASH } from './Legal'
import { ReportIssue } from './ReportIssue'
import { keptTime, noteCopy } from './InstanceNotice'
import { MadeBody, MadeMenu, NewModelDialog, PlusCard, type Creation, type NewInfo } from './NewModelLobby'
import { lobbyHeaders } from './lobbyNew'
import { APP_VERSION } from './version'
import splash from './assets/lobby-splash.webp'

/** The lobby's API (core/lobby): the models on offer, their instances, who is in. */
export type LobbyModel = {
  id: string
  title: string
  tool: string
  toolVersion?: string
  description: string
  state: 'stopped' | 'starting' | 'running' | 'stopping' | 'error'
  users: number
  startedAt?: number | string | null
  error?: string | null
  /** a stopped instance's work that the next join resumes (until then; null: a made model's, until it is deleted) */
  kept?: { stoppedAt: string; until: string | null }
  /** the model the session made and chose to show here ("Share in the lobby"): title, importer, source document */
  shared?: { title: string; source?: string; importer?: string; at?: string }
  /** the shared model's project can be downloaded from the card (catalog download = true): GET models/<id>/download */
  download?: boolean
  /** "New model from …" on the card: the entry's importers (catalog importers; label and choice parameters as its
   *  backend reported them when it last ran) */
  importers?: LobbyImporter[]
  /** made with "New model" (not a catalog entry): its maker, when, from what, and its making's steps */
  dynamic?: boolean
  owner?: string | null
  createdAt?: string
  source?: string | null
  detected?: string | null
  /** this browser made it (its "Delete") */
  mine?: boolean
  creation?: Creation
}
export type LobbyImporter = {
  id: string
  /** the catalog's wording: "New model from <phrase>…" */
  phrase?: string
  label?: string
  params?: { id: string; label: string; required?: boolean; choices: { value: string; label: string }[] }[]
}
export type LobbyModels = { enabled: boolean; capacity: { running: number; max: number }; models: LobbyModel[]; new?: NewInfo }

const POLL_MS = 4000
const START_POLL_MS = 2000
const START_TIMEOUT_S = 240
const NAME_MAX = 60

const toolLabel = (t: string) => (/papyrus/i.test(t) ? 'Papyrus' : /capella/i.test(t) ? 'Capella' : t)

const stateLabel: Record<LobbyModel['state'], string> = {
  stopped: 'not running',
  starting: 'starting…',
  running: 'running',
  stopping: 'stopping…',
  error: 'failed',
}

/** The link that joins a model's session: what the card's "Copy link" copies. */
// an unlisted catalog entry shows on the lobby page only when the link names it: <lobby>/?show=<id>
const show = new URLSearchParams(location.search).get('show')
const modelsUrl = (api: string) => `${api}/models${show ? `?show=${encodeURIComponent(show)}` : ''}`
const joinLink = (id: string) => new URL(`${lobbyRoot}m/${encodeURIComponent(id)}/`, location.href).href

function CopyJoinLink({ id }: { id: string }) {
  const [copied, setCopied] = useState(false)
  return (
    <button
      type="button"
      title={`Copy the link to this session (${joinLink(id)}): whoever opens it joins the same model, live`}
      onClick={() =>
        void navigator.clipboard
          .writeText(joinLink(id))
          .then(() => setCopied(true))
          .catch(() => window.prompt('Copy this link', joinLink(id)))
      }
    >
      {copied ? <Check size={14} /> : <Copy size={14} />} {copied ? 'Copied' : 'Copy link'}
    </button>
  )
}

/** The card's import action: "New model from a EULYNX specification…" (the catalog's phrase), else the importer's own
 *  label, else plain "New model from…" (the dialog then lists what the session offers). */
const importText = (i: LobbyImporter) => `New model from${i.phrase ? ` ${i.phrase}` : i.label ? `: ${i.label}` : ''}…`

/** The card's choice for an importer (the first choice parameter it reported, e.g. the specification), or null. */
const cardChoice = (i: LobbyImporter) => i.params?.[0] ?? null

function CardImport({
  m,
  primary,
  disabled,
  onImport,
}: {
  m: LobbyModel
  primary: boolean
  disabled: boolean
  onImport: (hash: string) => void
}) {
  const [picked, setPicked] = useState<Record<string, string>>({})
  return (
    <div className="lobby-import">
      {(m.importers ?? []).map((i) => {
        const choice = cardChoice(i)
        const value = picked[i.id] ?? ''
        const hash = formatHash({ kind: 'import', importer: i.id, params: choice && value ? { [choice.id]: value } : {} })
        return (
          <div key={i.id} className="lobby-import-row">
            {choice && (
              <select
                aria-label={choice.label}
                title={`${choice.label}: chosen here, the import dialog opens with it (you can still change it there)`}
                value={value}
                onChange={(e) => setPicked((p) => ({ ...p, [i.id]: e.target.value }))}
              >
                <option value="">{choice.label}: choose in the dialog</option>
                {choice.choices.map((c) => (
                  <option key={c.value} value={c.value}>
                    {c.label}
                  </option>
                ))}
              </select>
            )}
            <button
              className={primary ? 'primary' : ''}
              disabled={disabled}
              title={
                m.shared
                  ? 'Open this session with the import dialog: the new model opens for everyone in the session; the shared model stays in it'
                  : 'Open this session with the import dialog: the new model opens for everyone in the session'
              }
              onClick={() => onImport(hash)}
            >
              <FilePlus2 size={14} /> {importText(i)}
            </button>
          </div>
        )
      })}
    </div>
  )
}

const who = (name: string | null): Record<string, string> => lobbyHeaders(name)

type Joining = { id: string; since: number; error?: string }
type Problem = { kind: 'disabled' | 'capacity' | 'full' | 'rate' | 'other'; text: string; id?: string }

async function readJson(r: Response): Promise<Record<string, unknown>> {
  try {
    return (await r.json()) as Record<string, unknown>
  } catch {
    return {}
  }
}

/** One model's current entry: GET models/<id>, or the list when the lobby has no per-model route. */
async function modelNow(id: string): Promise<LobbyModel | null> {
  const r = await fetch(`${lobbyApi}/models/${encodeURIComponent(id)}`, { headers: lobbyHeaders() })
  if (r.ok) {
    const d = (await r.json()) as LobbyModel | LobbyModels
    if ('models' in d) return d.models.find((m) => m.id === id) ?? null
    return d
  }
  const all = (await fetch(modelsUrl(lobbyApi), { headers: lobbyHeaders() }).then((x) => x.json())) as LobbyModels
  return all.models.find((m) => m.id === id) ?? null
}

export function Lobby() {
  const [data, setData] = useState<LobbyModels | null>(null)
  const [loadError, setLoadError] = useState<string | null>(null)
  const [me, setMe] = useState<string | null | undefined>(undefined)
  const [name, setName] = useState(getUser() ?? '')
  const [joining, setJoining] = useState<Joining | null>(null)
  const [problem, setProblem] = useState<Problem | null>(null)
  const [, tick] = useState(0)
  const nameRef = useRef<HTMLInputElement>(null)
  /** a join that waits for a name: asked in a dialog in the middle of a shaded page (the header field is easy to miss on
   *  a very wide screen) */
  const [askName, setAskName] = useState<{ m: LobbyModel; fresh: boolean; hash?: string } | null>(null)
  /** "New model": the dialog, with the file dropped on the "+" card */
  const [newOpen, setNewOpen] = useState<{ file: File | null } | null>(null)

  useEffect(() => {
    document.title = 'BenchWrap · Sandbox'
    fetch(`${lobbyApi}/me`)
      .then((r) => r.json())
      .then((d: { user: string | null }) => setMe(d.user ?? null))
      .catch(() => setMe(null))
  }, [])

  const load = useCallback(() => {
    fetch(modelsUrl(lobbyApi), { headers: lobbyHeaders() })
      .then(async (r) => {
        if (r.status === 429) throw new Error('rate limited, retrying')
        if (!r.ok) throw new Error(`${r.status} ${r.statusText}`)
        return (await r.json()) as LobbyModels
      })
      .then((d) => {
        setData(d)
        setLoadError(null)
      })
      .catch((e) => setLoadError(String(e).replace(/^Error: /, '')))
  }, [])
  useEffect(() => load(), [load])
  // while a model is being made, its card's steps update every 2 s
  const making = !!data?.models.some((m) => m.creation?.state === 'creating')
  useEffect(() => {
    const t = window.setInterval(() => !document.hidden && load(), making ? START_POLL_MS : POLL_MS)
    return () => window.clearInterval(t)
  }, [load, making])

  // the "starting…" clock
  useEffect(() => {
    if (!joining || joining.error) return
    const t = window.setInterval(() => tick((x) => x + 1), 1000)
    return () => window.clearInterval(t)
  }, [joining])

  const identity = me ?? (name.trim() || null)

  /** hash: where the workbench lands (e.g. #/import/<importer>: the import dialog open) */
  const join = async (m: LobbyModel, fresh = false, asName?: string, hash = '') => {
    if (!identity && !asName) {
      setAskName({ m, fresh, hash })
      return
    }
    const as = me ?? asName ?? name.trim()
    if (!me) setUser(as)
    setProblem(null)
    const started = Date.now()
    setJoining({ id: m.id, since: started })
    const go = (path: unknown) => {
      location.href = lobbyRoot + (typeof path === 'string' ? path : `m/${encodeURIComponent(m.id)}/`) + hash
    }
    try {
      const r = await fetch(`${lobbyApi}/models/${encodeURIComponent(m.id)}/join${fresh ? '?fresh=1' : ''}`, { method: 'POST', headers: who(as) })
      const d = await readJson(r)
      noteCopy(d.copy, m.id) // the workbench says "resumed where you left off" or "fresh copy"
      if (r.status === 429) {
        const after = Number(r.headers.get('Retry-After') ?? '') || null
        setJoining(null)
        setProblem({ kind: 'rate', id: m.id, text: `Too many requests just now${after ? `: try again in ${after} s` : ', try again in a moment'}.` })
        return
      }
      if (r.status === 503) {
        setJoining(null)
        const e = String(d.error ?? '')
        setProblem(
          e === 'disabled'
            ? { kind: 'disabled', text: 'The sandbox is paused right now. Please come back later.' }
            : e === 'capacity'
              ? { kind: 'capacity', id: m.id, text: `All ${data?.capacity.max ?? ''} instances are in use. Join a model that is already running, or try again in a few minutes.` }
              : e === 'full'
                ? { kind: 'full', id: m.id, text: `“${m.title}” has as many visitors as it can take right now. Try another model, or again later.` }
                : { kind: 'other', id: m.id, text: `The lobby could not start “${m.title}” (${e || r.statusText}).` },
        )
        load()
        return
      }
      if (!r.ok) throw new Error(String(d.error ?? d.detail ?? `${r.status} ${r.statusText}`))
      if (d.state === 'running') return go(d.path)
      // starting: wait for the instance (a cold start takes 30–90 s)
      for (;;) {
        await new Promise((res) => window.setTimeout(res, START_POLL_MS))
        const now = await modelNow(m.id).catch(() => null)
        if (now?.state === 'running') return go(d.path)
        if (now?.state === 'error') throw new Error(now.error || 'the instance failed to start')
        if (now?.state === 'stopped' || now?.state === 'stopping') throw new Error('the instance stopped while starting')
        if ((Date.now() - started) / 1000 > START_TIMEOUT_S) throw new Error('it is taking far longer than usual')
      }
    } catch (e) {
      setJoining({ id: m.id, since: started, error: String(e).replace(/^Error: /, '') })
      load()
    }
  }

  const enabled = data?.enabled !== false
  const atCapacity = !!data && data.capacity.running >= data.capacity.max

  return (
    <div className="lobby">
      <header className="lobby-head">
        <div className="brand">
          BenchWrap<span className="dim"> · Sandbox</span>
        </div>
        <span style={{ flex: 1 }} />
        <ReportIssue view="lobby" />
        <div className="lobby-me">
          {me ? (
            <>
              <Avatar name={me} />
              <span>
                signed in as <b>{me}</b>
              </span>
            </>
          ) : (
            <>
              {name.trim() && <Avatar name={name.trim()} />}
              <label htmlFor="lobby-name" className="muted">
                You appear as
              </label>
              <input
                id="lobby-name"
                ref={nameRef}
                className="lobby-name"
                placeholder="your name"
                maxLength={NAME_MAX}
                value={name}
                onChange={(e) => setName(e.target.value)}
                onBlur={() => name.trim() && setUser(name.trim())}
              />
            </>
          )}
        </div>
      </header>

      <div className="lobby-body">
        <section className="lobby-intro">
          <img className="lobby-splash" src={splash} width={329} height={237} alt="A workbench wrapped in a tortilla: BenchWrap" />
          <h1>Model in the browser, together</h1>
          <p>
            Each model below runs in a real, unmodified modelling tool (Eclipse Capella or Papyrus) on the server, driven
            headless. Open one to browse it, edit diagrams and properties, and see the others who are in the same model
            live: their cursors, selections and edits.
          </p>
          <ul className="lobby-rules">
            <li>
              <b>Public sandbox.</b> Whoever opens a model works on the same copy as everyone else in it right now.
            </li>
            <li>
              <b>Stops when idle, resumes later.</b> An instance stops when nobody has used it for a while; its work is
              kept for a few hours and the next visitor continues from there, or starts from a fresh copy of the original.
            </li>
            <li>
              <b>Nothing confidential.</b> Everything you type is visible to the other visitors. Do not enter personal or
              confidential data. What is logged, and for how long: <a href={`${LEGAL_HASH}-data`}>Legal</a>.
            </li>
          </ul>
        </section>

        {!enabled && (
          <div className="lobby-banner warn">
            <CircleAlert size={15} /> The sandbox is paused right now. Running sessions may end; please come back later.
          </div>
        )}
        {problem && (
          <div className={`lobby-banner ${problem.kind === 'other' ? 'info' : 'warn'}`}>
            <CircleAlert size={15} /> {problem.text}
          </div>
        )}
        {loadError && !data && <div className="lobby-banner warn"><CircleAlert size={15} /> The lobby does not answer ({loadError}).</div>}

        <div className="lobby-cap muted small">
          {data ? (
            <>
              <Boxes size={13} /> {data.capacity.running} of {data.capacity.max} instances running
              {atCapacity && ' · all in use: running models can still be joined'}
              {loadError && <span className="dim"> · {loadError}</span>}
            </>
          ) : (
            !loadError && 'loading…'
          )}
        </div>

        <div className="lobby-grid">
          {data?.models.map((m) => {
            const busy = joining?.id === m.id && !joining.error
            const failed = joining?.id === m.id && joining.error
            const running = m.state === 'running'
            const canStart = enabled && (running || m.state === 'starting' || !atCapacity) && m.state !== 'stopping'
            const elapsed = busy ? Math.round((Date.now() - joining.since) / 1000) : 0
            const joinBlocked = !canStart || !!(joining && !joining.error)
            // an entry with importers offers the import first; once its session shares a model, joining that comes first
            const importFirst = !!m.importers?.length && !m.shared
            if (m.dynamic) {
              const making = m.creation?.state === 'creating'
              const failedMaking = m.creation?.state === 'failed'
              const workbench = () => (location.href = `${lobbyRoot}m/${encodeURIComponent(m.id)}/`)
              return (
                <article
                  key={m.id}
                  className={`lobby-card made${making ? ' creating' : ''}${failedMaking ? ' failed' : ''}${busy ? ' busy' : ''}`}
                  onClick={making ? workbench : undefined}
                  title={making ? 'Being made: click to watch it in the workbench' : undefined}
                >
                  <div className="lobby-card-top">
                    <span className={`tool-badge ${toolLabel(m.tool).toLowerCase()}`}>
                      {toolLabel(m.tool)}
                      {m.toolVersion ? ` ${m.toolVersion}` : ''}
                    </span>
                    <span className={`lobby-state ${making ? 'starting' : failedMaking ? 'error' : m.state}`}>
                      ● {making ? 'being made…' : failedMaking ? 'failed' : (stateLabel[m.state] ?? m.state)}
                    </span>
                    <MadeMenu m={m} onDeleted={load} />
                  </div>
                  <MadeBody
                    m={m}
                    actions={
                      making || failedMaking ? null : (
                        <>
                          {m.state === 'error' && m.error && <p className="lobby-err small">{m.error}</p>}
                          <div className="lobby-shared-actions">
                            {m.download && (
                              <a
                                className="button-like"
                                href={`${lobbyApi}/models/${encodeURIComponent(m.id)}/download`}
                                download
                                title="Download this model's project (a zip) to open in your own modelling tool"
                              >
                                <Download size={14} /> Download (zip)
                              </a>
                            )}
                            <CopyJoinLink id={m.id} />
                          </div>
                          <div className="lobby-card-foot">
                            <span className="muted small" title="people in this model now">
                              <Users size={13} /> {m.users} {m.users === 1 ? 'person' : 'people'} here
                            </span>
                            <span style={{ flex: 1 }} />
                            <button className="primary" disabled={joinBlocked} onClick={() => void join(m)}>
                              {busy ? (
                                <>
                                  <Loader2 size={14} className="spin" /> {running ? 'Joining…' : 'Starting…'}
                                </>
                              ) : (
                                <>
                                  <LogIn size={14} /> {m.users > 0 ? `Join (${m.users} here)` : 'Open'}
                                </>
                              )}
                            </button>
                          </div>
                          {busy && (
                            <div className="lobby-progress">
                              <div className="bar">
                                <span style={{ width: `${Math.min(95, (elapsed / 90) * 100)}%` }} />
                              </div>
                              <div className="muted small">{running ? 'opening…' : `starting ${toolLabel(m.tool)} and opening the model · ${elapsed} s`}</div>
                            </div>
                          )}
                          {failed && <p className="lobby-err small">Could not open it: {joining.error}</p>}
                        </>
                      )
                    }
                  />
                </article>
              )
            }
            return (
              <article key={m.id} className={`lobby-card${busy ? ' busy' : ''}`}>
                <div className="lobby-card-top">
                  <span className={`tool-badge ${toolLabel(m.tool).toLowerCase()}`}>
                    {toolLabel(m.tool)}
                    {m.toolVersion ? ` ${m.toolVersion}` : ''}
                  </span>
                  <span className={`lobby-state ${m.state}`}>● {stateLabel[m.state] ?? m.state}</span>
                </div>
                {m.shared ? (
                  <>
                    <h2>{m.shared.title}</h2>
                    <div className="lobby-shared">
                      <span className="lobby-shared-tag">Imported model{m.state === 'running' ? ' · live session' : ''}</span>
                      <span className="small">
                        {m.shared.importer ? `Made with the ${m.shared.importer} importer` : 'Made with an importer'}
                        {m.shared.source ? ` from ${m.shared.source}` : ''}
                      </span>
                      <span className="lobby-shared-actions">
                        {m.download && (
                          <a
                            className="button-like"
                            href={`${lobbyApi}/models/${encodeURIComponent(m.id)}/download`}
                            download
                            title="Download this model's project (a zip) to open in your own modelling tool: File > Import > Existing Projects into Workspace > Select archive file"
                          >
                            <Download size={14} /> Download (zip)
                          </a>
                        )}
                        <CopyJoinLink id={m.id} />
                      </span>
                    </div>
                    <p className="lobby-desc muted small lobby-sub">in “{m.title}”</p>
                  </>
                ) : (
                  <>
                    <h2>{m.title}</h2>
                    <p className="lobby-desc">{m.description}</p>
                  </>
                )}
                {m.state === 'error' && m.error && <p className="lobby-err small">{m.error}</p>}
                {!!m.importers?.length && (
                  <CardImport m={m} primary={importFirst} disabled={joinBlocked} onImport={(hash) => void join(m, false, undefined, hash)} />
                )}
                {m.kept && !busy && (
                  <p className="muted small">
                    The work from its last session is kept until {keptTime(m.kept.until ?? m.kept.stoppedAt)}: opening it resumes there.{' '}
                    <button disabled={joinBlocked} onClick={() => void join(m, true)}>
                      Start from a fresh copy
                    </button>
                  </p>
                )}
                <div className="lobby-card-foot">
                  <span className="muted small" title="people in this model now">
                    <Users size={13} /> {m.users} {m.users === 1 ? 'person' : 'people'} here
                  </span>
                  <span style={{ flex: 1 }} />
                  <button
                    className={importFirst ? '' : 'primary'}
                    disabled={joinBlocked}
                    title={m.shared ? 'Join the session with the shared model' : importFirst ? 'Open the session as it is' : undefined}
                    onClick={() => void join(m)}
                  >
                    {busy ? (
                      <>
                        <Loader2 size={14} className="spin" /> {running ? 'Joining…' : 'Starting…'}
                      </>
                    ) : (
                      <>
                        <LogIn size={14} /> {m.users > 0 ? `Join (${m.users} here)` : m.shared ? 'Open the model' : 'Open'}
                      </>
                    )}
                  </button>
                </div>
                {busy && (
                  <div className="lobby-progress">
                    <div className="bar">
                      <span style={{ width: `${Math.min(95, (elapsed / 90) * 100)}%` }} />
                    </div>
                    <div className="muted small">
                      {running
                        ? 'opening…'
                        : `starting ${toolLabel(m.tool)} and loading the model · ${elapsed} s (a cold start takes 30–90 s)`}
                    </div>
                  </div>
                )}
                {failed && <p className="lobby-err small">Could not open it: {joining.error}</p>}
              </article>
            )
          })}
          {data?.new && <PlusCard info={data.new} maxInstances={data.capacity.max} onOpen={(file) => setNewOpen({ file })} />}
        </div>

        <div className="lobby-foot dim small">
          <span>
            BenchWrap wraps stock Eclipse Capella and Papyrus (EPL-2.0); this demo is an experiment and may be reset or
            taken offline at any time.
          </span>
          <span title="BenchWrap's version">BenchWrap {APP_VERSION}</span>
          <a href={LEGAL_HASH}>Legal</a>
        </div>
      </div>
      {newOpen && data?.new && (
        <NewModelDialog
          info={data.new}
          initialFile={newOpen.file}
          name={identity}
          onClose={() => setNewOpen(null)}
          onCreated={(n) => {
            if (!me && n) {
              setUser(n)
              setName(n)
            }
            load()
          }}
          onOpenModel={(id) => (location.href = `${lobbyRoot}m/${encodeURIComponent(id)}/`)}
        />
      )}
      {askName && (
        <NameAsk
          model={askName.m.title}
          initial={name}
          onCancel={() => setAskName(null)}
          onDone={(n) => {
            const { m, fresh, hash } = askName
            setAskName(null)
            setName(n)
            void join(m, fresh, n, hash)
          }}
        />
      )}
    </div>
  )
}

/** The name, asked in the middle of the screen over a shaded page before a first join. */
function NameAsk({ model, initial, onDone, onCancel }: { model: string; initial: string; onDone: (name: string) => void; onCancel: () => void }) {
  const [n, setN] = useState(initial)
  useEffect(() => {
    const esc = (e: KeyboardEvent) => e.key === 'Escape' && onCancel()
    window.addEventListener('keydown', esc)
    return () => window.removeEventListener('keydown', esc)
  }, [onCancel])
  return (
    <div className="modal-back" onMouseDown={(e) => e.target === e.currentTarget && onCancel()}>
      <form
        className="modal"
        role="dialog"
        aria-modal="true"
        aria-labelledby="name-ask-title"
        onSubmit={(e) => {
          e.preventDefault()
          if (n.trim()) onDone(n.trim().slice(0, NAME_MAX))
        }}
      >
        <h3 id="name-ask-title">Who are you?</h3>
        <p className="muted small">
          Before you open “{model}”: the others in the model see this name next to your cursor and your changes.
        </p>
        <input autoFocus className="filter" placeholder="Your name" maxLength={NAME_MAX} value={n} onChange={(e) => setN(e.target.value)} />
        <button type="submit" disabled={!n.trim()}>
          <LogIn size={14} /> Join
        </button>
      </form>
    </div>
  )
}
