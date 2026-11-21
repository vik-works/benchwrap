// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

import { useEffect, useRef, useState } from 'react'
import { Check, ChevronDown, ChevronRight, CircleAlert, Loader, Send, Sparkles, X } from 'lucide-react'
import { api, type AgentApplied, type AgentPlanResult, type AgentStep, type AgentVerified } from './api'

type Props = {
  diagram: string | null
  selectedId: string | null
  /** select (and reveal) an element the assistant touched */
  onSelect: (id: string) => void
  /** something was applied: status line, re-render */
  onChanged: (msg: string) => void
}

type Entry =
  | { kind: 'user'; text: string }
  | { kind: 'answer'; text: string; res: AgentPlanResult }
  | { kind: 'error'; text: string; res?: AgentPlanResult }
  | {
      kind: 'plan'
      request: string
      res: Extract<AgentPlanResult, { kind: 'plan' }>
      state: 'proposed' | 'applying' | 'verifying' | 'done' | 'rejected'
      applied?: AgentApplied
      verified?: AgentVerified
    }

/**
 * The modelling assistant: you say what you want; it looks things up in the model (read-only), proposes a plan, and
 * nothing changes until you approve it. Approved steps run as ordinary, undoable operations in your name ("(assistant)"),
 * then each is checked against the model and the language model says whether the request is met.
 */
export function Assistant({ diagram, selectedId, onSelect, onChanged }: Props) {
  const [entries, setEntries] = useState<Entry[]>([])
  const [text, setText] = useState('')
  const [busy, setBusy] = useState(false)
  const [models, setModels] = useState<string[]>([])
  const [model, setModel] = useState<string | null>(() => {
    try {
      return localStorage.getItem('puppet.agentModel')
    } catch {
      return null
    }
  })
  const [info, setInfo] = useState<string | null>(null)
  const end = useRef<HTMLDivElement>(null)

  useEffect(() => {
    api
      .agentInfo()
      .then((i) => {
        setModels(i.models)
        setInfo(i.baseUrl)
        setModel((m) => (m && i.models.includes(m) ? m : i.default))
      })
      .catch((e) => setInfo(`unavailable: ${String(e).replace(/^Error: /, '')}`))
  }, [])
  useEffect(() => {
    // braces: newer browsers return a Promise from scrollIntoView, which React would take for a clean-up
    void end.current?.scrollIntoView({ block: 'end' })
  }, [entries])

  const pickModel = (m: string) => {
    setModel(m)
    try {
      localStorage.setItem('puppet.agentModel', m)
    } catch {
      /* ignore */
    }
  }

  const update = (i: number, patch: Partial<Extract<Entry, { kind: 'plan' }>>) =>
    setEntries((es) => es.map((e, j) => (j === i && e.kind === 'plan' ? { ...e, ...patch } : e)))

  const send = async () => {
    const msg = text.trim()
    if (!msg || busy) return
    setText('')
    const history = entries.flatMap((e) =>
      e.kind === 'user' ? [{ role: 'user', content: e.text }] : e.kind === 'answer' ? [{ role: 'assistant', content: e.text }] : e.kind === 'plan' ? [{ role: 'assistant', content: `Proposed: ${e.res.plan.summary} (${e.state})` }] : [],
    )
    setEntries((es) => [...es, { kind: 'user', text: msg }])
    setBusy(true)
    try {
      const res = await api.agentPlan({ message: msg, history, diagram, selection: selectedId, model })
      setEntries((es) => [
        ...es,
        res.kind === 'plan' ? { kind: 'plan', request: msg, res, state: 'proposed' } : res.kind === 'answer' ? { kind: 'answer', text: res.text, res } : { kind: 'error', text: res.error, res },
      ])
    } catch (e) {
      setEntries((es) => [...es, { kind: 'error', text: String(e).replace(/^Error: /, '') }])
    } finally {
      setBusy(false)
    }
  }

  const approve = async (i: number) => {
    const e = entries[i]
    if (e.kind !== 'plan') return
    update(i, { state: 'applying' })
    try {
      const applied = await api.agentApply(e.res.plan.steps)
      update(i, { applied, state: 'verifying' })
      onChanged(`assistant: applied ${applied.results.filter((r) => r.ok).length}/${e.res.plan.steps.length} steps`)
      const firstNew = applied.results.find((r) => r.ok && r.id)?.id
      if (firstNew) onSelect(firstNew)
      const verified = await api.agentVerify({ request: e.request, steps: e.res.plan.steps, applied, model })
      update(i, { verified, state: 'done' })
    } catch (err) {
      update(i, { state: 'done', verified: { checks: [], ok: false, verdict: String(err).replace(/^Error: /, '') } })
    }
  }

  return (
    <div className="assistant">
      <div className="assistant-bar">
        <Sparkles size={13} />
        <select value={model ?? ''} onChange={(e) => pickModel(e.target.value)} title={info ?? ''}>
          {models.map((m) => (
            <option key={m} value={m}>
              {m}
            </option>
          ))}
        </select>
        <span className="spacer" />
        {entries.length > 0 && (
          <button className="plain small" onClick={() => setEntries([])} title="Start over">
            clear
          </button>
        )}
      </div>
      <div className="assistant-log">
        {entries.length === 0 && (
          <div className="muted small assistant-hint">
            Say what to change, e.g. “Add a system function ‘Stream Podcast’ under ‘Entertain with IFE System’”. The assistant looks things up, proposes a plan, and
            changes nothing until you approve it.
          </div>
        )}
        {entries.map((e, i) =>
          e.kind === 'user' ? (
            <div key={i} className="msg user">{e.text}</div>
          ) : e.kind === 'answer' ? (
            <div key={i} className="msg bot">
              {e.text}
              <Trace res={e.res} />
            </div>
          ) : e.kind === 'error' ? (
            <div key={i} className="msg bot error">
              <CircleAlert size={13} /> {e.text}
              {e.res && <Trace res={e.res} />}
            </div>
          ) : (
            <PlanCard key={i} e={e} onApprove={() => approve(i)} onReject={() => update(i, { state: 'rejected' })} onSelect={onSelect} />
          ),
        )}
        {busy && (
          <div className="msg bot muted">
            <Loader size={13} className="spin" /> looking things up…
          </div>
        )}
        <div ref={end} />
      </div>
      <div className="assistant-input">
        <textarea
          value={text}
          placeholder="What should change?"
          rows={2}
          onChange={(e) => setText(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter' && !e.shiftKey) {
              e.preventDefault()
              void send()
            }
          }}
        />
        <button className="primary" disabled={busy || !text.trim()} onClick={() => void send()} title="Send (Enter)">
          <Send size={14} />
        </button>
      </div>
    </div>
  )
}

