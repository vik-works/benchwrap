// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

import { useEffect, useRef, useState, type ReactNode } from 'react'
import { ArrowRight, Check, ChevronDown, ChevronRight, CircleStop, ListChecks, Loader, Pencil, RotateCcw, SkipForward } from 'lucide-react'
import type { WorkflowEntity, WorkflowOffer, WorkflowView } from './api'

const WAIT = 'Wait until the approved plan is applied and checked'

/** The stage "Go on" leads to: the next one not left out when the workflow was started (null: the last one). */
export function nextStage(flow: WorkflowView): WorkflowView['stages'][number] | null {
  return flow.stages.slice(flow.stage + 1).find((s) => !s.omit) ?? null
}

type Props = {
  flow: WorkflowView
  /** the assistant's request is running: Skip and Stop stop it first (nothing it proposed is applied) */
  busy: boolean
  /** an approved plan is being applied and checked: not to be cut short, so Skip and Stop wait for it */
  applying?: boolean
  /** the checkpoint: go on to the next stage, skip this one, stop */
  onAction: (action: 'next' | 'skip' | 'stop') => void
  /** run the current stage's request (its brief with the dossier) */
  onRun: () => void
  /** the human wants to change something in this stage: focus the input */
  onChange: () => void
  /** the stage has not been asked yet (nothing proposed since it began) */
  fresh: boolean
  /** the stage's last request ended in an error: offer to run it again */
  failed?: boolean
  onSelect: (id: string) => void
  onOpenDiagram?: (uid: string) => void
}

/**
 * The staged workflow above the conversation: where we are (stage chips), what was decided so far (the dossier,
 * folded to one line on small screens), and the checkpoint between stages: go on, change something, skip, stop.
 * A stage runs by itself when the workflow starts and after "Go on" (the checkpoint is the human's decision); while
 * it is in progress the panel keeps Skip and Stop at hand. The checkpoint is the prominent block and scrolls into
 * view when it appears (demo users stalled on a Start button that looked like Skip and Stop).
 */
