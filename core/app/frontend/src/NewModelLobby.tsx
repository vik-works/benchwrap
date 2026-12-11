// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

/**
 * The lobby's "New model" (core/lobby newmodels.py): the "+" card, its dialog (one drop area for a project .zip or a
 * specification PDF, or a published document to choose), the card of a made model (greyed and pulsating with its steps
 * while it is made; then like any model card, with "Delete" for the browser that made it) and the steps, which the
 * workbench shows too while its model is made.
 */
import { useEffect, useRef, useState, type ReactNode } from 'react'
import { Check, Circle, CircleAlert, FileUp, Loader2, MoreHorizontal, Plus, Trash2, X } from 'lucide-react'
import { lobbyApi, lobbyRoot } from './base'
import { lobbyHeaders, templateFor } from './lobbyNew'

export type CreationStep = { id: string; label: string; status: 'pending' | 'running' | 'done' | 'failed' | 'skipped'; message?: string; since?: string }
export type Creation = { state: 'creating' | 'ready' | 'failed'; steps?: CreationStep[]; error?: string }

export type NewTemplate = {
  id: string
  kind: 'project' | 'importer'
  label: string
  description?: string
  accept: string[]
  importer: string
  importerLabel?: string
  phrase?: string
  tools?: { label: string; tool: string; toolVersion?: string }[]
  params?: { id: string; label: string; required?: boolean; default?: string; choices: { value: string; label: string }[] }[]
}
export type NewInfo = {
  templates: NewTemplate[]
  maxUpload: number
  count: number
  max: number
  available: boolean
  reason?: 'disabled' | 'capacity' | 'models'
}

/** what a refusal says (the lobby's {error, message}), and what was recognised */
type Refusal = { error: string; message: string; detected?: { label?: string } | null; migrate?: string | null }

const reasonText = (info: NewInfo, maxInstances?: number): string | null =>
  info.reason === 'disabled'
    ? 'The sandbox is paused right now.'
    : info.reason === 'models'
      ? `The sandbox holds ${info.max} made models, as many as it may: a new one is possible once one is deleted.`
      : info.reason === 'capacity'
        ? `All ${maxInstances ?? ''} instances are in use, and a new model needs one of its own. Try again in a few minutes.`
        : null

// ---------------------------------------------------------------------------------------------------------- steps

function StepIcon({ s }: { s: CreationStep['status'] }) {
  if (s === 'running') return <Loader2 size={13} className="spin" />
  if (s === 'done') return <Check size={13} className="ok" />
  if (s === 'failed') return <CircleAlert size={13} className="bad" />
  return <Circle size={11} className="pending" />
}

/** The making's steps, as the lobby reports them (the import's own stages are inside "Import", "Opening", "Diagrams"). */
export function CreationSteps({ creation, compact }: { creation: Creation; compact?: boolean }) {
  const [, tick] = useState(0)
  const running = creation.steps?.some((s) => s.status === 'running')
  useEffect(() => {
    if (!running) return
    const t = window.setInterval(() => tick((x) => x + 1), 1000)
    return () => window.clearInterval(t)
  }, [running])
  return (
    <ol className={'creation-steps' + (compact ? ' compact' : '')}>
      {(creation.steps ?? []).map((s) => {
        const secs = s.status === 'running' && s.since ? Math.max(0, Math.round((Date.now() - Date.parse(s.since)) / 1000)) : null
        return (
          <li key={s.id} className={`creation-step ${s.status}`}>
            <StepIcon s={s.status} />
            <span className="creation-step-label">{s.label}</span>
            {(s.message || secs != null) && (
              <span className="creation-step-msg" title={s.message}>
                {s.message}
                {secs != null && secs > 2 ? ` · ${secs} s` : ''}
              </span>
            )}
          </li>
        )
      })}
    </ol>
  )
}

// ---------------------------------------------------------------------------------------------------------- the "+" card

