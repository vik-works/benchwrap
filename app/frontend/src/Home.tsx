// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

import { useEffect, useMemo, useState } from 'react'
import { ChevronDown, ChevronRight, Clock, Info, Lock, Plus, Search, Table2, Workflow, X } from 'lucide-react'
import { api, type DiagramInfo, type HomeActivity, type HomeData, type HomeRep, type Peer } from './api'
import { Avatar } from './Avatar'
import { DiagramList } from './DiagramList'

type Props = {
  diagrams: DiagramInfo[]
  peers: Peer[]
  onOpen: (uid: string) => void
  /** a representation was created: refresh lists, open it */
  onCreated: (uid: string, name: string) => void
  onMessage: (msg: string) => void
  version: number
}

const RECENT = 'puppet.recentDiagrams'
export function rememberRecent(uid: string) {
  try {
    const r: string[] = JSON.parse(localStorage.getItem(RECENT) ?? '[]')
    localStorage.setItem(RECENT, JSON.stringify([uid, ...r.filter((u) => u !== uid)].slice(0, 8)))
  } catch {
    /* private mode */
  }
}
function recent(): string[] {
  try {
    return JSON.parse(localStorage.getItem(RECENT) ?? '[]')
  } catch {
    return []
  }
}

type Picking = { activity: HomeActivity; kind: string; what: string; candidates: { id: string; name: string | null; type: string; path: string }[] }

/**
 * Capella's home screen (the Activity Explorer) as an index: one page per ARCADIA layer, Capella's method steps in
 * Capella's order and wording, and under each "new diagram" activity the diagrams of that kind that exist.
 */
