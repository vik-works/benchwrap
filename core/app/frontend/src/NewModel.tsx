// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

import { useEffect, useMemo, useRef, useState } from 'react'
import { Check, ChevronDown, ChevronUp, CircleAlert, FilePlus2, FileUp, Loader2, TriangleAlert, X } from 'lucide-react'
import { api, jobRunning, type ImportEvent, type ImportJob, type ImporterInfo, type Importers, type ShareState } from './api'
import { ShareBox } from './Share'

/** Does a file fit an <input accept> string (".pdf,application/pdf")? Empty accept: anything. */
function accepts(accept: string | undefined, f: File): boolean {
  if (!accept) return true
  const name = f.name.toLowerCase()
  return accept
    .split(',')
    .map((a) => a.trim().toLowerCase())
    .some((a) => (a.startsWith('.') ? name.endsWith(a) : a.endsWith('/*') ? f.type.startsWith(a.slice(0, -1)) : f.type === a))
}

const PHASES: { phase: ImportEvent['phase']; title: string }[] = [
  { phase: 'run', title: 'Making the model' },
  { phase: 'open', title: 'Opening it' },
  { phase: 'post', title: 'Building in the open model' },
]

/**
 * "New model from…": choose an importer (backend importers.py, a plugin), fill in its parameters, start; then the job's
 * stages as they arrive (the session's live events carry them, so everyone here sees the same progress). While the
 * open model is being built (diagrams), the dialog folds into a small card so that the diagrams can be watched.
 */
