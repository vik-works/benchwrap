// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

import { useTool } from './tool'
import { useState } from 'react'
import { ChevronDown, Plus } from 'lucide-react'
import { api, type DiagramKind } from './api'

/** "New diagram" on a model element: the representation kinds Sirius/Capella allow there, created by the puppet. */
export function NewDiagram({ id, onCreated }: { id: string; onCreated: (uid: string, name: string) => void }) {
  const tool = useTool()
  const [kinds, setKinds] = useState<DiagramKind[] | null>(null)
  const [open, setOpen] = useState(false)
  const [busy, setBusy] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const toggle = () => {
    setOpen(!open)
    if (!kinds) api.kinds(id).then((r) => setKinds(r.kinds.filter((k) => k.diagram))).catch((e) => setError(String(e)))
  }
  return (
    <div className="new-diagram">
      <button className="plain small" onClick={toggle}>
        {open ? <ChevronDown size={13} /> : <Plus size={13} />} New diagram…
      </button>
      {open && (
        <div className="kinds">
          {!kinds && !error && <div className="muted small">asking {tool.name}…</div>}
          {kinds && !kinds.length && <div className="muted small">no diagram kind can be created on this element</div>}
          {error && <div className="error small">{error}</div>}
          {kinds?.map((k) => (
            <button
              key={k.name}
              className="kind"
              disabled={!!busy}
              onClick={async () => {
                setBusy(k.name)
                setError(null)
                try {
                  const r = await api.createDiagram(id, k.name)
                  setOpen(false)
                  onCreated(r.uid, r.name)
                } catch (e) {
                  setError(String(e))
                } finally {
                  setBusy(null)
                }
              }}
            >
              {busy === k.name ? 'creating…' : k.label}
            </button>
          ))}
        </div>
      )}
    </div>
  )
}
