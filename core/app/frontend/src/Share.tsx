// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

import { useEffect, useRef, useState } from 'react'
import { Check, Copy, Megaphone } from 'lucide-react'
import { api, type ShareState } from './api'
import { lobbyRoot, modelId } from './base'

/** The link that joins this session (the lobby's /m/<id>/): what others open to work in the same model. */
const sessionLink = (): string => new URL(`${lobbyRoot}m/${encodeURIComponent(modelId ?? '')}/`, location.href).href

async function copyText(text: string): Promise<boolean> {
  try {
    await navigator.clipboard.writeText(text)
    return true
  } catch {
    return false
  }
}

/** The session link with a copy button. */
export function SessionLink() {
  const [copied, setCopied] = useState<boolean | null>(null)
  const link = sessionLink()
  return (
    <div className="share-link">
      <input readOnly value={link} onFocus={(e) => e.target.select()} aria-label="Link to this session" />
      <button
        type="button"
        className="plain"
        title="Copy the link: whoever opens it joins this session (the same model, live)"
        onClick={() => void copyText(link).then((ok) => setCopied(ok))}
      >
        {copied ? <Check size={14} /> : <Copy size={14} />} {copied ? 'Copied' : copied === false ? 'Select and copy' : 'Copy link'}
      </button>
    </div>
  )
}

/**
 * "Share in the lobby": the switch that puts the open model on this session's lobby card (its title, the importer and
 * the source document, never who made it), and the link that joins the session. Off until someone here switches it on.
 */
export function ShareBox({ share, onChange }: { share: ShareState | null; onChange: (s: ShareState) => void }) {
  const [title, setTitle] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const suggested = share?.suggested.title ?? ''
  useEffect(() => setTitle(share?.shared ? (share.title ?? '') : suggested), [share?.shared, share?.title, suggested])
  if (!share?.available) return null
  const set = async (on: boolean) => {
    setBusy(true)
    setError(null)
    try {
      onChange(await api.setShare(on, on ? title.trim() : undefined))
    } catch (e) {
      setError(String(e).replace(/^Error: /, ''))
    } finally {
      setBusy(false)
    }
  }
  const source = share.shared ? share.source : share.suggested.source
  const importer = share.shared ? share.importer : share.suggested.importer
  return (
    <div className="share-box">
      <label className="share-toggle">
        <input type="checkbox" checked={share.shared} disabled={busy || (!share.shared && !title.trim())} onChange={(e) => void set(e.target.checked)} />
        <span>
          <b>Share in the lobby</b>
          <span className="muted small"> · the lobby's card for this session shows the model, so others can join</span>
        </span>
      </label>
      <div className="share-fields">
        <label className="muted small" htmlFor="share-title">
          Title on the card
        </label>
        <input
          id="share-title"
          maxLength={120}
          value={title}
          disabled={busy}
          onChange={(e) => setTitle(e.target.value)}
          onBlur={() => share.shared && title.trim() && title.trim() !== share.title && void set(true)}
        />
        {(importer || source) && (
          <div className="muted small">
            {importer ? `Imported with ${importer}` : 'Imported'}
            {source ? ` from ${source}` : ''}
          </div>
        )}
        <div className="muted small">Shown to every visitor of the lobby; your name is not. Switch it off any time.</div>
      </div>
      <SessionLink />
      {error && <div className="error small">{error}</div>}
    </div>
  )
}

/** The header button: whether the model is on the lobby card, and the popover with ShareBox. */
export function ShareButton({ share, onChange }: { share: ShareState | null; onChange: (s: ShareState) => void }) {
  const [open, setOpen] = useState(false)
  const ref = useRef<HTMLDivElement>(null)
  useEffect(() => {
    if (!open) return
    const off = (e: MouseEvent) => ref.current && !ref.current.contains(e.target as Node) && setOpen(false)
    const esc = (e: KeyboardEvent) => e.key === 'Escape' && setOpen(false)
    window.addEventListener('mousedown', off)
    window.addEventListener('keydown', esc)
    return () => {
      window.removeEventListener('mousedown', off)
      window.removeEventListener('keydown', esc)
    }
  }, [open])
  if (!share?.available) return null
  return (
    <div className="share-anchor" ref={ref}>
      <button
        className={'link-btn' + (share.shared ? ' on' : '')}
        title={share.shared ? 'This model is shown on the lobby card: others can join from there' : 'Share this model in the lobby, copy the link to this session'}
        aria-label="Share"
        onClick={() => setOpen((o) => !o)}
      >
        <Megaphone size={15} /> <span className="lbl">{share.shared ? 'Shared' : 'Share'}</span>
      </button>
      {open && (
        <div className="share-pop" role="dialog" aria-label="Share">
          <ShareBox share={share} onChange={onChange} />
        </div>
      )}
    </div>
  )
}
