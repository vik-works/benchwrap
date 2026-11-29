// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

import { useTool } from './tool'
import { useEffect, useState } from 'react'
import { ArrowRight, Check, GitBranch, History as HistoryIcon, Loader2, LocateFixed, Tag, Workflow } from 'lucide-react'
import { api, type Commit, type HistoryInfo, type NamedVersion } from './api'
import { Avatar } from './Avatar'
import { Incoming } from './Incoming'
import { resumedHint, useResumedAt } from './InstanceNotice'

type Props = {
  version: number
  diagramIds: Set<string>
  onSelect: (id: string) => void
  onOpenDiagram: (uid: string) => void
}

function ago(t: number): string {
  const s = Math.round(Date.now() / 1000 - t)
  if (s < 60) return `${s}s ago`
  if (s < 3600) return `${Math.round(s / 60)}m ago`
  if (s < 86400) return `${Math.round(s / 3600)}h ago`
  return new Date(t * 1000).toLocaleDateString()
}

/** The model's git history (written by the historian), newest first; element ids in commit lines are links. */
export function History({ version, diagramIds, onSelect, onOpenDiagram }: Props) {
  const tool = useTool()
  const [data, setData] = useState<HistoryInfo | null>(null)
  const [open, setOpen] = useState<string | null>(null)
  const [, tick] = useState(0)
  /** a resumed instance: the commits before it started are undone from the history (a divider above the first) */
  const resumed = useResumedAt()
  const resumedT = resumed ? Date.parse(resumed) / 1000 : null
  const firstBefore = resumedT === null ? -1 : (data?.commits.findIndex((c) => c.time < resumedT) ?? -1)
  useEffect(() => {
    api.history().then(setData).catch(() => {})
  }, [version])
  useEffect(() => {
    const t = window.setInterval(() => tick((x) => x + 1), 15000) // keep "x ago" fresh
    return () => window.clearInterval(t)
  }, [])
  const reload = () => api.history().then(setData).catch(() => {})
  if (!data) return <div className="tree muted pad">loading…</div>
  if (!data.enabled) return <div className="tree muted pad small">No git working tree at {data.dir}: history is off.</div>
  return (
    <div className="tree history">
      {tool.has('import') && <Incoming version={version} onSelect={onSelect} />}
      {data.remote && (
        <div className="remote-status small">
          <span className="mono"><GitBranch size={13} /> {data.remote.branch}</span>
          {data.remote.remote ? (
            <>
              <ArrowRight size={12} />{' origin '}
              {data.push?.ok === false ? (
                <span className="error" title={data.push.error ?? ''}>push failed</span>
              ) : data.remote.ahead === 0 ? (
                <span className="ok"><Check size={13} /> in sync</span>
              ) : (
                <span className="dim">{data.remote.ahead} to push</span>
              )}
              {!!data.remote.behind && <span className="error"> · {data.remote.behind} incoming (import)</span>}
            </>
          ) : (
            <span className="dim"> · no remote</span>
          )}
        </div>
      )}
      {!!data.versions?.length && <Versions versions={data.versions} head={data.commits[0]?.hash} onDone={reload} />}
      {data.commits.map((c, i) => (
        <div key={c.hash} className="commit-wrap">
        {i === firstBefore && resumed && (
          <div className="history-resumed small dim" role="note">
            {resumedHint(resumed)}
          </div>
        )}
        <div className={`commit${open === c.hash ? ' open' : ''}`}>
          <div className="commit-head" onClick={() => setOpen(open === c.hash ? null : c.hash)}>
            <Avatar name={c.author} size={20} />
            <div className="commit-main">
              <div className="commit-subject">
                {c.tags?.map((t) => (
                  <span key={t.name} className="version-name" title={t.by ? `named by ${t.by}` : undefined}>
                    <Tag size={11} /> {t.name}
                  </span>
                ))}
                {c.subject}
              </div>
              <div className="dim small">
                {c.author} · {ago(c.time)} · <span className="mono">{c.hash.slice(0, 7)}</span>
                {c.stat ? ` · ${c.stat.replace(/ changed/, '').replace(/insertions?\(\+\)/, '+').replace(/deletions?\(-\)/, '−')}` : ''}
              </div>
            </div>
          </div>
          {open === c.hash && <VersionActions commit={c} current={i === 0} onDone={reload} />}
          {open === c.hash && (
            <div className="commit-body">
              {c.body.split('\n').map((line, i) => (
                <div key={i} className={line.startsWith('#') ? 'op' : line.includes(':') && /^[A-Z][\w-]+: /.test(line) ? 'trailer' : 'fact'}>
                  {linkify(line, diagramIds, onSelect, onOpenDiagram)}
                </div>
              ))}
            </div>
          )}
        </div>
        </div>
      ))}
    </div>
  )
}