export function WorkflowPanel({ flow, busy, applying = false, onAction, onRun, onChange, fresh, failed, onSelect, onOpenDiagram }: Props) {
  const [open, setOpen] = useState(false)
  const check = useRef<HTMLDivElement>(null)
  useEffect(() => {
    // braces: scrollIntoView may return a Promise, which React would take for a clean-up
    if (flow.status === 'applied') void check.current?.scrollIntoView({ block: 'nearest', behavior: 'smooth' })
  }, [flow.status, flow.stage])
  const d = flow.dossier
  const current = flow.stages[flow.stage]
  const next = nextStage(flow)
  const shown = flow.stages.filter((s) => !s.omit).length
  const pos = flow.stages.slice(0, flow.stage + 1).filter((s) => !s.omit).length
  const name = (e: WorkflowEntity) => (
    <button key={e.id} className="link" onClick={() => (e.uid && onOpenDiagram ? onOpenDiagram(e.uid) : e.diagram && onOpenDiagram ? onOpenDiagram(e.diagram) : onSelect(e.id))}>
      {e.name}
    </button>
  )
  const list = (es: WorkflowEntity[], extra?: (e: WorkflowEntity) => string) =>
    es.map((e, k) => (
      <span key={e.id}>
        {k > 0 && ', '}
        {name(e)}
        {extra?.(e) ? <span className="muted"> {extra(e)}</span> : null}
      </span>
    ))
  const counts = [
    d.capability ? 1 : 0,
    d.actors.length,
    d.functions.length,
    d.exchanges.length,
    d.modes.length,
    d.scenarios.length,
    d.diagrams.length,
  ]
  const summary = ['capability', 'actors', 'functions', 'exchanges', 'modes', 'scenarios', 'diagrams']
    .map((w, k) => (counts[k] ? `${counts[k]} ${counts[k] === 1 && w.endsWith('s') ? w.slice(0, -1) : w}` : ''))
    .filter(Boolean)
    .join(' · ')
  return (
    <div className="wf">
      <div className="wf-head">
        <b className="wf-title" title={flow.goal}>
          {flow.title}
        </b>
        <span className="muted small">
          {flow.status === 'done' ? 'finished' : flow.status === 'stopped' ? 'stopped' : `step ${pos} of ${shown}`}
        </span>
      </div>
      <ol className="wf-stages">
        {flow.stages.map((s, k) => (
          <li key={s.id} className={'wf-stage ' + s.state + (s.adopted ? ' done' : '') + (s.omit ? ' omit' : '')}
            title={s.adopted ? 'in the model already' : s.omit ? 'left out when the workflow was started' : s.state}>
            {s.state === 'done' || s.adopted ? <Check size={11} /> : s.state === 'skipped' ? <SkipForward size={11} /> : <span className="wf-n">{k + 1}</span>}
            {s.title}
          </li>
        ))}
      </ol>
      <button className="plain small wf-dossier-toggle" onClick={() => setOpen(!open)}>
        {open ? <ChevronDown size={12} /> : <ChevronRight size={12} />} Dossier{summary ? `: ${summary}` : ': nothing decided yet'}
      </button>
      {open && (
        <dl className="wf-dossier small">
          <dt>Capability</dt>
          <dd>{d.capability ? name(d.capability) : <span className="muted">not yet</span>}</dd>
          {d.actors.length > 0 && (
            <>
              <dt>Actors</dt>
              <dd>{list(d.actors)}</dd>
            </>
          )}
          {d.functions.length > 0 && (
            <>
              <dt>Functions</dt>
              <dd>{list(d.functions, (f) => (f.allocated_to ? `→ ${f.allocated_to}` : ''))}</dd>
            </>
          )}
          {d.exchanges.length > 0 && (
            <>
              <dt>Exchanges</dt>
              <dd>{list(d.exchanges, (x) => (x.source ? `${x.source} → ${x.target}` : ''))}</dd>
            </>
          )}
          {d.modes.length > 0 && (
            <>
              <dt>Modes</dt>
              <dd>
                {list(d.modes, (m) => (m.available ? '(available)' : ''))}
                {d.transitions.length ? <span className="muted"> · {d.transitions.length} transitions</span> : null}
              </dd>
            </>
          )}
          {d.scenarios.length > 0 && (
            <>
              <dt>Scenarios</dt>
              <dd>{list(d.scenarios)}</dd>
            </>
          )}
          {d.diagrams.length > 0 && (
            <>
              <dt>Diagrams</dt>
              <dd>{list(d.diagrams)}</dd>
            </>
          )}
          {d.decisions.length > 0 && (
            <>
              <dt>Decided</dt>
              <dd>
                <ul>
                  {d.decisions.map((q, k) => (
                    <li key={k}>
                      <span className="muted">{q.questions.join(' ')}</span> {q.answer}
                    </li>
                  ))}
                </ul>
              </dd>
            </>
          )}
        </dl>
      )}
      {flow.status === 'open' && fresh && current && !busy && (
        <div className="wf-check checkpoint">
          <div className="small wf-brief">{flow.brief}</div>
          <div className="plan-actions">
            <button className="primary" onClick={onRun}>
              <ArrowRight size={14} /> Start “{current.title}”
            </button>
            <button className="plain" onClick={() => onAction('skip')} title="Go on without this step">
              <SkipForward size={14} /> Skip
            </button>
            <button className="plain" onClick={() => onAction('stop')}>
              <CircleStop size={14} /> Stop
            </button>
          </div>
        </div>
      )}
      {flow.status === 'open' && (!fresh || busy) && current && (
        <div className="wf-progress small">
          {busy ? <Loader size={12} className="spin" /> : null}
          <span className="wf-progress-text">
            <b>Step {pos}</b> · {current.title} · {busy ? 'working on it below' : failed ? 'that did not work' : 'continue below'}
          </span>
          {failed && !busy && (
            <button className="plain small" onClick={onRun} title="Run this step's request again">
              <RotateCcw size={12} /> Run again
            </button>
          )}
          <button className="plain small" disabled={applying} onClick={() => onAction('skip')} title={applying ? WAIT : busy ? 'Stop the assistant and go on without this step' : 'Go on without this step'}>
            <SkipForward size={12} /> Skip
          </button>
          <button className="plain small" disabled={applying} onClick={() => onAction('stop')} title={applying ? WAIT : busy ? 'Stop the assistant and the workflow' : 'Stop the workflow'}>
            <CircleStop size={12} /> Stop
          </button>
        </div>
      )}
      {flow.status === 'applied' && current && (
        <div className="wf-check checkpoint" ref={check}>
          <div className="small">
            <b>Checkpoint</b> · “{current.title}” is in the model{current.adopted ? ' already (taken as it is, nothing created)' : ''}. Go on, or say what to change in this step.
          </div>
          <div className="plan-actions">
            <button className="primary" disabled={applying} onClick={() => onAction('next')} title={applying ? WAIT : busy ? 'Stop the change being asked for and go on' : undefined}>
              <ArrowRight size={14} /> {next ? `Go on: ${next.title}` : 'Finish'}
            </button>
            <button className="plain" disabled={busy} onClick={onChange}>
              <Pencil size={14} /> Change…
            </button>
            <button className="plain" disabled={applying} onClick={() => onAction('stop')} title={applying ? WAIT : undefined}>
              <CircleStop size={14} /> Stop
            </button>
          </div>
        </div>
      )}
    </div>
  )
}

