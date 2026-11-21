// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

import { useEffect, useState } from 'react'
import { Download, GitCompareArrows, LocateFixed, TriangleAlert, X } from 'lucide-react'
import { api, type Branch, type ImportDiff, type ImportPreview } from './api'
import { Avatar } from './Avatar'

/**
 * Work done outside the live session (desktop Capella, scripts) arrives as branches on the shared remote. Review it
 * as a 3-way comparison (computed by the puppet with Capella's diff/merge policies) and import the chosen changes
 * through the live queue: one attributed operation, committed like any other.
 */
export function Incoming({ version, onSelect }: { version: number; onSelect: (id: string) => void }) {
  const [branches, setBranches] = useState<Branch[]>([])
  const [preview, setPreview] = useState<ImportPreview | null>(null)
  const [chosen, setChosen] = useState<Set<number>>(new Set())
  const [busy, setBusy] = useState<string | null>(null)
  const [msg, setMsg] = useState<string | null>(null)

  useEffect(() => {
    api.branches().then(setBranches).catch(() => {})
  }, [version])

  const review = async (b: string) => {
    setBusy(`comparing ${b}…`)
    setMsg(null)
    try {
      const p = await api.importPreview(b)
      setPreview(p)
      setChosen(new Set(p.differences.filter((d) => !d.conflict).map((d) => d.index)))
    } catch (e) {
      setMsg(String(e))
    } finally {
      setBusy(null)
    }
  }
  const importNow = async () => {
    if (!preview) return
    setBusy('importing…')
    try {
      const r = await api.importMerge(preview.token, [...chosen])
      setMsg(`Imported ${r.chosen} change${r.chosen === 1 ? '' : 's'} from ${r.branch} in ${r.ms} ms.`)
      setPreview(null)
      api.branches().then(setBranches).catch(() => {})
    } catch (e) {
      setMsg(String(e))
    } finally {
      setBusy(null)
    }
  }

  if (!branches.length && !preview && !msg) return null
  return (
    <div className="incoming">
      <div className="incoming-title">Incoming work</div>
      {msg && <div className="small pad-l ok-msg">{msg}</div>}
      {busy && <div className="small pad-l muted">{busy}</div>}
      {!preview &&
        branches.map((b) => (
          <div key={b.branch} className="branch-row">
            <Avatar name={b.author} size={18} />
            <div className="branch-main">
              <div className="mono small">{b.branch}</div>
              <div className="dim small">
                {b.commits} commit{b.commits === 1 ? '' : 's'} · {b.author}: {b.subject}
              </div>
            </div>
            <button disabled={!!busy} onClick={() => review(b.branch)}>
              <GitCompareArrows size={13} /> Review
            </button>
          </div>
        ))}
      {preview && (
        <div className="import-review">
          <div className="small muted">
            {preview.branch} vs live (base {preview.base}) · {preview.incoming} incoming change{preview.incoming === 1 ? '' : 's'}
            {preview.liveOnly ? ` · ${preview.liveOnly} live-only (kept)` : ''} · {preview.ms} ms
          </div>
          {preview.differences.map((d) => (
            <label key={d.index} className={`diff-row${d.conflict ? ' conflict' : ''}`}>
              <input
                type="checkbox"
                checked={chosen.has(d.index)}
                onChange={(e) => {
                  const n = new Set(chosen)
                  if (e.target.checked) n.add(d.index)
                  else n.delete(d.index)
                  setChosen(n)
                }}
              />
              <span>
                {d.conflict && <b className="error"><TriangleAlert size={12} /> conflict · </b>}
                {describe(d)}{' '}
                <a className="id-link" onClick={(e) => (e.preventDefault(), onSelect(d.id))} title={d.id}>
                  <LocateFixed size={12} />
                </a>
              </span>
            </label>
          ))}
          <div className="notice-actions">
            <button disabled={!!busy || !chosen.size} onClick={importNow}>
              <Download size={13} /> Import {chosen.size} selected
            </button>
            <button onClick={() => setPreview(null)}><X size={13} /> Cancel</button>
          </div>
        </div>
      )}
    </div>
  )
}

function describe(d: ImportDiff): string {
  const q = (v: string | null | undefined) => (v ? `“${v}”` : '∅')
  switch (d.op) {
    case 'set':
      return d.feature === 'name' ? `Rename ${d.type} ${q(d.name)} → ${q(d.value)}` : `Set ${d.feature} of ${d.type} ${q(d.name)} to ${q(d.value)}`
    case 'add':
      return `Add ${d.type} ${q(d.name)} to ${q(d.parent)}`
    case 'remove':
      return `Remove ${d.type} ${q(d.name)} from ${q(d.parent)}`
    case 'addValue':
      return `Add ${q(d.value)} to ${d.feature} of ${q(d.name)}`
    case 'removeValue':
      return `Remove ${q(d.value)} from ${d.feature} of ${q(d.name)}`
    default:
      return `${d.op} ${d.feature ?? ''} of ${q(d.name)}`
  }
}