function PlanCard({ e, onApprove, onReject, onSelect }: { e: Extract<Entry, { kind: 'plan' }>; onApprove: () => void; onReject: () => void; onSelect: (id: string) => void }) {
  const steps: AgentStep[] = e.res.plan.steps
  return (
    <div className={'plan-card ' + e.state}>
      <div className="plan-head">
        <b>Plan</b> <span className="muted small">{e.res.plan.summary}</span>
      </div>
      <ol>
        {steps.map((s, i) => {
          const r = e.applied?.results.find((x) => x.step === i + 1)
          const c = e.verified?.checks.find((x) => x.step === i + 1)
          return (
            <li key={i} title={s.why ?? ''}>
              <span className="plan-mark">{r ? r.ok ? <Check size={12} className="ok" /> : <X size={12} className="bad" /> : null}</span>
              {r?.ok && r.id ? (
                <button className="link" onClick={() => onSelect(r.id!)}>
                  {s.label ?? `${s.op} ${s.name ?? s.id ?? ''}`}
                </button>
              ) : (
                <span>{s.label ?? `${s.op} ${s.name ?? s.id ?? ''}`}</span>
              )}
              {r && !r.ok && <div className="bad small">{r.error}</div>}
              {c && !c.ok && r?.ok && <div className="bad small">check: {c.detail}</div>}
            </li>
          )
        })}
      </ol>
      {e.state === 'proposed' && (
        <div className="plan-actions">
          <button className="primary" onClick={onApprove}>
            <Check size={14} /> Approve and apply
          </button>
          <button className="plain" onClick={onReject}>
            <X size={14} /> Reject
          </button>
        </div>
      )}
      {(e.state === 'applying' || e.state === 'verifying') && (
        <div className="muted small">
          <Loader size={12} className="spin" /> {e.state === 'applying' ? 'applying…' : 'checking the result…'}
        </div>
      )}
      {e.state === 'rejected' && <div className="muted small">rejected: nothing changed</div>}
      {e.state === 'done' && e.verified && (
        <div className={'plan-verdict ' + (e.verified.ok ? 'ok' : 'bad')}>
          {e.verified.ok ? <Check size={13} /> : <CircleAlert size={13} />} {e.verified.ok ? 'Verified' : 'Not verified'}
          {e.verified.verdict ? ` · ${e.verified.verdict}` : ''}
          {e.applied?.done ? <span className="muted small"> · Undo takes the steps back one by one</span> : null}
        </div>
      )}
      <Trace res={e.res} />
    </div>
  )
}

/** What the model did to get there (tool calls, timings, tokens): for tuning prompts, tools and models. */
function Trace({ res }: { res: AgentPlanResult }) {
  const [open, setOpen] = useState(false)
  if (!res.trace?.length) return null
  const u = res.usage ?? {}
  return (
    <div className="trace">
      <button className="plain small" onClick={() => setOpen(!open)}>
        {open ? <ChevronDown size={12} /> : <ChevronRight size={12} />} {res.trace.length} turn{res.trace.length === 1 ? '' : 's'}
        {'seconds' in res ? ` · ${res.seconds}s` : ''} · {(u.prompt_tokens ?? 0) + (u.completion_tokens ?? 0)} tokens · {res.model}
      </button>
      {open && (
        <ol className="trace-turns">
          {res.trace.map((t) => (
            <li key={t.turn}>
              <span className="muted">{t.llm_s}s</span>{' '}
              {t.calls.map((c, k) => (
                <code key={k}>
                  {c.name}({c.args.length > 120 ? c.args.slice(0, 120) + '…' : c.args})
                </code>
              ))}
              {t.text && <span> {t.text}</span>}
              {t.plan_problems && <div className="bad small">plan rejected: {t.plan_problems.join('; ')}</div>}
            </li>
          ))}
        </ol>
      )}
    </div>
  )
}
