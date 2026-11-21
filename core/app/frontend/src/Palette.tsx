// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

import { useMemo, useState } from 'react'
import { ChevronDown, ChevronRight, StickyNote } from 'lucide-react'
import type { Palette as PaletteData, PaletteTool } from './api'
import { Icon } from './Icon'

type Props = {
  palette: PaletteData | null
  error: string | null
  active: string | null
  onArm: (t: PaletteTool | null) => void
}

const KIND_HINT: Record<PaletteTool['kind'], string> = {
  node: 'creates an element: click where',
  container: 'creates (or shows/hides) elements: click where',
  edge: 'creates a link: click its start, then its end',
  tool: 'runs on an element or the diagram',
  note: 'adds a free-text note: click where',
}

/** Capella's palette for the open diagram, as Sirius computed it (sections, groups, layer and tool filters). */
export function Palette({ palette, error, active, onArm }: Props) {
  const [q, setQ] = useState('')
  const [closed, setClosed] = useState<Set<string>>(() => {
    try {
      return new Set(JSON.parse(localStorage.getItem('puppet.palette.closed') ?? '[]'))
    } catch {
      return new Set()
    }
  })
  const toggle = (label: string) => {
    const n = new Set(closed)
    if (n.has(label)) n.delete(label)
    else n.add(label)
    setClosed(n)
    try {
      localStorage.setItem('puppet.palette.closed', JSON.stringify([...n]))
    } catch {
      /* private mode */
    }
  }
  const sections = useMemo(() => {
    const s = q.trim().toLowerCase()
    return (palette?.sections ?? [])
      .map((sec) => ({ ...sec, tools: s ? sec.tools.filter((t) => t.label.toLowerCase().includes(s) || (t.group ?? '').toLowerCase().includes(s)) : sec.tools }))
      .filter((sec) => sec.tools.length)
  }, [palette, q])

  return (
    <div className="palette">
      <input className="palette-search" placeholder="Find a tool…" value={q} onChange={(e) => setQ(e.target.value)} />
      {error && <div className="error small">{error}</div>}
      {!palette && !error && <div className="muted small">loading palette…</div>}
      {sections.map((sec) => {
        const open = !!q || !closed.has(sec.label)
        let lastGroup: string | null = null
        return (
          <div className="palette-section" key={sec.id}>
            <button className="palette-head" onClick={() => toggle(sec.label)}>
              <span className="caret">{open ? <ChevronDown size={14} /> : <ChevronRight size={14} />}</span> {sec.label}
              <span className="muted small"> {sec.tools.length}</span>
            </button>
            {open &&
              sec.tools.map((t) => {
                const head = t.group && t.group !== lastGroup ? t.group : null
                lastGroup = t.group
                return (
                  <div key={t.name}>
                    {head && <div className="palette-group">{head}</div>}
                    <button
                      className={'palette-tool' + (active === t.name ? ' on' : '') + (t.group ? ' grouped' : '')}
                      disabled={!t.enabled}
                      title={`${t.label}${t.doc ? `\n${t.doc}` : ''}\n(${KIND_HINT[t.kind]})`}
                      onClick={() => onArm(active === t.name ? null : t)}
                    >
                      {t.kind === 'note' ? <StickyNote size={15} /> : <Icon k={t.icon} type={null} />} <span>{t.label}</span>
                    </button>
                  </div>
                )
              })}
          </div>
        )
      })}
    </div>
  )
}