export function Home({ diagrams, peers, onOpen, onCreated, onMessage, version }: Props) {
  const [data, setData] = useState<HomeData | null>(null)
  const [err, setErr] = useState<string | null>(null)
  const [layer, setLayer] = useState<string>(() => localStorage.getItem('puppet.home.layer') ?? 'SystemAnalysis')
  const [q, setQ] = useState('')
  const [about, setAbout] = useState<Set<string>>(new Set())
  const [busy, setBusy] = useState<string | null>(null)
  const [picking, setPicking] = useState<Picking | null>(null)

  useEffect(() => {
    let cancelled = false
    api
      .home()
      .then((d) => {
        if (cancelled) return
        // an activity with no representation behind it is an action (desktop only)
        for (const p of d.pages) for (const sec of p.sections) for (const a of sec.activities) if (a.kind === 'new' && !a.representations?.length) a.kind = 'action'
        setData(d)
        setErr(null)
      })
      .catch((e) => !cancelled && setErr(String(e)))
    return () => {
      cancelled = true
    }
  }, [version, diagrams.length])

  const pick = (l: string) => {
    setLayer(l)
    try {
      localStorage.setItem('puppet.home.layer', l)
    } catch {
      /* private mode */
    }
  }

  const byUid = useMemo(() => new Map(diagrams.map((d) => [d.uid, d])), [diagrams])
  const recents = recent().map((u) => byUid.get(u)).filter((d): d is DiagramInfo => !!d).slice(0, 6)
  const busyPeers = peers.filter((p) => p.diagram && byUid.has(p.diagram))
  const page = data?.pages.find((p) => p.layer === layer) ?? data?.pages[0]
  const s = q.trim().toLowerCase()
  const match = (r: HomeRep) => !s || r.name.toLowerCase().includes(s)

  const create = async (a: HomeActivity, target?: string) => {
    setBusy(a.id)
    try {
      const r = await api.createFromActivity(a.id, target)
      if ('needsTarget' in r) {
        if (!r.candidates.length) onMessage(`nothing in this layer can hold a “${r.kind}” yet`)
        else setPicking({ activity: a, kind: r.kind, what: r.what ?? 'owner', candidates: r.candidates })
        return
      }
      setPicking(null)
      onCreated(r.uid, r.name)
    } catch (e) {
      onMessage(String(e))
    } finally {
      setBusy(null)
    }
  }

  if (err)
    return (
      <div className="home">
        <div className="home-page fallback">
          <p className="muted small">{/404/.test(err) ? 'Home needs the updated puppet and backend; here is the plain diagram list meanwhile.' : err}</p>
          <DiagramList diagrams={diagrams} openUid={null} onOpen={onOpen} marks={new Map()} />
        </div>
      </div>
    )
  if (!data || !page) return <div className="home"><div className="muted">reading Capella’s activity explorer…</div></div>

  return (
    <div className="home">
      <div className="home-top">
        {(recents.length > 0 || busyPeers.length > 0) && (
          <div className="home-strip">
            {recents.length > 0 && (
              <div className="home-recent">
                <span className="muted small"><Clock size={13} /> Recent</span>
                {recents.map((d) => (
                  <button key={d.uid} className="rep-chip" onClick={() => onOpen(d.uid)} title={d.kind ?? ''}>
                    {d.name}
                  </button>
                ))}
              </div>
            )}
            {busyPeers.length > 0 && (
              <div className="home-recent">
                <span className="muted small">Working now</span>
                {busyPeers.map((p) => (
                  <button key={p.client} className="rep-chip peer" onClick={() => onOpen(p.diagram!)}>
                    <Avatar name={p.user} /> {byUid.get(p.diagram!)?.name}
                  </button>
                ))}
              </div>
            )}
          </div>
        )}
        <div className="home-layers">
          {data.pages.map((p) => (
            <button key={p.id} className={p.layer === page.layer ? 'on' : ''} onClick={() => pick(p.layer)} title={p.doc ?? ''}>
              <b>{p.short}</b> <span>{p.label}</span>
              <span className="count">{countPage(p.sections)}</span>
            </button>
          ))}
          <span className="spacer" />
          <label className="home-search">
            <Search size={13} />
            <input placeholder="filter diagrams…" value={q} onChange={(e) => setQ(e.target.value)} />
          </label>
        </div>
      </div>

      <div className="home-page">
        {page.doc && <p className="home-doc">{page.doc}</p>}
        {page.sections.map((sec, i) => {
          const open = about.has(sec.id)
          return (
            <section key={sec.id} className="home-section">
              <h3>
                <span className="step">{i + 1}</span> {sec.label}
                {sec.doc && (
                  <button className="plain about" onClick={() => setAbout((a) => toggle(a, sec.id))} title="What this step is about (Capella)">
                    <Info size={13} /> {open ? <ChevronDown size={12} /> : <ChevronRight size={12} />}
                  </button>
                )}
              </h3>
              {open && sec.doc && <p className="home-doc">{sec.doc}</p>}
              {sec.activities.map((a) => {
                const { abbr, label } = splitLabel(a.label)
                const existing = (a.existing ?? []).filter(match)
                const table = a.kind === 'new' && a.existing?.length ? a.existing.every((r) => !r.diagram) : /matrix/i.test(a.label) // icon only: tables open in the browser too
                return (
                  <div key={a.id + i} className={'home-activity' + (a.kind === 'action' ? ' desktop' : '')}>
                    <div className="act-head">
                      {abbr ? <span className="abbr">{abbr}</span> : <span className="abbr none">{table ? <Table2 size={12} /> : a.kind === 'action' ? '⚙' : <Workflow size={12} />}</span>}
                      <span className="act-label" title={a.doc ?? a.label}>{label}</span>
                      {a.kind === 'new' && (
                        <button className="plain new" disabled={busy === a.id} onClick={() => create(a)} title={`New ${a.representations?.join(' / ')} (Capella picks the owner, or asks)`}>
                          <Plus size={13} /> {busy === a.id ? 'creating…' : 'New'}
                        </button>
                      )}
                      {a.kind === 'action' && (
                        <span className="desktop-only" title="Runs in Capella desktop; not available in the browser yet">
                          <Lock size={11} /> desktop
                        </span>
                      )}
                    </div>
                    {existing.length > 0 && (
                      <div className="reps">
                        {existing.map((r) => (
                          <button key={r.uid} className={'rep-chip' + (r.diagram ? '' : ' table')} onClick={() => onOpen(r.uid)} title={`${r.kind}${r.target ? ` on ${r.target}` : ''}${r.diagram ? '' : ' (table)'}`}>
                            {r.name}
                            {peers.some((p) => p.diagram === r.uid) && <span className="peer-dot" />}
                          </button>
                        ))}
                      </div>
                    )}
                  </div>
                )
              })}
            </section>
          )
        })}
        {(data.other[page.layer] ?? []).filter(match).length > 0 && (
          <section className="home-section">
            <h3><span className="step">·</span> Other diagrams in this layer</h3>
            <div className="reps">
              {data.other[page.layer].filter(match).map((r) => (
                <button key={r.uid} className={'rep-chip' + (r.diagram ? '' : ' table')} onClick={() => onOpen(r.uid)} title={r.kind ?? ''}>
                  {r.name}
                </button>
              ))}
            </div>
          </section>
        )}
        {(data.other['null'] ?? []).length > 0 && (
          <section className="home-section">
            <h3><span className="step">·</span> Outside the layers</h3>
            <div className="reps">
              {data.other['null'].filter(match).map((r) => (
                <button key={r.uid} className="rep-chip" onClick={() => onOpen(r.uid)} title={r.kind ?? ''}>
                  {r.name}
                </button>
              ))}
            </div>
          </section>
        )}
      </div>

      {picking && <TargetPicker p={picking} busy={busy === picking.activity.id} onCancel={() => setPicking(null)} onPick={(id) => create(picking.activity, id)} />}
    </div>
  )
}