export function PlusCard({ info, maxInstances, onOpen }: { info: NewInfo; maxInstances?: number; onOpen: (f: File | null) => void }) {
  const [over, setOver] = useState(false)
  const blocked = reasonText(info, maxInstances)
  const ways = info.templates.map((t) => (t.kind === 'project' ? 'an Eclipse project (.zip)' : t.phrase ?? t.label.replace(/^From /, '')))
  return (
    <article
      className={'lobby-card plus' + (over ? ' over' : '') + (blocked ? ' blocked' : '')}
      role="button"
      tabIndex={0}
      aria-label="New model"
      aria-disabled={!!blocked}
      onClick={() => !blocked && onOpen(null)}
      onKeyDown={(e) => (e.key === 'Enter' || e.key === ' ') && !blocked && (e.preventDefault(), onOpen(null))}
      onDragOver={(e) => {
        if (blocked || !e.dataTransfer.types.includes('Files')) return
        e.preventDefault()
        e.dataTransfer.dropEffect = 'copy'
        setOver(true)
      }}
      onDragLeave={() => setOver(false)}
      onDrop={(e) => {
        if (blocked) return
        e.preventDefault()
        setOver(false)
        onOpen(e.dataTransfer.files?.[0] ?? null)
      }}
    >
      <div className="plus-icon">
        <Plus size={30} />
      </div>
      <h2>New model</h2>
      <p className="lobby-desc small">{blocked ?? `From ${ways.join(' or ')}: click, or drop the file here.`}</p>
      <p className="muted small">
        {info.count} of {info.max} made models · your own instance, kept until you delete it
      </p>
    </article>
  )
}

// ---------------------------------------------------------------------------------------------------------- the dialog

type Phase =
  | { kind: 'form' }
  | { kind: 'sending'; progress: number }
  | { kind: 'refused'; refusal: Refusal }
  | { kind: 'created'; id: string; title: string; detected?: string }

