// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

import { useTool } from './tool'
import { useEffect, useState } from 'react'
import { ArrowRight, Check, GitBranch, LocateFixed, Workflow } from 'lucide-react'
import { api, type HistoryInfo } from './api'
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
  /** a resumed instance: the commits before it started can't be undone here (a divider above the first of them) */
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
      {data.commits.map((c, i) => (
        <div key={c.hash} className="commit-wrap">
        {i === firstBefore && resumed && (
          <div className="history-resumed small dim" role="note">
            {resumedHint(resumed)} Undo covers the changes since.
          </div>
        )}
        <div className={`commit${open === c.hash ? ' open' : ''}`}>
          <div className="commit-head" onClick={() => setOpen(open === c.hash ? null : c.hash)}>
            <Avatar name={c.author} size={20} />
            <div className="commit-main">
              <div className="commit-subject">{c.subject}</div>
              <div className="dim small">
                {c.author} · {ago(c.time)} · <span className="mono">{c.hash.slice(0, 7)}</span>
                {c.stat ? ` · ${c.stat.replace(/ changed/, '').replace(/insertions?\(\+\)/, '+').replace(/deletions?\(-\)/, '−')}` : ''}
              </div>
            </div>
          </div>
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
