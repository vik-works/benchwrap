// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

import { useState, type ReactNode } from 'react'
import { ChevronDown, ChevronRight } from 'lucide-react'
import type { BrowseItem, BrowseResult } from './api'
import { Icon } from './Icon'

type Props = {
  data: BrowseResult | null
  loading: boolean
  error: string | null
  onSelect: (id: string) => void
  onOpenRepresentation: (uid: string) => void
}

const COLUMNS: { key: 'referenced' | 'referencing' | 'current'; title: string; hint: string }[] = [
  { key: 'referenced', title: 'Referenced elements', hint: 'what this element points to' },
  { key: 'referencing', title: 'Referencing elements', hint: 'what points to this element' },
  { key: 'current', title: 'Related', hint: 'parent, diagrams and tables showing this element' },
]

const PREVIEW = 30

/** Capella's Semantic Browser (its own categories and queries, computed by the puppet), as stacked groups. */
export function SemanticBrowser({ data, loading, error, onSelect, onOpenRepresentation }: Props) {
  if (error) return <div className="error pad-l small">{error}</div>
  if (!data) return <div className="muted pad-l small">{loading ? 'browsing…' : ''}</div>
  const empty = COLUMNS.every((c) => data[c.key].length === 0)
  return (
    <div className={`sb${loading ? ' stale' : ''}`}>
      {empty && <div className="dim small pad-l">nothing related</div>}
      {COLUMNS.map((c) =>
        data[c.key].length === 0 ? null : (
          <div key={c.key} className="sb-col">
            <div className="sb-col-title" title={c.hint}>
              {c.title}
            </div>
            {data[c.key].map((it, i) => (
              <Item key={i} it={it} depth={0} onSelect={onSelect} onOpenRepresentation={onOpenRepresentation} />
            ))}
          </div>
        ),
      )}
    </div>
  )
}

function Item({
  it,
  depth,
  onSelect,
  onOpenRepresentation,
}: {
  it: BrowseItem
  depth: number
  onSelect: (id: string) => void
  onOpenRepresentation: (uid: string) => void
}): ReactNode {
  const [open, setOpen] = useState(true)
  const [all, setAll] = useState(false)
  if ('category' in it) {
    const shown = all ? it.items : it.items.slice(0, PREVIEW)
    return (
      <div className="sb-cat">
        <div className="row sb-cat-head" style={{ paddingLeft: 8 + depth * 14 }} onClick={() => setOpen(!open)}>
          <span className="twisty">{open ? <ChevronDown size={14} /> : <ChevronRight size={14} />}</span>
          <span className="label">{it.category}</span>
          <span className="count">{it.total}</span>
        </div>
        {open &&
          shown.map((c, i) => (
            <Item key={i} it={c} depth={depth + 1} onSelect={onSelect} onOpenRepresentation={onOpenRepresentation} />
          ))}
        {open && !all && it.items.length > PREVIEW && (
          <div className="row more" style={{ paddingLeft: 30 + depth * 14 }} onClick={() => setAll(true)}>
            show all {it.items.length}
          </div>
        )}
        {open && it.total > it.items.length && (
          <div className="dim small" style={{ paddingLeft: 30 + depth * 14 }}>
            +{it.total - it.items.length} not listed
          </div>
        )}
      </div>
    )
  }
  const rep = it.kind === 'representation'
  const clickable = it.kind === 'object' || rep
  return (
    <div
      className={`row${rep ? ' rep' : ''}${clickable ? '' : ' plain'}`}
      style={{ paddingLeft: 24 + depth * 14 }}
      title={`${it.type ?? ''} ${it.id ?? ''}`}
      onClick={() => (rep ? onOpenRepresentation(it.id!) : it.kind === 'object' ? onSelect(it.id!) : undefined)}
    >
      <Icon k={it.icon} type={it.type} rep={rep} />
      <span className="label">{it.name || <i className="muted">{it.type}</i>}</span>
    </div>
  )
}