export function NewModelDialog({
  info,
  initialFile,
  name,
  onClose,
  onCreated,
  onOpenModel,
}: {
  info: NewInfo
  initialFile: File | null
  /** the display name (the dialog asks for one when there is none) */
  name: string | null
  onClose: () => void
  onCreated: (name: string) => void
  onOpenModel: (id: string) => void
}) {
  const [file, setFile] = useState<File | null>(initialFile)
  const [error, setError] = useState<string | null>(null)
  const [phase, setPhase] = useState<Phase>({ kind: 'form' })
  const [title, setTitle] = useState('')
  const [who, setWho] = useState(name ?? '')
  const [dragging, setDragging] = useState(false)
  const choiceTpl = info.templates.find((t) => t.kind === 'importer' && t.params?.length)
  const choiceParam = choiceTpl?.params?.[0]
  const [choice, setChoice] = useState('')
  const xhr = useRef<XMLHttpRequest | null>(null)
  const accept = [...new Set(info.templates.flatMap((t) => t.accept))]
  const target = file ? templateFor(info, file) : null

  useEffect(() => {
    const esc = (e: KeyboardEvent) => e.key === 'Escape' && phase.kind !== 'sending' && onClose()
    window.addEventListener('keydown', esc)
    return () => window.removeEventListener('keydown', esc)
  }, [onClose, phase.kind])
  useEffect(() => () => xhr.current?.abort(), [])

  const pick = (f: File | null) => {
    setError(null)
    if (!f) return setFile(null)
    if (!templateFor(info, f)) {
      setFile(null)
      return setError(`${f.name}: this sandbox takes ${accept.join(' or ')} files here.`)
    }
    if (f.size > info.maxUpload) {
      setFile(null)
      return setError(`${f.name} is ${(f.size / 1048576).toFixed(1)} MB, more than the ${Math.round(info.maxUpload / 1048576)} MB an upload may have.`)
    }
    setFile(f)
    setChoice('')
  }

  const answer = (status: number, body: Record<string, unknown>) => {
    if (status === 201 && body.model) {
      const m = body.model as { id: string; title: string; detected?: string }
      onCreated(who.trim())
      setPhase({ kind: 'created', id: m.id, title: m.title, detected: m.detected ?? undefined })
      return
    }
    const r: Refusal = {
      error: String(body.error ?? status),
      message: String(body.message ?? body.error ?? `The lobby answered ${status}.`),
      detected: (body.detected as Refusal['detected']) ?? null,
      migrate: (body.migrate as string) ?? null,
    }
    setPhase({ kind: 'refused', refusal: r })
  }

  const send = () => {
    const as = who.trim()
    if (!as) return setError('Your name first: the card shows who made the model.')
    const q = new URLSearchParams()
    const t = file ? target : choiceTpl
    if (!t) return
    q.set('template', t.id)
    if (title.trim()) q.set('title', title.trim())
    const url = `${lobbyApi}/new?${q}`
    setError(null)
    if (!file) {
      if (!choiceParam || !choice) return setError('Drop a file, or choose a document.')
      setPhase({ kind: 'sending', progress: 1 })
      void fetch(url, { method: 'POST', headers: { ...lobbyHeaders(as), 'Content-Type': 'application/json' }, body: JSON.stringify({ params: { [choiceParam.id]: choice } }) })
        .then(async (r) => answer(r.status, await r.json().catch(() => ({}))))
        .catch((e) => setPhase({ kind: 'refused', refusal: { error: 'network', message: `The lobby is not reachable (${e}).` } }))
      return
    }
    // XMLHttpRequest, not fetch: the upload's progress
    const x = new XMLHttpRequest()
    xhr.current = x
    x.open('POST', url)
    for (const [k, v] of Object.entries({ ...lobbyHeaders(as), 'X-Upload-Name': encodeURIComponent(file.name), 'Content-Type': 'application/octet-stream' })) x.setRequestHeader(k, v)
    x.upload.onprogress = (e) => e.lengthComputable && setPhase({ kind: 'sending', progress: Math.round((e.loaded / e.total) * 100) })
    x.onload = () => {
      let body: Record<string, unknown> = {}
      try {
        body = JSON.parse(x.responseText)
      } catch {
        /* not JSON */
      }
      answer(x.status, body)
    }
    x.onerror = () => setPhase({ kind: 'refused', refusal: { error: 'network', message: 'The upload did not reach the lobby (the connection broke).' } })
    setPhase({ kind: 'sending', progress: 0 })
    x.send(file)
  }

  const drop = {
    onDragOver: (e: React.DragEvent) => {
      if (phase.kind !== 'form' || !e.dataTransfer.types.includes('Files')) return
      e.preventDefault()
      setDragging(true)
    },
    onDragLeave: (e: React.DragEvent) => e.currentTarget === e.target && setDragging(false),
    onDrop: (e: React.DragEvent) => {
      if (phase.kind !== 'form') return
      e.preventDefault()
      setDragging(false)
      pick(e.dataTransfer.files?.[0] ?? null)
    },
  }
  const projectTpl = info.templates.find((t) => t.kind === 'project')

  return (
    <div className="modal-back" {...drop} onMouseDown={(e) => e.target === e.currentTarget && phase.kind !== 'sending' && onClose()}>
      <div className={'modal new-model lobby-new' + (dragging ? ' dragging' : '')} role="dialog" aria-modal="true" aria-labelledby="lobby-new-title">
        <div className="new-model-head">
          <Plus size={17} />
          <h3 id="lobby-new-title">New model</h3>
          {phase.kind !== 'sending' && (
            <button className="plain icon" title="Close" aria-label="Close" onClick={onClose}>
              <X size={15} />
            </button>
          )}
        </div>

        {phase.kind === 'form' && (
          <form
            className="importer-form"
            onSubmit={(e) => {
              e.preventDefault()
              send()
            }}
          >
            <p className="muted small">
              It becomes a model of its own in this sandbox, with its own card that everyone sees, until you delete it.
            </p>
            <div className={'drop-zone big' + (dragging ? ' over' : '') + (file ? ' has-file' : '')}>
              <input
                type="file"
                accept={accept.join(',')}
                className="drop-input"
                aria-label="Choose a file"
                onChange={(e) => {
                  pick(e.target.files?.[0] ?? null)
                  e.target.value = ''
                }}
              />
              <FileUp size={24} />
              {file ? (
                <span className="drop-text">
                  <b>{file.name}</b>
                  <span className="muted small">
                    · {(file.size / 1048576).toFixed(1)} MB → {target?.kind === 'project' ? 'project import (Capella or Papyrus, by its content)' : target?.label}
                  </span>
                  <button
                    type="button"
                    className="plain small"
                    onClick={(e) => {
                      e.preventDefault()
                      setFile(null)
                    }}
                  >
                    remove
                  </button>
                </span>
              ) : (
                <span className="drop-text">
                  <b>Drop {info.templates.map((t) => (t.kind === 'project' ? 'an Eclipse project (.zip)' : `a specification (${t.accept.join(', ')})`)).join(' or ')} here</b>
                  <span className="muted small">or click to choose · up to {Math.round(info.maxUpload / 1048576)} MB</span>
                </span>
              )}
            </div>
            <ul className="lobby-new-ways small">
              {projectTpl && (
                <li>
                  <b>.zip</b>: an Eclipse modelling project (in Capella or Papyrus: File &gt; Export &gt; General &gt; Archive File). Opens in{' '}
                  {(projectTpl.tools ?? []).map((t) => t.label).join(', ') || 'a matching tool'}; the sandbox picks the image for its tool and version.
                </li>
              )}
              {info.templates
                .filter((t) => t.kind === 'importer')
                .map((t) => (
                  <li key={t.id}>
                    <b>{t.accept.join(', ')}</b>: {t.label}
                    {t.tools?.[0] ? ` (in ${t.tools[0].label})` : ''}
                    {t.description && <span className="dim"> · {t.description}</span>}
                  </li>
                ))}
            </ul>
            {choiceTpl && choiceParam && (
              <div className="importer-param">
                <label htmlFor="lobby-new-choice">or choose a published document ({choiceTpl.importerLabel ?? choiceTpl.label})</label>
                <select id="lobby-new-choice" value={choice} disabled={!!file} onChange={(e) => setChoice(e.target.value)}>
                  <option value="">{choiceParam.label}: —</option>
                  {choiceParam.choices.map((c) => (
                    <option key={c.value} value={c.value}>
                      {c.label}
                    </option>
                  ))}
                </select>
              </div>
            )}
            <div className="importer-param">
              <label htmlFor="lobby-new-title-input">Title (optional)</label>
              <input id="lobby-new-title-input" type="text" maxLength={120} placeholder="from the model, else the file's name" value={title} onChange={(e) => setTitle(e.target.value)} />
            </div>
            {!name && (
              <div className="importer-param">
                <label htmlFor="lobby-new-who">Your name</label>
                <input id="lobby-new-who" type="text" maxLength={60} placeholder="shown on the card" value={who} onChange={(e) => setWho(e.target.value)} />
              </div>
            )}
            {error && <div className="error small">{error}</div>}
            <div className="new-model-actions">
              <span className="muted small">Shown to every visitor: nothing confidential.</span>
              <span style={{ flex: 1 }} />
              <button type="button" className="plain" onClick={onClose}>
                Cancel
              </button>
              <button type="submit" disabled={!file && !choice}>
                Make the model
              </button>
            </div>
          </form>
        )}

        {phase.kind === 'sending' && (
          <div className="lobby-new-sending">
            <CreationSteps
              creation={{
                state: 'creating',
                steps: [
                  { id: 'upload', label: 'Upload', status: file && phase.progress < 100 ? 'running' : 'done', message: file ? `${file.name} · ${phase.progress} %` : 'a published document' },
                  { id: 'checks', label: 'Checks', status: !file || phase.progress >= 100 ? 'running' : 'pending', message: file ? 'type, size, archive safety' : undefined },
                  { id: 'detect', label: 'Tool and version', status: 'pending' },
                ],
              }}
            />
            {file && (
              <div className="lobby-progress">
                <div className="bar">
                  <span style={{ width: `${phase.progress}%` }} />
                </div>
              </div>
            )}
          </div>
        )}

        {phase.kind === 'refused' && (
          <div className="lobby-new-result refused" role="alert">
            <CircleAlert size={18} className="bad" />
            <div>
              {phase.refusal.detected?.label && <div className="muted small">Recognised: {phase.refusal.detected.label}</div>}
              <p>{phase.refusal.message}</p>
              {phase.refusal.migrate && <p className="muted small">Migrating is the way to use it here today: then upload the migrated project.</p>}
              <div className="new-model-actions">
                <span style={{ flex: 1 }} />
                <button className="plain" onClick={onClose}>
                  Close
                </button>
                <button
                  onClick={() => {
                    setFile(null)
                    setPhase({ kind: 'form' })
                  }}
                >
                  Choose another file
                </button>
              </div>
            </div>
          </div>
        )}

        {phase.kind === 'created' && (
          <div className="lobby-new-result created">
            <Check size={18} className="ok" />
            <div>
              <p>
                <b>{phase.title}</b> is being made{phase.detected ? ` (${phase.detected})` : ''}. Its card is in the lobby now and shows each step; it opens like any
                model once it is ready.
              </p>
              <div className="new-model-actions">
                <span style={{ flex: 1 }} />
                <button className="plain" onClick={onClose}>
                  Back to the lobby
                </button>
                <button onClick={() => onOpenModel(phase.id)}>Watch it in the workbench</button>
              </div>
            </div>
          </div>
        )}
      </div>
    </div>
  )
}

