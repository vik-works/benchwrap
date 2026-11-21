import { useEffect, useMemo, useState } from 'react'
import { ChevronDown, ChevronRight, Search } from 'lucide-react'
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
}

/**
 * A Sirius table: Capella's matrices (cross tables) and edition tables. Lines keep their tree, columns their headers;
 * a matrix cell toggles through Capella's own cell tools ("X" creates the trace, clearing removes it).
 */
export function TableView({ uid, version, selectedId, editable, onSelect, onChanged }: Props) {
  const [t, setT] = useState<TableData | null>(null)
  const [err, setErr] = useState<string | null>(null)
  const [closed, setClosed] = useState<Set<string>>(new Set())
  const [q, setQ] = useState('')
  const [busy, setBusy] = useState<string | null>(null)
  const [onlyFilled, setOnlyFilled] = useState(false)
  const [hover, setHover] = useState<{ line: number; col: number } | null>(null)

  useEffect(() => {
    let cancelled = false
    api
      .table(uid)
      .then((r) => !cancelled && (setT(r), setErr(null)))
      .catch((e) => !cancelled && setErr(String(e)))
    return () => {
      cancelled = true
    }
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
    if (!editable || !cell?.edit) return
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
        <span className="muted small">
          {cross ? 'Matrix' : 'Table'} · {t.lines.length} lines × {t.columns.length} columns{cross ? ` · ${filled} marked` : ''}
          {cross && editable && t.editableCells > 0 ? ' · click a cell to toggle' : ''}
        </span>
        {mark && <span className="table-mark small" title={h?.doc ?? undefined}>{mark}</span>}
        <span className="spacer" />
        {cross && (
          <label className="small"><input type="checkbox" checked={onlyFilled} onChange={(e) => setOnlyFilled(e.target.checked)} /> only lines with marks</label>
        )}
        <label className="home-search">
          <Search size={13} />
          <input placeholder="filter lines…" value={q} onChange={(e) => setQ(e.target.value)} />
        </label>
      </div>
      <div className="table-scroll">
        <table className={'sirius-table' + (cross ? ' cross' : '')}>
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

/** "SystemComponent" → "System Component" */
const words = (eClass: string) => eClass.replace(/([a-z])([A-Z])/g, '$1 $2')