export function NewModel({
  job,
  showJob,
  preset,
  share,
  onShare,
  onClose,
}: {
  /** the session's current or last job (live, from the "import" events) */
  job: ImportJob | null
  /** open on the job (also a finished one), not on the form */
  showJob?: boolean
  /** the importer chosen and parameter values set when the form opens (a link, the lobby card): unknown ones are left
   *  out, a choice only with one of its values */
  preset?: { importer: string; values: Record<string, string> } | null
  /** "Share in the lobby" (under a lobby that offers it): shown once the model is open */
  share?: ShareState | null
  onShare?: (s: ShareState) => void
  onClose: () => void
}) {
  const [info, setInfo] = useState<Importers | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [chosen, setChosen] = useState<string | null>(null)
  const [values, setValues] = useState<Record<string, string>>({})
  const [file, setFile] = useState<File | null>(null)
  const [starting, setStarting] = useState(false)
  // the job this dialog shows: one running in the session, or the one started here (until "New import")
  const [shownJob, setShownJob] = useState<string | null>(job && (jobRunning(job) || showJob) ? job.id : null)
  const [compact, setCompact] = useState(false)
  const [dragging, setDragging] = useState(false)
  const shown = job && job.id === shownJob ? job : null
  // the preset applies once, as the dialog opens
  const presetRef = useRef(preset)

  useEffect(() => {
    api
      .importers()
      .then((d) => {
        setInfo(d)
        const wanted = d.importers.find((i) => i.id === presetRef.current?.importer)
        if (d.importers.length) setChosen((c) => c ?? (wanted ?? d.importers[0]).id)
      })
      .catch((e) => setError(String(e)))
  }, [])
  // someone else started one while the form was open: show it (one job per session)
  useEffect(() => {
    if (jobRunning(job) && job!.id !== shownJob) setShownJob(job!.id)
  }, [job, shownJob])
  // the model is open and being built: fold away so that the diagrams can be watched
  const state = shown?.state
  const prevState = useRef(state)
  useEffect(() => {
    if (state === 'post' && prevState.current !== 'post') setCompact(true)
    prevState.current = state
  }, [state])

  const importer = info?.importers.find((i) => i.id === chosen) ?? null
  useEffect(() => {
    if (!importer) return
    const v: Record<string, string> = {}
    for (const p of importer.params) if (p.type !== 'file' && p.default != null) v[p.id] = p.default
    const preset = presetRef.current
    if (preset && preset.importer === importer.id) {
      presetRef.current = null
      for (const p of importer.params) {
        const x = preset.values[p.id]
        if (x == null || p.type === 'file') continue
        if (p.type === 'choice' ? p.choices?.some((c) => c.value === x) : p.type === 'text') v[p.id] = x
      }
    }
    setValues(v)
    setFile(null)
  }, [importer])

  const start = async () => {
    if (!importer) return
    setStarting(true)
    setError(null)
    try {
      const fileParam = importer.params.find((p) => p.type === 'file')
      const params = Object.fromEntries(Object.entries(values).filter(([, v]) => v !== ''))
      // a file replaces the choice where the importer offers both (its own run() decides what wins)
      const r = await api.startImport(importer.id, params, file && fileParam ? { param: fileParam.id, file } : undefined)
      setShownJob(r.job.id)
    } catch (e) {
      setError(String(e).replace(/^Error: /, ''))
    } finally {
      setStarting(false)
    }
  }

  if (shown && compact) {
    return <ImportCard job={shown} onExpand={() => setCompact(false)} onClose={onClose} />
  }

  const tooBig = !!file && !!info && file.size > info.maxUpload
  const fileParam = importer?.params.find((p) => p.type === 'file')
  const canDrop = !shown && !!fileParam && !!info?.uploads
  // a file dropped anywhere on the dialog (or the shade around it) goes to the importer's file parameter
  const drop = {
    onDragOver: (e: React.DragEvent) => {
      if (!canDrop || !e.dataTransfer.types.includes('Files')) return
      e.preventDefault()
      e.dataTransfer.dropEffect = 'copy'
      setDragging(true)
    },
    onDragLeave: (e: React.DragEvent) => {
      if (e.currentTarget === e.target) setDragging(false)
    },
    onDrop: (e: React.DragEvent) => {
      if (!canDrop) return
      e.preventDefault()
      setDragging(false)
      const f = e.dataTransfer.files?.[0]
      if (!f) return
      if (!accepts(fileParam?.accept, f)) {
        setError(`${f.name}: not a file this importer takes (${fileParam?.accept})`)
        return
      }
      setError(null)
      setFile(f)
    },
  }
  return (
    <div className="modal-back" {...drop} onMouseDown={(e) => e.target === e.currentTarget && !jobRunning(shown) && onClose()}>
      <div className={'modal new-model' + (dragging ? ' dragging' : '')} role="dialog" aria-label="New model" onMouseDown={(e) => e.stopPropagation()}>
        <div className="new-model-head">
          <FilePlus2 size={17} />
          <h3>{shown ? shown.label : 'New model from…'}</h3>
          {shown && jobRunning(shown) && (
            <button className="plain icon" title="Fold away (the import goes on)" aria-label="Fold away" onClick={() => setCompact(true)}>
              <ChevronDown size={15} />
            </button>
          )}
          <button className="plain icon" title="Close" aria-label="Close" onClick={onClose}>
            <X size={15} />
          </button>
        </div>
        {shown ? (
          <>
            {/* once the model is open: share it in the lobby, copy the session link (above the long list of stages) */}
            {share?.available && onShare && shown.model && shown.state !== 'failed' && shown.state !== 'cancelled' && shown.state !== 'running' && (
              <ShareBox share={share} onChange={onShare} />
            )}
            <JobView job={shown} />
            <div className="new-model-actions">
              {jobRunning(shown) ? (
                <button className="plain" onClick={() => void api.cancelImport().catch((e) => setError(String(e)))}>
                  Cancel import
                </button>
              ) : (
                <button className="plain" onClick={() => setShownJob(null)}>
                  New import…
                </button>
              )}
              <span style={{ flex: 1 }} />
              <button onClick={onClose}>{jobRunning(shown) ? 'Hide' : 'Close'}</button>
            </div>
          </>
        ) : !info ? (
          <div className="muted">{error ?? 'loading…'}</div>
        ) : !info.importers.length ? (
          <div className="muted">No importer is available in this session.</div>
        ) : (
          <>
            {info.importers.length > 1 && (
              <div className="importer-list" role="radiogroup" aria-label="Importer">
                {info.importers.map((i) => (
                  <label key={i.id} className={'importer-item' + (i.id === chosen ? ' on' : '')}>
                    <input type="radio" name="importer" checked={i.id === chosen} onChange={() => setChosen(i.id)} />
                    <span>
                      <b>{i.label}</b>
                      <span className="muted small"> · {i.tool}</span>
                    </span>
                  </label>
                ))}
              </div>
            )}
            {importer && (
              <form
                className="importer-form"
                onSubmit={(e) => {
                  e.preventDefault()
                  void start()
                }}
              >
                {info.importers.length === 1 && <div className="importer-title">{importer.label}</div>}
                {importer.description && <p className="muted small">{importer.description}</p>}
                <Params importer={importer} values={values} setValues={setValues} file={file} setFile={setFile} uploads={info.uploads} maxUpload={info.maxUpload} dragging={dragging} />
                {tooBig && <div className="error small">The file is larger than {Math.round(info.maxUpload / 1048576)} MB.</div>}
                {error && <div className="error small">{error}</div>}
                {jobRunning(job) && <div className="muted small">An import is running in this session already.</div>}
                <div className="new-model-actions">
                  <span style={{ flex: 1 }} />
                  <button type="button" className="plain" onClick={onClose}>
                    Cancel
                  </button>
                  <button type="submit" disabled={starting || tooBig || jobRunning(job)}>
                    {starting ? 'Starting…' : 'Make the model'}
                  </button>
                </div>
              </form>
            )}
          </>
        )}
      </div>
    </div>
  )
}

