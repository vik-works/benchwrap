// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

import { useEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { Check, Loader2, MessageSquareWarning, X } from 'lucide-react'
import { lobbyApi, lobbyRoot, modelId } from './base'
import './ReportIssue.css'
import { APP_VERSION } from './version'

/**
 * "Report an issue": a header button and a small dialog that sends an anonymous report to the deployment's relay
 * (core/reporter, at `<root>/report/` behind the proxy). Only the text and a fixed context (model id, view, build) are
 * sent: no name, no e-mail, nothing else of the page. Hidden entirely where `<root>/report/token` does not answer
 * with a token (development servers, deployments without the relay).
 */

const REPORT = `${lobbyRoot}report`
const MIN = 10
const MAX = 2000

type Token = { token: string; at: number; minAgeMs: number; maxAgeMs: number }

async function fetchToken(): Promise<Token | null> {
  try {
    const r = await fetch(`${REPORT}/token`, { headers: { Accept: 'application/json' }, cache: 'no-store' })
    if (!r.ok || !(r.headers.get('content-type') ?? '').includes('json')) return null
    const d = (await r.json()) as Partial<Token>
    if (typeof d.token !== 'string') return null
    return { token: d.token, at: Date.now(), minAgeMs: Number(d.minAgeMs) || 3000, maxAgeMs: Number(d.maxAgeMs) || 3600_000 }
  } catch {
    return null
  }
}

/** whether this deployment has the relay: asked once per page */
let probe: Promise<boolean> | null = null
const relayAvailable = () => (probe ??= fetchToken().then((t) => t !== null))

/** the build, from the bundle's hashed file name (`assets/index-<hash>.js`); "dev" without a build */
const build: string = (() => {
  const m = import.meta.url.match(/\/assets\/[^/]*?-([A-Za-z0-9_-]{6,})\.js(?:$|\?)/)
  return m ? m[1].slice(0, 40) : 'dev'
})()

const sleep = (ms: number) => new Promise((res) => window.setTimeout(res, ms))

type Phase = { kind: 'edit' } | { kind: 'sending' } | { kind: 'sent' } | { kind: 'error'; text: string }

export function ReportIssue({ view }: { view: string }) {
  const [available, setAvailable] = useState(false)
  const [open, setOpen] = useState(false)
  useEffect(() => {
    let live = true
    void relayAvailable().then((ok) => live && setAvailable(ok))
    return () => {
      live = false
    }
  }, [])
  if (!available) return null
  return (
    <>
      <button className="report-btn" onClick={() => setOpen(true)} title="Report an issue (anonymous)" aria-label="Report an issue">
        <MessageSquareWarning size={15} /> <span className="report-lbl">Report an issue</span>
      </button>
      {open && createPortal(<ReportDialog view={view} onClose={() => setOpen(false)} />, document.body)}
    </>
  )
}

function ReportDialog({ view, onClose }: { view: string; onClose: () => void }) {
  const [text, setText] = useState('')
  const [website, setWebsite] = useState('') // the honeypot: hidden, people never fill it in
  const [phase, setPhase] = useState<Phase>({ kind: 'edit' })
  const [title, setTitle] = useState<string | null>(null)
  const token = useRef<Promise<Token | null> | null>(null)
  if (token.current === null) token.current = fetchToken() // a fresh token each time the dialog opens
  const area = useRef<HTMLTextAreaElement>(null)

  useEffect(() => {
    area.current?.focus()
    const esc = (e: KeyboardEvent) => e.key === 'Escape' && onClose()
    window.addEventListener('keydown', esc)
    return () => window.removeEventListener('keydown', esc)
  }, [onClose])

  // the model's title for the context line (shown only; the id is what is sent)
  useEffect(() => {
    if (!modelId) return
    fetch(`${lobbyApi}/models/${encodeURIComponent(modelId)}`, { headers: { Accept: 'application/json' } })
      .then((r) => (r.ok ? r.json() : null))
      .then((d: { title?: unknown } | null) => typeof d?.title === 'string' && setTitle(d.title))
      .catch(() => {})
  }, [])

  const trimmed = text.trim()
  const length = [...trimmed].length
  const canSend = length >= MIN && length <= MAX && phase.kind !== 'sending'

  const send = async () => {
    if (!canSend) return
    setPhase({ kind: 'sending' })
    let t = await token.current
    // a dialog left open for most of an hour: a new token (the relay accepts one for an hour)
    if (!t || Date.now() - t.at > t.maxAgeMs - 60_000) {
      token.current = fetchToken()
      t = await token.current
    }
    if (!t) {
      setPhase({ kind: 'error', text: 'The report service does not answer right now. Please try again later.' })
      return
    }
    // the relay ignores reports sent within a few seconds of opening the form (that is what bots do)
    const wait = t.at + t.minAgeMs + 300 - Date.now()
    if (wait > 0) await sleep(wait)
    try {
      const r = await fetch(`${REPORT}/report`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
        body: JSON.stringify({ text: trimmed, context: { model: modelId ?? '', view, version: APP_VERSION !== 'dev' ? APP_VERSION : build }, token: t.token, website }),
      })
      if (r.status === 202) {
        setPhase({ kind: 'sent' })
        return
      }
      const d = (await r.json().catch(() => ({}))) as { message?: unknown }
      token.current = fetchToken() // the old one is spent either way
      setPhase({
        kind: 'error',
        text: typeof d.message === 'string' ? d.message : `Could not send the report (${r.status}). Please try again later.`,
      })
    } catch {
      setPhase({ kind: 'error', text: 'Could not send the report (no connection). Please try again later.' })
    }
  }

  const where = modelId ? `Model: ${title ? `${title} (${modelId})` : modelId} · view: ${view}` : `Page: ${view}`

  return (
    <div className="modal-back report-back" onMouseDown={onClose}>
      <div
        className="modal report-dialog"
        role="dialog"
        aria-modal="true"
        aria-labelledby="report-title"
        onMouseDown={(e) => e.stopPropagation()}
      >
        <div className="report-headline">
          <h3 id="report-title">Report an issue</h3>
          <button className="report-x" onClick={onClose} aria-label="Close" title="Close">
            <X size={16} />
          </button>
        </div>
        {phase.kind === 'sent' ? (
          <>
            <p className="report-thanks">
              <Check size={18} /> Thank you! The report is on its way to the people who run this demo.
            </p>
            <div className="report-actions">
              <button onClick={onClose}>Close</button>
            </div>
          </>
        ) : (
          <form
            onSubmit={(e) => {
              e.preventDefault()
              void send()
            }}
          >
            <label htmlFor="report-text" className="report-help">
              What went wrong, or what should be better?
            </label>
            <textarea
              id="report-text"
              ref={area}
              rows={6}
              maxLength={MAX + 200}
              value={text}
              onChange={(e) => {
                setText(e.target.value)
                if (phase.kind === 'error') setPhase({ kind: 'edit' })
              }}
              placeholder="e.g. The diagram stays empty after I move a function."
            />
            {/* honeypot: off screen and out of the tab order; a person never sees it */}
            <div className="report-hp" aria-hidden="true">
              <label>
                Website
                <input name="website" tabIndex={-1} autoComplete="off" value={website} onChange={(e) => setWebsite(e.target.value)} />
              </label>
            </div>
            <div className="report-meta">
              <span className={length > MAX ? 'report-over' : ''}>
                {length < MIN ? `at least ${MIN} characters` : `${length} / ${MAX}`}
              </span>
            </div>
            <p className="report-note">Anonymous: no name, no address is stored. Please don't include personal data.</p>
            <p className="report-context" title="Sent along with your text">
              Attached: {where} · version {APP_VERSION !== 'dev' ? APP_VERSION : build}
            </p>
            {phase.kind === 'error' && <p className="report-error">{phase.text}</p>}
            <div className="report-actions">
              <button type="button" className="plain" onClick={onClose}>
                Cancel
              </button>
              <button type="submit" disabled={!canSend}>
                {phase.kind === 'sending' ? (
                  <>
                    <Loader2 size={14} className="spin" /> Sending…
                  </>
                ) : (
                  'Send'
                )}
              </button>
            </div>
          </form>
        )}
      </div>
    </div>
  )
}
