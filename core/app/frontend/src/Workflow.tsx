// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

import { useState } from 'react'
import { ArrowRight, Check, ChevronDown, ChevronRight, CircleStop, Pencil, SkipForward } from 'lucide-react'
import type { WorkflowEntity, WorkflowView } from './api'

type Props = {
  flow: WorkflowView
  busy: boolean
  /** the checkpoint: go on to the next stage, skip this one, stop */
  onAction: (action: 'next' | 'skip' | 'stop') => void
  /** run the current stage's request (its brief with the dossier) */
  onRun: () => void
  /** the human wants to change something in this stage: focus the input */
  onChange: () => void
  /** the stage has not been asked yet (nothing proposed since it began) */
  fresh: boolean
  onSelect: (id: string) => void
  onOpenDiagram?: (uid: string) => void
}

/**
 * The staged workflow above the conversation: where we are (stage chips), what was decided so far (the dossier,
 * folded to one line on small screens), and the checkpoint between stages: go on, change something, skip, stop.
 */
export function WorkflowPanel({ flow, busy, onAction, onRun, onChange, fresh, onSelect, onOpenDiagram }: Props) {
  const [open, setOpen] = useState(false)
  const d = flow.dossier
  const current = flow.stages[flow.stage]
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
          {flow.status === 'done' ? 'finished' : flow.status === 'stopped' ? 'stopped' : `step ${flow.stage + 1} of ${flow.stages.length}`}
        </span>
      </div>
      <ol className="wf-stages">
        {flow.stages.map((s, k) => (
          <li key={s.id} className={'wf-stage ' + s.state + (s.adopted ? ' done' : '')} title={s.adopted ? 'in the model already' : s.state}>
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
      {flow.status === 'open' && fresh && current && (
        <div className="wf-check">
          <div className="small wf-brief">{flow.brief}</div>
          <div className="plan-actions">
            <button className="primary" disabled={busy} onClick={onRun}>
              <ArrowRight size={14} /> Start “{current.title}”
            </button>
            <button className="plain" disabled={busy} onClick={() => onAction('skip')} title="Go on without this step">
              <SkipForward size={14} /> Skip
            </button>
            <button className="plain" disabled={busy} onClick={() => onAction('stop')}>
              <CircleStop size={14} /> Stop
            </button>
          </div>
        </div>
      )}
      {flow.status === 'applied' && current && (
        <div className="wf-check">
          <div className="small">
            <b>Checkpoint</b> · “{current.title}” is in the model{current.adopted ? ' already (taken as it is, nothing created)' : ''}. Go on, or say what to change in this step.
          </div>
          <div className="plan-actions">
            <button className="primary" disabled={busy} onClick={() => onAction('next')}>
              <ArrowRight size={14} /> {flow.stage + 1 < flow.stages.length ? `Go on: ${flow.stages[flow.stage + 1].title}` : 'Finish'}
            </button>
            <button className="plain" disabled={busy} onClick={onChange}>
              <Pencil size={14} /> Change…
            </button>
            <button className="plain" disabled={busy} onClick={() => onAction('stop')}>
              <CircleStop size={14} /> Stop
            </button>
          </div>
        </div>
      )}
    </div>
  )
}