function Params({
  importer,
  values,
  setValues,
  file,
  setFile,
  uploads,
  maxUpload,
  dragging,
}: {
  importer: ImporterInfo
  values: Record<string, string>
  setValues: (f: (v: Record<string, string>) => Record<string, string>) => void
  file: File | null
  setFile: (f: File | null) => void
  uploads: boolean
  maxUpload: number
  dragging: boolean
}) {
  return (
    <>
      {importer.params.map((p) => {
        if (p.type === 'file' && !uploads) return null
        const id = `imp-${importer.id}-${p.id}`
        return (
          <div key={p.id} className="importer-param">
            <label htmlFor={id}>
              {p.label}
              {p.required && <span className="req"> *</span>}
            </label>
            {p.type === 'choice' ? (
              <select
                id={id}
                value={values[p.id] ?? ''}
                disabled={!!file && importer.params.some((q) => q.type === 'file')}
                onChange={(e) => setValues((v) => ({ ...v, [p.id]: e.target.value }))}
              >
                {!p.required && <option value="">—</option>}
                {p.choices?.map((c) => (
                  <option key={c.value} value={c.value} title={c.description}>
                    {c.label}
                  </option>
                ))}
              </select>
            ) : p.type === 'file' ? (
              <div className={'drop-zone' + (dragging ? ' over' : '') + (file ? ' has-file' : '')}>
                <input
                  id={id}
                  type="file"
                  accept={p.accept}
                  className="drop-input"
                  onChange={(e) => {
                    setFile(e.target.files?.[0] ?? null)
                    e.target.value = ''
                  }}
                />
                <FileUp size={22} />
                {file ? (
                  <span className="drop-text">
                    <b>{file.name}</b> <span className="muted small">· {(file.size / 1048576).toFixed(1)} MB</span>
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
                    <b>Drop the {p.accept?.includes('pdf') ? 'PDF' : 'file'} here</b> <span className="muted small">or click to choose a file · up to {Math.round(maxUpload / 1048576)} MB</span>
                  </span>
                )}
              </div>
            ) : (
              <input id={id} type="text" value={values[p.id] ?? ''} placeholder={p.placeholder} onChange={(e) => setValues((v) => ({ ...v, [p.id]: e.target.value }))} />
            )}
            {p.help && <div className="muted small">{p.help}</div>}
          </div>
        )
      })}
    </>
  )
}

