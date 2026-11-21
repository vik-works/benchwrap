// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

import { useEffect, useMemo, useRef, useState } from 'react'
import { ChevronDown, ChevronRight, Maximize2, Minus, Plus, Search } from 'lucide-react'
import { api, type TableData } from './api'

type Props = {
  uid: string
  version: number
  selectedId: string | null
  editable: boolean
  /** select an element (line / column / cell target) in properties and the tree */
  onSelect: (semanticId: string) => void
  /** an edit went through (or failed): status line; the table re-reads */
  onChanged: (msg: string) => void
  /** the model elements the table shows (lines, columns, cell links): others' changes to them re-read it */
  onLoaded?: (ids: Set<string>) => void
}

/**
 * A Sirius table: Capella's matrices (cross tables) and edition tables. Lines keep their tree, columns their headers;
 * a matrix cell toggles through Capella's own cell tools ("X" creates the trace, clearing removes it).
 */
export function TableView({ uid, version, selectedId, editable, onSelect, onChanged, onLoaded }: Props) {
  const [t, setT] = useState<TableData | null>(null)
  const [err, setErr] = useState<string | null>(null)
  const [closed, setClosed] = useState<Set<string>>(new Set())
  const [q, setQ] = useState('')
  const [busy, setBusy] = useState<string | null>(null)
  const [onlyFilled, setOnlyFilled] = useState(false)
  const [hover, setHover] = useState<{ line: number; col: number } | null>(null)
  const [zoom, setZoomState] = useState<number>(() => {
    try {
      const z = Number(localStorage.getItem('puppet.tableZoom'))
      return z >= ZMIN && z <= ZMAX ? z : 1.2
    } catch {
      return 1.2
    }
  })
  const scroller = useRef<HTMLDivElement>(null)
  const tableEl = useRef<HTMLTableElement>(null)
  const zoomRef = useRef(zoom)
  zoomRef.current = zoom

  /** zoom about a point of the scroll area (default: its top-left), keeping that point of the table in place */
  const setZoom = (next: number, at?: { x: number; y: number }) => {
    const z0 = zoomRef.current
    const z = Math.round(Math.min(ZMAX, Math.max(ZMIN, next)) * 100) / 100
    if (z === z0) return
    const sc = scroller.current
    if (sc) {
      const p = at ?? { x: 0, y: 0 }
      const f = z / z0
      const left = (sc.scrollLeft + p.x) * f - p.x
      const top = (sc.scrollTop + p.y) * f - p.y
      requestAnimationFrame(() => sc.scrollTo(left, top))
    }
    zoomRef.current = z
    setZoomState(z)
    try {
      localStorage.setItem('puppet.tableZoom', String(z))
    } catch {
      /* per-viewer convenience only */
    }
  }
  const fit = () => {
    const sc = scroller.current
    const tb = tableEl.current
    if (!sc || !tb) return
    const r = tb.getBoundingClientRect()
    const w = r.width / zoomRef.current
    const h = r.height / zoomRef.current
    setZoom(Math.min((sc.clientWidth - 4) / w, (sc.clientHeight - 4) / h))
  }

  // Ctrl/⌘ + wheel zooms (plain wheel scrolls, as in a spreadsheet); needs a non-passive listener to stop browser zoom
  useEffect(() => {
    const sc = scroller.current
    if (!sc) return
    const onWheel = (e: WheelEvent) => {
      if (!e.ctrlKey && !e.metaKey) return
      e.preventDefault()
      const r = sc.getBoundingClientRect()
      setZoom(zoomRef.current * Math.exp(-e.deltaY * 0.002), { x: e.clientX - r.left, y: e.clientY - r.top })
    }
    sc.addEventListener('wheel', onWheel, { passive: false })
    return () => sc.removeEventListener('wheel', onWheel)
  })

  // drag anywhere to pan; a press that doesn't move stays a click (toggles a cell, selects a header)
  const pan = useRef<{ x: number; y: number; l: number; t: number; moved: boolean; id: number } | null>(null)
  const onPointerDown = (e: React.PointerEvent) => {
    if ((e.button !== 0 && e.button !== 1) || (e.target as HTMLElement).closest('button, input')) return
    const sc = scroller.current!
    pan.current = { x: e.clientX, y: e.clientY, l: sc.scrollLeft, t: sc.scrollTop, moved: false, id: e.pointerId }
    if (e.button === 1) e.preventDefault()
  }
  const onPointerMove = (e: React.PointerEvent) => {
    const g = pan.current
    if (!g) return
    const dx = e.clientX - g.x
    const dy = e.clientY - g.y
    if (!g.moved && Math.hypot(dx, dy) < 5) return
    if (!g.moved) {
      g.moved = true
      scroller.current!.setPointerCapture(g.id)
      scroller.current!.classList.add('panning')
    }
    scroller.current!.scrollTo(g.l - dx, g.t - dy)
  }
  const endPan = () => {
    const g = pan.current
    if (g?.moved) {
      scroller.current?.classList.remove('panning')
      // swallow the click that ends a drag
      const stop = (ev: MouseEvent) => {
        ev.stopPropagation()
        ev.preventDefault()
      }
      window.addEventListener('click', stop, { capture: true, once: true })
      setTimeout(() => window.removeEventListener('click', stop, { capture: true }), 0)
    }
    pan.current = null
  }

  useEffect(() => {
    let cancelled = false
    api
      .table(uid)
      .then((r) => {
        if (cancelled) return
        setT(r)
        setErr(null)
        const ids = new Set<string>()
        for (const c of r.columns) if (c.targetId) ids.add(c.targetId)
        for (const l of r.lines) {
          if (l.targetId) ids.add(l.targetId)
          for (const c of l.cells) if (c?.targetId) ids.add(c.targetId)
        }
        onLoaded?.(ids)
      })
      .catch((e) => !cancelled && setErr(String(e)))
    return () => {
      cancelled = true
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [uid, version])

  const rows = useMemo(() => {
    if (!t) return []
    const s = q.trim().toLowerCase()
    const hidden = new Set<string>()
    const out: { i: number; line: TableData['lines'][number] }[] = []
    t.lines.forEach((l, i) => {
      if (l.parent && (hidden.has(l.parent) || closed.has(l.parent))) {
        hidden.add(l.uid)
        return
      }
      if (s && !l.label.toLowerCase().includes(s) && !l.children) return
      if (onlyFilled && !l.children && !l.cells.some((c) => c?.label)) return
      out.push({ i, line: l })
    })
    return out
  }, [t, closed, q, onlyFilled])

  if (err) return <div className="table-view"><div className="error">{err}</div></div>
  if (!t) return <div className="table-view"><div className="muted">reading the table…</div></div>

  const cross = t.kind === 'cross'
  const h = t.hint
  const rowsAre = h?.lines ?? (h?.lineTypes.length ? h.lineTypes.join(', ') : null)
  const colsAre = h?.columns ?? (h?.columnTypes.length ? h.columnTypes.join(', ') : null)
  const mark = h?.marks.length
    ? h.marks.map((m) => `X = ${/^[AEIOU]/.test(m.what) ? 'an' : 'a'} ${m.what}${m.direction ? ` (${m.direction.replace('line', 'row')})` : ''}`).join(' · ')
    : null
  const filled = t.lines.reduce((n, l) => n + l.cells.filter((c) => c?.label).length, 0)

  const toggle = async (lineIdx: number, colIdx: number) => {
    const line = t.lines[lineIdx]
    const col = t.columns[colIdx]
    const cell = line.cells[colIdx]
    if (!editable || !cell?.edit || busy) return // one edit at a time: a second click would be computed from the old state
    const on = !cell.label
    const key = `${line.uid}|${col.uid}`
    setBusy(key)
    try {
      const r = await api.tableCell(uid, { line: line.uid, column: col.uid, value: on ? 'X' : '' })
      onChanged(r.executed ? `${on ? 'linked' : 'unlinked'} “${line.label}” × “${col.label}”` : 'Capella did not accept that cell edit')
    } catch (e) {
      onChanged(`cell edit failed: ${String(e).replace(/^Error: /, '')}`)
    } finally {
      setBusy(null)
    }
  }

  return (
    <div className="table-view">
      <div className="table-bar">
        <span className="muted small table-stats" title={`${t.lines.length} lines × ${t.columns.length} columns`}>
          {cross ? 'Matrix' : 'Table'} {t.lines.length} × {t.columns.length}{cross ? ` · ${filled} marked` : ''}
        </span>
        {mark && <span className="table-mark small" title={h?.doc ?? undefined}>{mark}</span>}
        <span className="spacer" />
        {cross && (
          <label className="small"><input type="checkbox" checked={onlyFilled} onChange={(e) => setOnlyFilled(e.target.checked)} /> only lines with marks</label>
        )}
        <span className="table-zoom">
          <button className="plain" onClick={() => setZoom(zoom / 1.15)} title="Zoom out (Ctrl+wheel)"><Minus size={13} /></button>
          <button className="plain pct" onClick={() => setZoom(1)} title="Back to 100%">{Math.round(zoom * 100)}%</button>
          <button className="plain" onClick={() => setZoom(zoom * 1.15)} title="Zoom in (Ctrl+wheel)"><Plus size={13} /></button>
          <button className="plain" onClick={fit} title="Fit the table to the view"><Maximize2 size={12} /></button>
        </span>
        <label className="home-search">
          <Search size={13} />
          <input placeholder="filter lines…" value={q} onChange={(e) => setQ(e.target.value)} />
        </label>
      </div>
      <div
        className="table-scroll"
        ref={scroller}
        onPointerDown={onPointerDown}
        onPointerMove={onPointerMove}
        onPointerUp={endPan}
        onPointerCancel={endPan}
        title={`Drag to pan · Ctrl+wheel to zoom${cross && editable && t.editableCells > 0 ? ' · click a cell to toggle it' : ''}`}
      >
        <table ref={tableEl} className={'sirius-table' + (cross ? ' cross' : '')} style={{ zoom }}>
          <thead>
            <tr>
              <th className="corner" style={{ minWidth: Math.max(200, Math.min(t.headerWidth || 260, 420)) }} title={h?.doc ?? h?.title}>
                {(rowsAre || colsAre) && (
                  <div className="corner-hint">
                    {colsAre && <span className="cols" title={h?.columnTypes.join(', ')}>{colsAre} →</span>}
                    {rowsAre && <span className="rows" title={h?.lineTypes.join(', ')}>↓ {rowsAre}</span>}
                  </div>
                )}
              </th>
              {t.columns.map((c, ci) => (
                <th
                  key={c.uid}
                  className={(cross ? 'vert' : '') + (hover?.col === ci ? ' hl' : '') + (c.targetId && c.targetId === selectedId ? ' sel' : '')}
                  style={!cross ? { minWidth: Math.min(Math.max(c.width || 80, 60), 320), background: c.bg ?? undefined } : undefined}
                  onClick={() => c.targetId && onSelect(c.targetId)}
                  title={c.type ? `${c.label} · ${words(c.type)}` : c.label}
                >
                  {cross ? <span>{c.label}</span> : c.label}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {rows.map(({ i, line }) => (
              <tr key={line.uid} className={(hover?.line === i ? 'hl' : '') + (line.targetId && line.targetId === selectedId ? ' sel' : '')}>
                <th
                  className="line-head"
                  style={{ paddingLeft: 8 + 14 * line.depth, background: line.bg ?? undefined }}
                  onClick={() => line.targetId && onSelect(line.targetId)}
                  title={line.type ? `${line.label} · ${words(line.type)}` : line.label}
                >
                  {line.children ? (
                    <button
                      className="plain caret"
                      onClick={(e) => {
                        e.stopPropagation()
                        setClosed((s) => {
                          const n = new Set(s)
                          if (n.has(line.uid)) n.delete(line.uid)
                          else n.add(line.uid)
                          return n
                        })
                      }}
                    >
                      {closed.has(line.uid) ? <ChevronRight size={13} /> : <ChevronDown size={13} />}
                    </button>
                  ) : (
                    <span className="caret" />
                  )}
                  {line.label}
                </th>
                {line.cells.map((c, ci) => {
                  const key = `${line.uid}|${t.columns[ci].uid}`
                  const sel = !!c?.targetId && c.targetId === selectedId
                  return (
                    <td
                      key={ci}
                      className={(c?.edit && editable ? 'editable' : '') + (busy === key ? ' busy' : '') + (sel ? ' sel' : '') + (hover?.col === ci ? ' hl' : '')}
                      style={{ background: c?.bg ?? undefined, color: c?.fg ?? undefined }}
                      onMouseEnter={() => cross && setHover({ line: i, col: ci })}
                      onMouseLeave={() => cross && setHover(null)}
                      onClick={() => (cross ? toggle(i, ci) : c?.targetId && onSelect(c.targetId))}
                      onContextMenu={(e) => {
                        if (c?.targetId) {
                          e.preventDefault()
                          onSelect(c.targetId)
                        }
                      }}
                      title={cross ? `${line.label} × ${t.columns[ci].label}${c?.edit && editable ? (c.label ? ' · click to remove' : ' · click to add') : ''}${c?.targetId ? ' · right-click: select the link' : ''}` : (c?.label ?? '')}
                    >
                      {busy === key ? '…' : c?.label}
                    </td>
                  )
                })}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  )
}

const ZMIN = 0.4
const ZMAX = 3

/** "SystemComponent" → "System Component" */
const words = (eClass: string) => eClass.replace(/([a-z])([A-Z])/g, '$1 $2')