// ---------------------------------------------------------------------------------------------------------- a made model's card

export type MadeModel = {
  id: string
  title: string
  description: string
  owner?: string | null
  createdAt?: string
  source?: string | null
  detected?: string | null
  mine?: boolean
  creation?: Creation
}

/** The card's "…" menu with Delete (for the browser that made the model), and the in-app confirmation. */
export function MadeMenu({ m, onDeleted }: { m: MadeModel; onDeleted: () => void }) {
  const [open, setOpen] = useState(false)
  const [confirm, setConfirm] = useState(false)
  const ref = useRef<HTMLDivElement>(null)
  useEffect(() => {
    if (!open) return
    const away = (e: MouseEvent) => !ref.current?.contains(e.target as Node) && setOpen(false)
    window.addEventListener('mousedown', away)
    return () => window.removeEventListener('mousedown', away)
  }, [open])
  if (!m.mine) return null
  return (
    <div className="made-menu" ref={ref} onClick={(e) => e.stopPropagation()}>
      <button className="plain icon" aria-label="More" title="More" aria-expanded={open} onClick={() => setOpen((o) => !o)}>
        <MoreHorizontal size={16} />
      </button>
      {open && (
        <div className="made-menu-pop" role="menu">
          <button
            role="menuitem"
            className="danger"
            onClick={() => {
              setOpen(false)
              setConfirm(true)
            }}
          >
            <Trash2 size={14} /> Delete…
          </button>
        </div>
      )}
      {confirm && <ConfirmDelete m={m} onCancel={() => setConfirm(false)} onDeleted={onDeleted} />}
    </div>
  )
}

