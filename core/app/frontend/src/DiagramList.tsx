// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

import { useMemo, useState } from 'react'
import type { DiagramInfo } from './api'
import { Icon } from './Icon'
import { PeerDots } from './Avatar'

type Props = { diagrams: DiagramInfo[]; openUid: string | null; onOpen: (uid: string) => void; marks?: Map<string, string[]> }

/** Flat list of all diagrams, grouped by representation description, with a filter. */
export function DiagramList({ diagrams, openUid, onOpen, marks }: Props) {
  const [q, setQ] = useState('')
  const groups = useMemo(() => {
    const f = q.trim().toLowerCase()
    const m = new Map<string, DiagramInfo[]>()
    for (const d of diagrams) {
      if (f && !d.name.toLowerCase().includes(f) && !(d.kind ?? '').toLowerCase().includes(f)) continue
      const k = d.kind ?? 'other'
      m.set(k, [...(m.get(k) ?? []), d])
    }
    return [...m.entries()].sort((a, b) => a[0].localeCompare(b[0]))
  }, [diagrams, q])
  return (
    <div className="tree">
      <div className="tree-filter">
        <input className="filter" placeholder="filter diagrams…" value={q} onChange={(e) => setQ(e.target.value)} />
      </div>
      {groups.map(([kind, ds]) => (
        <div key={kind}>
          <div className="group">
            {kind} <span className="count">{ds.length}</span>
          </div>
          {ds
            .sort((a, b) => a.name.localeCompare(b.name))
            .map((d) => (
              <div
                key={d.uid}
                className={`row rep${d.uid === openUid ? ' selected' : ''}`}
                style={{ paddingLeft: 14 }}
                onClick={() => onOpen(d.uid)}
              >
                <Icon k={d.icon} rep />
                <span className="label">{d.name}</span>
                <PeerDots names={marks?.get(d.uid) ?? []} />
              </div>
            ))}
        </div>
      ))}
    </div>
  )
}
