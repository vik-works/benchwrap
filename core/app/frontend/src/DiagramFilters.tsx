// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

import { useEffect, useRef, useState } from 'react'
import { Filter, Layers } from 'lucide-react'
import { api, type DiagramFilterState } from './api'

type Props = {
  uid: string
  version: number
  disabled?: boolean
  /** a toggle went through (or failed): status message; the diagram re-renders */
  onChanged: (msg: string) => void
}

/**
 * The diagram's own filters and optional layers (the editor's tab bar menus): "Hide Functional Exchanges", "Hide Ports",
 * … Each toggle is one undoable step on the diagram; filtered elements are hidden, not deleted.
 */
export function DiagramFilters({ uid, version, disabled, onChanged }: Props) {
  const [st, setSt] = useState<DiagramFilterState | null>(null)
  const [open, setOpen] = useState(false)
  const [busy, setBusy] = useState<string | null>(null)
  const [at, setAt] = useState<{ left: number; top: number } | null>(null)
  const btn = useRef<HTMLButtonElement>(null)
  const pop = useRef<HTMLDivElement>(null)

  useEffect(() => {
    let cancelled = false
    api
      .filters(uid)
      .then((r) => !cancelled && setSt(r))
      .catch(() => !cancelled && setSt(null))
    return () => {
      cancelled = true
    }
  }, [uid, version])

  useEffect(() => {
    if (!open) return
    const close = (e: MouseEvent) => {
      const t = e.target as Node
      if (!pop.current?.contains(t) && !btn.current?.contains(t)) setOpen(false)
    }
    const esc = (e: KeyboardEvent) => e.key === 'Escape' && setOpen(false)
    window.addEventListener('mousedown', close)
    window.addEventListener('keydown', esc)
    return () => {
      window.removeEventListener('mousedown', close)
      window.removeEventListener('keydown', esc)
    }
  }, [open])

  if (!st || (st.filters.length === 0 && st.layers.length === 0)) return null
  const nOn = st.filters.filter((f) => f.active).length + st.layers.filter((l) => l.active).length

  const toggle = async (kind: 'filter' | 'layer', name: string, label: string, on: boolean) => {
    setBusy(name)
    try {
      await api.setFilter(uid, { kind, name, on })
      setSt((s) => s && { filters: s.filters.map((f) => (kind === 'filter' && f.name === name ? { ...f, active: on } : f)), layers: s.layers.map((l) => (kind === 'layer' && l.name === name ? { ...l, active: on } : l)) })
      onChanged(`${on ? 'turned on' : 'turned off'} ${kind} “${label}”`)
    } catch (e) {
      onChanged(`filter failed: ${String(e).replace(/^Error: /, '')}`)
    } finally {
      setBusy(null)
    }
  }

  return (
    <>
      <button
        ref={btn}
        className={nOn ? 'on-soft' : ''}
        onMouseDown={(e) => e.stopPropagation()}
        onMouseUp={(e) => e.stopPropagation()}
        onClick={() => {
          const r = btn.current?.getBoundingClientRect()
          if (r) setAt({ left: r.left, top: r.bottom + 4 })
          setOpen(!open)
        }}
        title="What this diagram shows: Capella's filters and optional layers"
      >
        <Filter size={14} /> {nOn > 0 ? nOn : ''}
      </button>
      {open && at && (
        <div className="dfilter-pop" ref={pop} style={{ left: at.left, top: at.top }} onMouseDown={(e) => e.stopPropagation()} onMouseUp={(e) => e.stopPropagation()}>
          {st.filters.length > 0 && (
            <>
              <div className="dfilter-head"><Filter size={13} /> Filters <span className="muted small">checked = applied</span></div>
              {st.filters.map((f) => (
                <label key={f.name} className={busy === f.name ? 'busy' : ''}>
                  <input type="checkbox" checked={f.active} disabled={disabled || !!busy} onChange={(e) => toggle('filter', f.name, f.label, e.target.checked)} />
                  {f.label}
                </label>
              ))}
            </>
          )}
          {st.layers.length > 0 && (
            <>
              <div className="dfilter-head"><Layers size={13} /> Layers</div>
              {st.layers.map((l) => (
                <label key={l.name} className={busy === l.name ? 'busy' : ''}>
                  <input type="checkbox" checked={l.active} disabled={disabled || !!busy} onChange={(e) => toggle('layer', l.name, l.label, e.target.checked)} />
                  {l.label}
                </label>
              ))}
            </>
          )}
        </div>
      )}
    </>
  )
}