const label = (c: Commit) => c.tags?.[0]?.name ?? c.hash.slice(0, 7)

/** The named versions (git tags) at the top of the panel, each restorable: one click back to "original". */
function Versions({ versions, head, onDone }: { versions: NamedVersion[]; head?: string; onDone: () => void }) {
  const [ask, setAsk] = useState<string | null>(null)
  return (
    <div className="version-bar small">
      <div className="dim">Named versions</div>
      {versions.map((v) => (
        <div key={v.name} className="version-row">
          {ask === v.name ? (
            <Confirm hash={v.hash} label={v.name} onDone={() => { setAsk(null); onDone() }} onCancel={() => setAsk(null)} />
          ) : (
            <>
              <span className="version-name" title={v.subject}><Tag size={11} /> {v.name}</span>
              <span className="dim grow">{v.by ? `${v.by} · ` : ''}{ago(v.time)}</span>
              {v.current || v.hash === head ? (
                <span className="dim">current</span>
              ) : (
                <button onClick={() => setAsk(v.name)} title={`Bring the model back to ${v.name}, for everyone`}>
                  <HistoryIcon size={13} /> Restore
                </button>
              )}
            </>
          )}
        </div>
      ))}
    </div>
  )
}

/** Under an opened commit: restore this version (not the current one), name it. */
function VersionActions({ commit, current, onDone }: { commit: Commit; current: boolean; onDone: () => void }) {
  const [mode, setMode] = useState<'idle' | 'restore' | 'name'>('idle')
  const [name, setName] = useState('')
  const [error, setError] = useState<string | null>(null)
  const nameIt = async () => {
    setError(null)
    try {
      await api.nameVersion(commit.hash, name.trim())
      setMode('idle')
      setName('')
      onDone()
    } catch (e) {
      setError(String(e instanceof Error ? e.message : e))
    }
  }
  if (mode === 'restore') return <div className="version-actions small"><Confirm hash={commit.hash} label={label(commit)} onDone={() => { setMode('idle'); onDone() }} onCancel={() => setMode('idle')} /></div>
  return (
    <div className="version-actions small">
      {mode === 'name' ? (
        <form onSubmit={(e) => { e.preventDefault(); void nameIt() }}>
          <input autoFocus value={name} maxLength={40} placeholder="e.g. before-review" aria-label="Name of this version"
            onChange={(e) => setName(e.target.value)} onKeyDown={(e) => e.key === 'Escape' && setMode('idle')} />
          <button type="submit" disabled={!name.trim()}>Name it</button>
          <button type="button" onClick={() => setMode('idle')}>Cancel</button>
        </form>
      ) : (
        <>
          {!current && (
            <button onClick={() => setMode('restore')} title="Bring the model back to this version, for everyone">
              <HistoryIcon size={13} /> Restore this version
            </button>
          )}
          <button onClick={() => setMode('name')} title="Give this version a name: shown here, restorable by it">
            <Tag size={13} /> Name this version
          </button>
        </>
      )}
      {error && <div className="error">{error}</div>}
    </div>
  )
}

/** The question before a restore: it is everyone's model. */
function Confirm({ hash, label, onDone, onCancel }: { hash: string; label: string; onDone: () => void; onCancel: () => void }) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const go = async () => {
    setBusy(true)
    setError(null)
    try {
      const r = await api.restore(hash)
      if (!r.restored) setError(r.why ?? 'nothing to restore')
      else onDone()
    } catch (e) {
      setError(String(e instanceof Error ? e.message : e))
    } finally {
      setBusy(false)
    }
  }
  return (
    <div className="version-confirm" role="alertdialog" aria-label="Restore this version">
      <div>
        Restore the model to <b>{label}</b> for everyone working on it? What came after stays in this history:
        restoring the version before this one brings it back. Undo starts over.
      </div>
      <div className="row">
        <button className="primary" disabled={busy} onClick={() => void go()}>
          {busy ? <Loader2 size={13} className="spin" /> : <HistoryIcon size={13} />} Restore
        </button>
        <button disabled={busy} onClick={onCancel}>Cancel</button>
      </div>
      {error && <div className="error">{error}</div>}
    </div>
  )
}

function linkify(line: string, diagramIds: Set<string>, onSelect: (id: string) => void, onOpenDiagram: (uid: string) => void) {
  const parts = line.split(/\[([0-9a-f]{8}-[0-9a-f-]{27}|_[\w-]{22})\]/)
  return parts.map((p, i) =>
    i % 2 === 1 ? (
      <a key={i} className="id-link" title={p} onClick={() => (diagramIds.has(p) ? onOpenDiagram(p) : onSelect(p))}>
        {diagramIds.has(p) ? <Workflow size={12} /> : <LocateFixed size={12} />}
      </a>
    ) : (
      <span key={i}>{p}</span>
    ),
  )
}