function ConfirmDelete({ m, onCancel, onDeleted }: { m: MadeModel; onCancel: () => void; onDeleted: () => void }) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  useEffect(() => {
    const esc = (e: KeyboardEvent) => e.key === 'Escape' && !busy && onCancel()
    window.addEventListener('keydown', esc)
    return () => window.removeEventListener('keydown', esc)
  }, [busy, onCancel])
  const del = async () => {
    setBusy(true)
    setError(null)
    try {
      const r = await fetch(`${lobbyApi}/models/${encodeURIComponent(m.id)}`, { method: 'DELETE', headers: lobbyHeaders() })
      const d = await r.json().catch(() => ({}))
      if (!r.ok) throw new Error(d.message ?? d.error ?? `${r.status}`)
      onDeleted()
    } catch (e) {
      setError(String(e).replace(/^Error: /, ''))
      setBusy(false)
    }
  }
  return (
    <div className="modal-back" onMouseDown={(e) => e.target === e.currentTarget && !busy && onCancel()}>
      <div className="modal confirm" role="alertdialog" aria-modal="true" aria-labelledby="confirm-delete-title">
        <h3 id="confirm-delete-title">Delete “{m.title}”?</h3>
        <p className="muted small">
          This stops its session (anyone in it is sent back to the lobby) and removes the model, its history and its card from the sandbox. It cannot be undone:
          download it first if you want to keep it.
        </p>
        {error && <div className="error small">{error}</div>}
        <div className="new-model-actions">
          <span style={{ flex: 1 }} />
          <button className="plain" disabled={busy} onClick={onCancel} autoFocus>
            Cancel
          </button>
          <button className="danger" disabled={busy} onClick={() => void del()}>
            {busy ? <Loader2 size={14} className="spin" /> : <Trash2 size={14} />} Delete
          </button>
        </div>
      </div>
    </div>
  )
}