function TargetPicker({ p, busy, onCancel, onPick }: { p: Picking; busy: boolean; onCancel: () => void; onPick: (id: string) => void }) {
  const [q, setQ] = useState('')
  const s = q.trim().toLowerCase()
  const list = p.candidates.filter((c) => !s || `${c.name} ${c.path} ${c.type}`.toLowerCase().includes(s))
  return (
    <div className="modal-back" onMouseDown={onCancel}>
      <div className="modal picker" onMouseDown={(e) => e.stopPropagation()}>
        <h3>New {p.kind}: {p.what === 'capability' ? 'in which capability?' : 'on which element?'}</h3>
        <p className="muted small">
          {p.what === 'capability'
            ? 'As on the desktop: Capella creates a new scenario in the capability you pick, with this diagram on it.'
            : 'Capella asks this on the desktop too. Pick the element the diagram belongs to.'}
        </p>
        <input autoFocus placeholder="filter…" value={q} onChange={(e) => setQ(e.target.value)} />
        <div className="picker-list">
          {list.map((c) => (
            <button key={c.id} disabled={busy} onClick={() => onPick(c.id)}>
              <b>{c.name || c.type}</b> <span className="muted small">{c.type}</span>
              {c.path && <div className="muted small">{c.path}</div>}
            </button>
          ))}
          {list.length === 0 && <div className="muted small">no match</div>}
        </div>
        <div className="row-buttons">
          <button onClick={onCancel}><X size={13} /> Cancel</button>
        </div>
      </div>
    </div>
  )
}

function splitLabel(l: string): { abbr: string | null; label: string } {
  const m = /^\[([^\]]+)\]\s*(.*)$/.exec(l)
  const rest = (m ? m[2] : l).replace(/^Create (a |an )?(new )?/i, '')
  return { abbr: m ? m[1] : null, label: rest.charAt(0).toUpperCase() + rest.slice(1) }
}

function countPage(sections: HomeData['pages'][number]['sections']) {
  const seen = new Set<string>()
  for (const s of sections) for (const a of s.activities) for (const r of a.existing ?? []) seen.add(r.uid)
  return seen.size
}

function toggle(s: Set<string>, k: string) {
  const n = new Set(s)
  if (n.has(k)) n.delete(k)
  else n.add(k)
  return n
}