type OfferProps = {
  offer: WorkflowOffer
  state: 'open' | 'started' | 'declined'
  /** the model planned it in one go; the offer comes from the backend's look at the request (the plan is below) */
  alongside?: boolean
  /** a request is running, or a workflow is on already */
  disabled: boolean
  onStart: (o: WorkflowOffer) => void
  onDecline: () => void
  children?: ReactNode
}

/**
 * The assistant's reply to a request of several modelling steps: do it as the guided workflow (each step its own
 * plan, approved at a checkpoint, with the dossier) or plan it in one go. Nothing starts by itself. The steps the
 * assistant proposes to leave out are unticked; the human can change that (never the capability, the anchor).
 */
export function OfferCard({ offer, state, alongside, disabled, onStart, onDecline, children }: OfferProps) {
  const [skip, setSkip] = useState<string[]>(offer.skip)
  const toggle = (id: string) => setSkip((xs) => (xs.includes(id) ? xs.filter((x) => x !== id) : [...xs, id]))
  const open = state === 'open'
  return (
    <div className={'plan-card offer ' + state}>
      <div className="plan-head">
        <ListChecks size={13} /> <b>Guided workflow</b>
      </div>
      <div>
        {alongside ? 'This looks like several modelling steps: do it as a guided workflow instead of the plan below?' : 'This is several modelling steps: do it as a guided workflow?'}{' '}
        <span className="muted small">One step at a time, each a plan you approve, with a checkpoint in between.</span>
      </div>
      <div className="small offer-goal">
        <span className="muted">Goal</span> {offer.goal}
      </div>
      {offer.capability_name && (
        <div className="small">
          <span className="muted">Capability</span> “{offer.capability_name}”
          {offer.exists ? <span className="muted"> · in the model already: taken as it is</span> : null}
        </div>
      )}
      <ol className="wf-stages offer-stages">
        {offer.stages.map((s, k) => {
          const on = !skip.includes(s.id)
          const fixed = k === 0
          return (
            <li key={s.id} className={'wf-stage ' + (on ? 'next' : 'omit')}>
              <label title={fixed ? 'the capability is always the first step' : on ? 'leave this step out' : 'include this step'}>
                <input type="checkbox" checked={on} disabled={fixed || !open} onChange={() => toggle(s.id)} /> {s.title}
              </label>
            </li>
          )
        })}
      </ol>
      {open ? (
        <div className="plan-actions">
          <button className="primary" disabled={disabled} onClick={() => onStart({ ...offer, skip })}>
            <ArrowRight size={14} /> Start guided workflow
          </button>
          <button className="plain" disabled={disabled} onClick={onDecline}>
            {alongside ? 'Keep the plan below' : 'Just plan it in one go'}
          </button>
        </div>
      ) : (
        <div className="muted small">{state === 'started' ? 'started as a guided workflow (above)' : alongside ? 'kept the plan' : 'planned in one go instead'}</div>
      )}
      {children}
    </div>
  )
}