/** The body of a made model's card (the Lobby adds the badge, the state and the actions). */
export function MadeBody({ m, actions }: { m: MadeModel; actions: ReactNode }) {
  const c = m.creation
  const when = m.createdAt ? new Date(m.createdAt).toLocaleDateString(undefined, { day: 'numeric', month: 'short' }) : ''
  if (c && c.state !== 'ready') {
    return (
      <>
        <h2>{m.title}</h2>
        <p className="muted small lobby-sub">
          {c.state === 'failed' ? 'Could not be made' : 'Being made'}
          {m.source ? ` from ${m.source}` : ''}
          {m.owner ? ` · by ${m.owner}` : ''}
        </p>
        {c.state === 'failed' ? (
          <p className="lobby-err small">
            {c.error} <span className="muted">(this card goes by itself in a few minutes)</span>
          </p>
        ) : (
          <CreationSteps creation={c} compact />
        )}
        {actions}
      </>
    )
  }
  return (
    <>
      <h2>{m.title}</h2>
      <p className="lobby-desc">
        Made from {m.source ?? 'an upload'}
        {m.owner ? ` by ${m.owner}` : ''}
        {when ? ` · ${when}` : ''}
        {m.detected ? <span className="muted small"> · {m.detected}</span> : null}
      </p>
      {actions}
    </>
  )
}

// ---------------------------------------------------------------------------------------------------------- in the workbench

/**
 * The workbench of a model that is still being made (the lobby card's click lands here): the same steps as the card,
 * until the model is ready (then it opens here as usual) or the making failed.
 */
export function CreationPanel({ id }: { id: string }) {
  const [m, setM] = useState<{ title: string; creation?: Creation } | null>(null)
  const [hidden, setHidden] = useState(false)
  const done = !!m && (!m.creation || m.creation.state === 'ready')
  useEffect(() => {
    if (done) return
    let stop = false
    const poll = () =>
      fetch(`${lobbyApi}/models/${encodeURIComponent(id)}`, { headers: lobbyHeaders() })
        .then((r) => (r.ok ? r.json() : null))
        .then((d) => !stop && d && setM({ title: d.title, creation: d.creation }))
        .catch(() => {})
    void poll()
    const t = window.setInterval(() => !document.hidden && void poll(), 2000)
    return () => {
      stop = true
      window.clearInterval(t)
    }
  }, [id, done])
  if (!m?.creation || m.creation.state === 'ready' || hidden) return null
  const failed = m.creation.state === 'failed'
  return (
    <div className={'creation-panel' + (failed ? ' failed' : '')} role="status">
      <div className="creation-panel-head">
        {failed ? <CircleAlert size={16} className="bad" /> : <Loader2 size={16} className="spin" />}
        <b>{failed ? `“${m.title}” could not be made` : `Making “${m.title}”`}</b>
        <span style={{ flex: 1 }} />
        <button className="plain icon" title="Hide" aria-label="Hide" onClick={() => setHidden(true)}>
          <X size={14} />
        </button>
      </div>
      {failed ? <p className="lobby-err small">{m.creation.error}</p> : <CreationSteps creation={m.creation} />}
      <p className="muted small">
        {failed ? (
          <a href={lobbyRoot}>Back to the lobby</a>
        ) : (
          'The model opens here for everyone in this session once it is ready; the import’s stages also show in “New model from…”.'
        )}
      </p>
    </div>
  )
}