function StatusIcon({ s }: { s: ImportEvent['status'] | 'cancelled' }) {
  if (s === 'running') return <Loader2 size={14} className="spin" />
  if (s === 'done') return <Check size={14} className="ok" />
  if (s === 'warning') return <TriangleAlert size={14} className="warn" />
  return <CircleAlert size={14} className="bad" />
}

function stateText(j: ImportJob): string {
  switch (j.state) {
    case 'running':
      return 'running'
    case 'opening':
      return 'opening the model'
    case 'post':
      return 'model open, building'
    case 'done':
      return `done in ${Math.round((j.finished ?? Date.now() / 1000) - j.started)} s`
    case 'cancelled':
      return 'cancelled'
    default:
      return 'failed'
  }
}

/** The stages of a job, by phase, with their counts and messages. */
export function JobView({ job }: { job: ImportJob }) {
  const byPhase = useMemo(() => PHASES.map((p) => ({ ...p, events: job.events.filter((e) => e.phase === p.phase) })), [job])
  return (
    <div className="import-job">
      <div className="muted small">
        {job.user ? `${job.user} · ` : ''}
        {stateText(job)}
        {job.project ? ` · ${job.project}` : ''}
      </div>
      {byPhase
        .filter((p) => p.events.length)
        .map((p) => (
          <div key={p.phase} className="import-phase">
            <div className="import-phase-title">{p.title}</div>
            <ul>
              {p.events.map((e) => (
                <li key={e.stage} className={`import-stage ${e.status}`}>
                  <StatusIcon s={e.status} />
                  <div>
                    <div className="import-stage-name">{e.stage}</div>
                    {e.counts && Object.keys(e.counts).length > 0 && (
                      <div className="import-counts">
                        {Object.entries(e.counts).map(([k, v]) => (
                          <span key={k} className="import-count">
                            <b>{typeof v === 'number' ? v.toLocaleString() : v}</b> {k}
                          </span>
                        ))}
                      </div>
                    )}
                    {e.message && <div className="import-message">{e.message}</div>}
                  </div>
                </li>
              ))}
            </ul>
          </div>
        ))}
      {job.state === 'running' && !job.events.length && (
        <div className="muted small">
          <Loader2 size={13} className="spin" /> starting…
        </div>
      )}
      {/* the error, unless a failed stage shows it already */}
      {job.error && job.state !== 'cancelled' && !job.events.some((e) => e.status === 'failed' && e.message) && (
        <div className="error import-error">{job.error}</div>
      )}
    </div>
  )
}

/** The folded dialog (and what others in the session see of someone's import): the latest stage, expandable. */
export function ImportCard({ job, onExpand, onClose }: { job: ImportJob; onExpand: () => void; onClose: () => void }) {
  const last = [...job.events].reverse().find((e) => e.status === 'running') ?? job.events[job.events.length - 1]
  const post = job.events.filter((e) => e.phase === 'post')
  const failed = job.state === 'failed' || job.state === 'cancelled'
  return (
    <div className={'import-card' + (failed ? ' failed' : '')} role="status">
      <StatusIcon s={jobRunning(job) ? 'running' : failed ? 'failed' : 'done'} />
      <div className="import-card-text" onClick={onExpand}>
        <div>
          <b>{job.label}</b> <span className="muted small">· {stateText(job)}</span>
        </div>
        <div className="muted small import-card-last">
          {job.error && failed ? job.error : last ? `${last.stage}${post.length > 1 ? ` · ${post.filter((e) => e.status !== 'running').length} done` : ''}` : 'starting…'}
        </div>
      </div>
      <button className="plain icon" title="Show the stages" aria-label="Show the stages" onClick={onExpand}>
        <ChevronUp size={15} />
      </button>
      {!jobRunning(job) && (
        <button className="plain icon" title="Close" aria-label="Close" onClick={onClose}>
          <X size={15} />
        </button>
      )}
    </div>
  )
}
