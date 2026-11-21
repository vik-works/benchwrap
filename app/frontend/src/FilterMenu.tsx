// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

import { useEffect, useMemo, useRef, useState } from 'react'
import { Eye, ListFilter, RotateCcw } from 'lucide-react'
import type { TreeFilter } from './api'

type Props = {
  filters: TreeFilter[]
  active: Set<string>
  onChange: (active: Set<string>) => void
}

/** Capella Project Explorer filters ("checked = hidden"), as a popover next to the tree tabs. */
export function FilterMenu({ filters, active, onChange }: Props) {
  const [open, setOpen] = useState(false)
  const [q, setQ] = useState('')
  const box = useRef<HTMLDivElement>(null)

  useEffect(() => {
    if (!open) return
    const close = (e: MouseEvent) => {
      if (box.current && !box.current.contains(e.target as Node)) setOpen(false)
    }
    window.addEventListener('mousedown', close)
    return () => window.removeEventListener('mousedown', close)
  }, [open])

  const shown = useMemo(() => {
    const f = q.trim().toLowerCase()
    return filters.filter((x) => !f || x.name.toLowerCase().includes(f) || (x.description ?? '').toLowerCase().includes(f))
  }, [filters, q])
  const defaults = useMemo(() => new Set(filters.filter((f) => f.activeByDefault).map((f) => f.id)), [filters])
  const isDefault = active.size === defaults.size && [...active].every((id) => defaults.has(id))

  return (
    <div className="filter-menu" ref={box}>
      <button
        className={`filter-btn${isDefault ? '' : ' changed'}`}
        onClick={() => setOpen(!open)}
        title="Project Explorer filters (what the tree hides)"
      >
        <ListFilter size={14} /> {active.size}
      </button>
      {open && (
        <div className="filter-pop">
          <div className="filter-pop-head">
            <b>Hide in tree</b>
            <span className="dim small">Capella Project Explorer filters</span>
          </div>
          <input className="filter" autoFocus placeholder="filter…" value={q} onChange={(e) => setQ(e.target.value)} />
          <div className="filter-actions">
            <button onClick={() => onChange(new Set(defaults))} disabled={isDefault}>
              <RotateCcw size={13} /> Capella defaults
            </button>
            <button onClick={() => onChange(new Set())} disabled={active.size === 0}>
              <Eye size={13} /> Show everything
            </button>
          </div>
          <div className="filter-list">
            {shown.map((f) => (
              <label key={f.id} title={f.description ?? ''} className={f.activeByDefault !== active.has(f.id) ? 'changed' : ''}>
                <input
                  type="checkbox"
                  checked={active.has(f.id)}
                  onChange={(e) => {
                    const n = new Set(active)
                    if (e.target.checked) n.add(f.id)
                    else n.delete(f.id)
                    onChange(n)
                  }}
                />
                <span>{f.name}</span>
              </label>
            ))}
          </div>
        </div>
      )}
    </div>
  )
}
