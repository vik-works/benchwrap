// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

import { Fragment, useEffect, useRef, useState } from 'react'
import { Check, ChevronDown, ChevronRight, CircleAlert, CircleStop, Eye, EyeOff, ListChecks, Loader, Pencil, Send, Sparkles, X } from 'lucide-react'
import { api, type ChainCheck, type AgentApplied, type AgentNeeds, type AgentPlanResult, type AgentStep, type AgentVerified, type ScenarioItem, type WorkflowOffer, type WorkflowView } from './api'
import { nextStage, OfferCard, WorkflowPanel } from './Workflow'
import { useTool } from './tool'

type Props = {
  diagram: string | null
  diagramName?: string | null
  /** what the user sees of the open diagram (zoomed in: the elements in the window; a multi-selection) */
  seen?: { inView: string[] | null; selected: string[] } | null
  selectedId: string | null
  selectedName?: string | null
  /** select (and reveal) an element the assistant touched */
  onSelect: (id: string) => void
  /** something was applied: status line, re-render */
  onChanged: (msg: string) => void
  /** open a diagram a step created */
  onOpenDiagram?: (uid: string) => void
}

const RELATION: Record<string, string> = { involves: 'involves', allocates: 'allocates', available_in: 'available in' }
const CONNECTION: Record<string, string> = { functional_exchange: 'functional exchange', component_exchange: 'component exchange', transition: 'transition' }

/** A step as a line, when the backend sent no label (older backends, steps from the history). */
/** Starting points shown while the conversation is empty (Capella): a click puts one into the input box. */
const EXAMPLES = [
  'Review the System Analysis: what is missing?',
  'Which capabilities have no scenario yet?',
  'Explain the selected element and how it is traced across the layers.',
]

function stepLabel(s: AgentStep): string {
  if (s.label) return s.label
  switch (s.op) {
    case 'link':
    case 'unlink':
      return `${s.op === 'unlink' ? 'Remove: ' : ''}${s.source ?? '?'} ${RELATION[s.relation ?? ''] ?? s.relation} ${s.target ?? '?'}`
    case 'connect':
      return `Connect ${s.source ?? '?'} → ${s.target ?? '?'} with ${CONNECTION[s.kind ?? ''] ?? s.kind}${s.name ? ` “${s.name}”` : ''}`
    case 'diagram':
      return `Create ${s.kind ?? 'diagram'}${s.name ? ` “${s.name}”` : ''} on ${s.target ?? '?'} (${s.elements?.length ?? 0} elements)`
    default:
      return `${s.op} ${s.name ?? s.id ?? ''}`
  }
}

type Entry =
  /** stopped: the request was stopped before an answer (the model does not see it again) */
  | { kind: 'user'; text: string; sent?: string; stopped?: boolean }
  /** a line about the conversation, not part of what the model sees (e.g. "Stopped") */
  | { kind: 'note'; text: string }
  | { kind: 'stage'; title: string }
  /** a workflow step was applied and checked: point at the checkpoint (not part of what the model sees) */
  | { kind: 'nudge'; next: string | null }
  | { kind: 'answer'; text: string; res: AgentPlanResult }
  | { kind: 'confirm'; res: Extract<AgentPlanResult, { kind: 'confirm' }>; state: 'open' | 'confirmed' | 'corrected' | 'left' }
  | { kind: 'error'; text: string; res?: AgentPlanResult }
  /** the guided workflow offered for a request of several steps; alongside: the model planned it in one go and the
   * backend's look at the words offers the workflow as well (the plan or confirmation follows below) */
  | { kind: 'offer'; offer: WorkflowOffer; request: string; res: AgentPlanResult; alongside?: boolean; state: 'open' | 'started' | 'declined' }
  | {
      kind: 'plan'
      request: string
      res: Extract<AgentPlanResult, { kind: 'plan' }>
      state: 'proposed' | 'applying' | 'verifying' | 'done' | 'rejected' | 'left'
      comment?: string
      applied?: AgentApplied
      verified?: AgentVerified
    }

/** How a confirm step reads in the conversation history (the tools' agent_eval.py scripts send the same). */
function understood(n: AgentNeeds): string {
  const parts = [`Understood: ${n.understanding}`]
  if (n.assumptions.length) parts.push('Assumptions: ' + n.assumptions.join('; '))
  if (n.questions.length) parts.push('Questions: ' + n.questions.join('; '))
  // the elements it found, so that the plan after the confirmation need not search for them again
  if (n.elements?.length)
    parts.push('Looked up (model data): ' + n.elements.map((e) => `“${e.name}” ${e.type}${e.layer ? ' in ' + e.layer : ''} id ${e.id}`).join('; '))
  return parts.join('\n')
}

/** Seconds since `since` (null: not running), ticking once a second. */
function useElapsed(since: number | null): number {
  const [now, setNow] = useState(() => Date.now())
  useEffect(() => {
    if (since === null) return
    setNow(Date.now())
    const t = setInterval(() => setNow(Date.now()), 1000)
    return () => clearInterval(t)
  }, [since])
  return since === null ? 0 : Math.max(0, Math.round((now - since) / 1000))
}

/**
 * The modelling assistant. You say what you want; it looks things up (read-only) and answers a question, proposes a
 * plan for a clear change, or says what it understood with its questions (you answer or correct, then it plans).
 * Nothing changes until you approve a plan; reject with a comment and it revises. Approved steps run as ordinary,
 * undoable operations in your name ("(assistant)"), then each is checked against the model (the language model is
 * asked only when a check fails).
 */
export function Assistant({ diagram, diagramName, seen, selectedId, selectedName, onSelect, onChanged, onOpenDiagram }: Props) {
  const tool = useTool()
  /** "Use what I'm looking at": the open diagram, what is in view of it and the selection go with each request */
  const [aware, setAwareState] = useState(() => {
    try {
      return localStorage.getItem('puppet.assistantContext') !== 'off'
    } catch {
      return true
    }
  })
  const setAware = (on: boolean) => {
    setAwareState(on)
    try {
      if (on) localStorage.removeItem('puppet.assistantContext')
      else localStorage.setItem('puppet.assistantContext', 'off')
    } catch {
      /* ignore */
    }
  }
  const multiSel = aware && seen && seen.selected.length > 1 ? seen.selected.length : 0
  const looking = [
    diagram && (diagramName ? `“${diagramName}”` : 'the open diagram') + (seen?.inView ? ' (the part in view)' : ''),
    multiSel ? `${multiSel} selected` : selectedId && (selectedName ? `selected “${selectedName}”` : 'the selection'),
  ].filter(Boolean).join(' · ')
  const [entries, setEntries] = useState<Entry[]>([])
  const [text, setText] = useState('')
  /** what the assistant is doing right now (null: waiting for you), and since when */
  const [busy, setBusyState] = useState<{ phase: 'understand' | 'plan'; since: number } | null>(null)
  const setBusy = (phase: 'understand' | 'plan' | false) => setBusyState(phase ? { phase, since: Date.now() } : null)
  const elapsed = useElapsed(busy?.since ?? null)
  /** whether the model reasons before answering in this phase (older backends: one switch for all) */
  const thinks = (phase: string) => (info?.thinkingPhases ? info.thinkingPhases.includes(phase) : !!info?.thinking)
  /** what the deployment configured: model and thinking are the operator's choice (benchwrap.env), not the user's */
  const [info, setInfo] = useState<{ model?: string; label?: string; thinking: boolean; thinkingPhases?: string[]; baseUrl?: string } | null>(null)
  const [infoErr, setInfoErr] = useState<string | null>(null)
  const end = useRef<HTMLDivElement>(null)
  const input = useRef<HTMLTextAreaElement>(null)
  /** the staged workflow (workflow.py), if one runs; the conversation the model sees starts at the current stage */
  const [flow, setFlow] = useState<WorkflowView | null>(null)
  const [stageFrom, setStageFrom] = useState(0)
  /** the workflow stage (`id:stage`) to run by itself once it shows: after "showcase" and after "Go on" / "Skip" */
  const autoRun = useRef<string | null>(null)
  /** when a request to the language model last came back: after a long pause it may have to load again */
  const lastAnswer = useRef<number | null>(null)
  /** whether the language model is loaded, asked while a request runs (null: the backend cannot tell) */
  const [warm, setWarm] = useState<boolean | null | undefined>(undefined)
  /** the running request's controller: Stop (and Skip / Stop in the workflow) abort it */
  const ctrl = useRef<AbortController | null>(null)

  useEffect(() => {
    api
      .agentInfo()
      .then((i) => setInfo(i))
      .catch((e) => setInfoErr(String(e).replace(/^Error: /, '')))
  }, [])
  useEffect(() => {
    if (!busy) return
    let alive = true
    const ask = () =>
      api
        .agentInfo()
        .then((i) => alive && setWarm(i.warm ?? null))
        .catch(() => {})
    const first = window.setTimeout(ask, 4000) // in time for the line at 5 s
    const t = window.setInterval(ask, 5000)
    return () => {
      alive = false
      window.clearTimeout(first)
      window.clearInterval(t)
    }
  }, [busy])
  useEffect(() => {
    // braces: newer browsers return a Promise from scrollIntoView, which React would take for a clean-up
    void end.current?.scrollIntoView({ block: 'end' })
  }, [entries])

  const update = (i: number, patch: Partial<Extract<Entry, { kind: 'plan' }>>) =>
    setEntries((es) => es.map((e, j) => (j === i && e.kind === 'plan' ? { ...e, ...patch } : e)))
  const settle = (i: number, state: 'confirmed' | 'corrected') =>
    setEntries((es) => es.map((e, j) => (j === i && e.kind === 'confirm' ? { ...e, state } : e)))

  /** the conversation so far, as the model sees it */
  const history = (es: Entry[]) =>
    es.flatMap((e) =>
      e.kind === 'user'
        ? e.stopped
          ? []
          : [{ role: 'user', content: e.sent ?? e.text }]
        : e.kind === 'answer'
          ? [{ role: 'assistant', content: e.text }]
          : e.kind === 'confirm'
            ? [{ role: 'assistant', content: understood(e.res.needs) }]
            : e.kind === 'offer' && !e.alongside
              ? [{ role: 'assistant', content: `(I offered to do this as a guided step-by-step workflow, goal: ${e.offer.goal})` }]
            : e.kind === 'plan'
              ? [
                  {
                    role: 'assistant',
                    content:
                      e.res.plan.kind === 'scenario'
                        ? `(I proposed a scenario with propose_scenario: ${e.res.plan.summary} The text was:\n${e.res.plan.dsl ?? ''})`
                        : `(I proposed a plan with propose_plan: ${e.res.plan.summary} It had these steps: ${JSON.stringify(e.res.plan.steps.map(({ label: _l, ...s }) => s))})`,
                  },
                ]
              : [],
    )
  /** what a plan answers: the last new request, with the user's answers and corrections since (the verifier judges
   * the result against all of it, not just the first wording) */
  const lastRequest = (es: Entry[]) => {
    const said: string[] = []
    for (let k = es.length - 1; k >= 0; k--) {
      const e = es[k]
      if (e.kind !== 'user' || e.text === 'Confirmed.' || e.stopped) continue
      said.unshift(e.sent ?? e.text)
      const prev = es[k - 1]
      // a new request, not an answer to an open confirmation or a comment on a plan
      if (!e.text.startsWith('Rejected:') && !(prev && (prev.kind === 'confirm' || prev.kind === 'plan'))) break
    }
    return said.join('\nThen: ')
  }

  /** noWorkflow: "Just plan it in one go" (no offer of the guided workflow for this request) */
  const say = async (msg: string, phase: 'understand' | 'plan', shown?: string, noWorkflow = false) => {
    if ((!msg && !flow) || busy) return
    const before = entries
    const k = before.length
    setEntries((es) => [...es, { kind: 'user', text: shown ?? msg }])
    setBusy(phase)
    const c = new AbortController()
    ctrl.current = c
    try {
      const res = await api.agentPlan({
        message: msg,
        history: history(flow ? before.slice(stageFrom) : before),
        diagram: aware ? diagram : null,
        selection: aware ? selectedId : null,
        ...(aware && diagram && seen ? { view: { in_view: seen.inView, selected: seen.selected } } : {}),
        phase,
        ...(flow ? { workflow: flow.id } : {}),
        ...(noWorkflow ? { no_workflow: true } : {}),
      }, c.signal)
      if (res.kind === 'cancelled') throw new DOMException('stopped', 'AbortError')
      if (res.workflow) setFlow(res.workflow)
      const said = res.request ?? (shown !== undefined && msg ? msg : undefined)
      const sent: Entry = { kind: 'user', text: shown ?? msg, ...(said ? { sent: said } : {}) }
      // several modelling steps: the offer (the model's own, or the backend's next to a plan; the plan stays last, so
      // that the input box still comments it)
      const offer: Entry[] =
        res.kind === 'offer'
          ? [{ kind: 'offer', offer: res.offer, request: msg, res, state: 'open' }]
          : (res.kind === 'plan' || res.kind === 'confirm') && res.offer
            ? [{ kind: 'offer', offer: res.offer, request: msg, res, alongside: true, state: 'open' }]
            : []
      if (res.kind === 'offer') {
        setEntries((es) => [...es.map((e, j) => (j === k ? sent : e)), ...offer])
        return
      }
      setEntries((es) => [
        ...es.map((e, j) => (j === k ? sent : e)),
        ...offer,
        res.kind === 'plan'
          ? { kind: 'plan', request: lastRequest([...(flow ? before.slice(stageFrom) : before), sent]), res, state: 'proposed' }
          : res.kind === 'confirm'
            ? { kind: 'confirm', res, state: 'open' }
            : res.kind === 'answer'
              ? { kind: 'answer', text: res.text, res }
              : { kind: 'error', text: res.error, res },
      ])
    } catch (e) {
      if (c.signal.aborted || (e instanceof DOMException && e.name === 'AbortError')) {
        // stopped: nothing was proposed, so nothing can be applied; the model does not see the request again. A
        // workflow's Skip / Stop says what happens next itself (its divider), so no extra line then
        const marked = (es: Entry[]) => es.map((x, j) => (j === k && x.kind === 'user' ? { ...x, stopped: true } : x))
        setEntries((es) => (c.signal.reason === 'checkpoint' ? marked(es) : [...marked(es), { kind: 'note', text: 'Stopped: nothing was proposed or changed.' }]))
      } else {
        setEntries((es) => [...es, { kind: 'error', text: String(e).replace(/^Error: /, '') }])
      }
    } finally {
      if (ctrl.current === c) ctrl.current = null
      if (!c.signal.aborted) lastAnswer.current = Date.now()
      setBusy(false)
    }
  }
  /** stop the running request (the backend stops its agent loop when the request goes away) */
  const stop = (reason = 'stop') => ctrl.current?.abort(reason)

  /** the input box answers whatever is open: corrects an understanding, comments a plan, or starts a new request */
  const send = () => {
    const msg = text.trim()
    if (!msg || busy) return
    setText('')
    const last = entries.length ? entries[entries.length - 1] : null
    if (last?.kind === 'confirm' && last.state === 'open') {
      settle(entries.length - 1, 'corrected')
      void say(msg, 'understand')
    } else if (last?.kind === 'plan' && last.state === 'proposed') {
      update(entries.length - 1, { state: 'rejected', comment: msg })
      void say(`Rejected: ${msg}`, 'plan')
    } else {
      void say(msg, 'understand')
    }
  }
  const confirm = (i: number) => {
    settle(i, 'confirmed')
    void say('Confirmed.', 'plan')
  }
  const reject = (i: number, comment: string) => {
    update(i, { state: 'rejected', comment })
    void say(`Rejected: ${comment || 'not like this'}`, 'plan')
  }

  const approve = async (i: number) => {
    const e = entries[i]
    if (e.kind !== 'plan') return
    update(i, { state: 'applying' })
    try {
      const applied = await api.agentApply(e.res.plan.steps, flow?.id)
      if (applied.workflow) setFlow(applied.workflow)
      update(i, { applied, state: 'verifying' })
      onChanged(`assistant: applied ${applied.results.filter((r) => r.ok).length}/${e.res.plan.steps.length} steps`)
      const firstNew = applied.results.find((r) => r.ok && r.id)?.id
      if (firstNew) onSelect(firstNew)
      const verified = await api.agentVerify({ request: e.request, steps: e.res.plan.steps, applied })
      update(i, { verified, state: 'done' })
      const wf = applied.workflow
      if (wf?.status === 'applied') setEntries((es) => [...es, { kind: 'nudge', next: nextStage(wf)?.title ?? null }])
    } catch (err) {
      update(i, { state: 'done', verified: { checks: [], ok: false, verdict: String(err).replace(/^Error: /, '') } })
    }
  }

  /** run the current stage: its brief with the dossier (the backend composes the request) */
  const runStage = (f: WorkflowView | null = flow) => {
    if (!f?.brief) return
    void say('', 'understand', `${f.stages[f.stage].title}: ${f.brief}`)
  }
  const startShowcase = async () => {
    try {
      const f = await api.workflowStart({ preset: 'stream-cloud-video' })
      if (f.status === 'open') autoRun.current = `${f.id}:${f.stage}`
      setFlow(f)
      setEntries([{ kind: 'stage', title: `${f.title} · step 1: ${f.stages[0].title}` }])
      setStageFrom(1)
    } catch (err) {
      setEntries((es) => [...es, { kind: 'error', text: String(err).replace(/^Error: /, '') }])
    }
  }
  const settleOffer = (i: number, state: 'started' | 'declined') =>
    setEntries((es) => es.map((e, j) => (j === i && e.kind === 'offer' ? { ...e, state } : e)))
  /** "Start guided workflow" from an offer: the workflow with that goal (and capability), its first step at once */
  const startOffer = async (i: number, o: WorkflowOffer) => {
    if (busy || flow) return
    try {
      const f = await api.workflowStart({ goal: o.goal, capability_name: o.capability_name, skip: o.skip })
      if (f.status === 'open') autoRun.current = `${f.id}:${f.stage}`
      // a plan or question the request got alongside the offer is not applied any more: the workflow does it
      setEntries((es) => [
        ...es.map((e, j) =>
          j === i && e.kind === 'offer'
            ? { ...e, offer: o, state: 'started' as const }
            : e.kind === 'plan' && e.state === 'proposed'
              ? { ...e, state: 'left' as const }
              : e.kind === 'confirm' && e.state === 'open'
                ? { ...e, state: 'left' as const }
                : e,
        ),
        { kind: 'stage', title: `${f.title} · step 1: ${f.stages[f.stage].title}` },
      ])
      setStageFrom(entries.length + 1)
      setFlow(f)
    } catch (err) {
      setEntries((es) => [...es, { kind: 'error', text: String(err).replace(/^Error: /, '') }])
    }
  }
  /** "Just plan it in one go": the same request as one plan (no offer this time); alongside a plan: keep that one */
  const declineOffer = (i: number) => {
    const e = entries[i]
    if (e.kind !== 'offer' || busy) return
    settleOffer(i, 'declined')
    if (!e.alongside) void say(`Plan it in one go, without the guided workflow: ${e.request}`, 'understand', 'Just plan it in one go.', true)
  }
  const checkpoint = async (action: 'next' | 'skip' | 'stop') => {
    if (!flow) return
    // a request still running for this step is stopped first: what it would have proposed is never applied
    stop('checkpoint')
    try {
      const f = await api.workflowAdvance(flow.id, action)
      if (f.status === 'open' && action !== 'stop') autoRun.current = `${f.id}:${f.stage}`
      setFlow(f)
      // what the step left open (a question, a plan) is behind us now: no "answer below", no Approve into the next step
      setEntries((es) =>
        es.map((e) => (e.kind === 'confirm' && e.state === 'open' ? { ...e, state: 'left' } : e.kind === 'plan' && e.state === 'proposed' ? { ...e, state: 'left' } : e)),
      )
      if (f.status === 'open') {
        setStageFrom(entries.length + 1)
        setEntries((es) => [...es, { kind: 'stage', title: `step ${f.stages.slice(0, f.stage + 1).filter((s) => !s.omit).length}: ${f.stages[f.stage].title}` }])
      } else {
        setEntries((es) => [...es, { kind: 'stage', title: f.status === 'done' ? 'workflow finished' : 'workflow stopped' }])
      }
    } catch (err) {
      setEntries((es) => [...es, { kind: 'error', text: String(err).replace(/^Error: /, '') }])
    }
  }
  /** nothing asked yet in the current stage */
  const fresh = !!flow && !entries.slice(stageFrom).some((e) => e.kind === 'user')
  /** the current stage's last request failed: the panel offers to run it again */
  const stageLast = entries.length > stageFrom ? entries[entries.length - 1] : null
  const failed = !!flow && flow.status === 'open' && (stageLast?.kind === 'error' || stageLast?.kind === 'note')
  /** an approved plan is being applied or checked: that is not cut short (Skip / Stop wait for it) */
  const applying = entries.some((e) => e.kind === 'plan' && (e.state === 'applying' || e.state === 'verifying'))
  // a stage starts by itself where the human has just decided (showcase, Go on, Skip): no extra Start press to miss
  useEffect(() => {
    if (!flow || flow.status !== 'open' || !fresh || busy) return
    if (autoRun.current !== `${flow.id}:${flow.stage}`) return
    autoRun.current = null
    runStage(flow)
    // runStage is this render's (it reads the entries and the stage start just set)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [flow, fresh, busy, stageFrom])
  /** a cold language model takes up to a minute for its first answer: say so instead of a silent spinner. The
   * backend tells whether the model is loaded (GET /api/agent: warm); only where it cannot (null), the guess: no
   * answer from this page yet, or none for 10 minutes */
  const slow = !!busy && elapsed >= 5
  const coldGuess = !!busy && (lastAnswer.current === null || busy.since - lastAnswer.current > 10 * 60_000)
  const warming = slow && (warm === false || (warm == null && coldGuess))

  return (
    <div className="assistant">
      <div className="assistant-bar">
        <Sparkles size={13} />
        <span className="small" title={info ? `${info.baseUrl ? `${info.baseUrl} · ` : ''}set by the deployment` : infoErr ?? ''}>
          {info ? (info.label ? info.label : `${info.model ?? 'language model'}${info.thinking ? ' · thinking' : ''}`) : infoErr ? 'assistant unavailable' : '…'}
        </span>
        <span className="spacer" />
        {!flow && (
          <button className="plain small" disabled={!!busy} onClick={() => void startShowcase()} title="A guided, step-by-step workflow: capability, actors, functions, exchanges, modes, scenarios, diagram">
            <ListChecks size={12} /> showcase
          </button>
        )}
        {(entries.length > 0 || flow) && (
          <button className="plain small" onClick={() => { setEntries([]); setFlow(null); setStageFrom(0) }} title="Start over">
            clear
          </button>
        )}
      </div>
      {flow && (
        <WorkflowPanel flow={flow} busy={!!busy} applying={applying} fresh={fresh} failed={failed} onAction={(a) => void checkpoint(a)} onRun={() => runStage()}
          onChange={() => input.current?.focus()} onSelect={onSelect} onOpenDiagram={onOpenDiagram} />
      )}
      <div className="assistant-log">
        {entries.length === 0 && (
          <div className="muted small assistant-hint">
            Ask about the model or say what to change, e.g. “Add a system function ‘Stream Podcast’ under ‘Entertain with IFE System’”. The assistant looks things up, proposes a plan, and
            changes nothing until you approve it. A bigger job (a new capability with its actors, functions and scenarios) it offers to do as a guided workflow, step by step.
            {tool.tool === 'capella' && (
              <div className="assistant-examples">
                {EXAMPLES.map((x) => (
                  <button key={x} className="chip" onClick={() => { setText(x); input.current?.focus() }}>{x}</button>
                ))}
              </div>
            )}
          </div>
        )}
        {entries.map((e, i) =>
          e.kind === 'user' ? (
            <div key={i} className={'msg user' + (e.stopped ? ' stopped' : '')}>{e.text}</div>
          ) : e.kind === 'note' ? (
            <div key={i} className="msg bot muted small">{e.text}</div>
          ) : e.kind === 'stage' ? (
            <div key={i} className="wf-divider small">{e.title}</div>
          ) : e.kind === 'nudge' ? (
            <div key={i} className="msg bot nudge small">
              <Check size={13} /> Step done.{' '}
              {flow?.status === 'applied' && i === entries.length - 1 ? (
                <>
                  Next:
                  <button className="primary small" disabled={!!busy} onClick={() => void checkpoint('next')}>
                    {e.next ? `Go on: ${e.next}` : 'Finish'}
                  </button>
                  <span className="muted">(or the checkpoint above, or say what to change)</span>
                </>
              ) : (
                <span className="muted">{e.next ? `Next: ${e.next}` : 'That was the last step.'}</span>
              )}
            </div>
          ) : e.kind === 'answer' ? (
            <div key={i} className="msg bot answer">
              <AnswerText text={e.text} elements={e.res.kind === 'answer' ? e.res.elements : undefined} onSelect={onSelect} />
              {e.res.kind === 'answer' && e.res.chain_check && <ChainCheckList c={e.res.chain_check} onSelect={onSelect} />}
              <Trace res={e.res} />
            </div>
          ) : e.kind === 'error' ? (
            <div key={i} className="msg bot error">
              <CircleAlert size={13} /> {e.text}
              {e.res && <Trace res={e.res} />}
            </div>
          ) : e.kind === 'offer' ? (
            <OfferCard key={i} offer={e.offer} state={e.state} alongside={e.alongside} disabled={!!busy || !!flow}
              onStart={(o) => void startOffer(i, o)} onDecline={() => declineOffer(i)}>
              {!e.alongside && <Trace res={e.res} />}
            </OfferCard>
          ) : e.kind === 'confirm' ? (
            <Fragment key={i}>
              <ConfirmCard e={e} onConfirm={() => confirm(i)} />
              {e.res.kind === 'confirm' && e.res.chain_check && <ChainCheckList c={e.res.chain_check} onSelect={onSelect} />}
            </Fragment>
          ) : (
            <Fragment key={i}>
              {e.res.kind === 'plan' && e.res.chain_check && e.res.chain_check.findings.some((f) => f.severity !== 'info') && (
                <ChainCheckList c={e.res.chain_check} onSelect={onSelect} />
              )}
              <PlanCard e={e} onApprove={() => approve(i)} onReject={(c) => reject(i, c)} onSelect={onSelect} onOpenDiagram={onOpenDiagram} />
            </Fragment>
          ),
        )}
        {busy && (
          <div className="msg bot muted">
            <Loader size={13} className="spin" />{' '}
            {busy.phase === 'plan' ? 'planning' : 'reading the model'}
            {thinks(busy.phase) ? ', thinking…' : '…'}
            {elapsed >= 2 && <span className="small"> {elapsed}s</span>}
            <button className="plain small busy-stop" onClick={() => stop()} title="Stop this request: nothing is proposed or changed">
              <CircleStop size={12} /> Stop
            </button>
          </div>
        )}
        {warming ? (
          <div className="msg bot muted warming">
            Warming up: the language model {warm === false ? 'is loading' : 'may be loading'} (up to a minute the first time) · {elapsed}s
          </div>
        ) : (
          slow &&
          elapsed >= 20 && <div className="msg bot muted warming">Still working: a bigger request takes a minute or two · {elapsed}s</div>
        )}
        <div ref={end} />
      </div>
      <div className={'assistant-context small' + (aware ? '' : ' off')}>
        <button
          className={'ctx-toggle' + (aware ? ' on' : '')}
          role="switch"
          aria-checked={aware}
          onClick={() => setAware(!aware)}
          title={aware
            ? 'On: the open diagram, the part of it in view and your selection go with each request. Click to ask without them.'
            : 'Off: the assistant only knows what you write. Click to let it see the open diagram and your selection.'}
        >
          {aware ? <Eye size={13} /> : <EyeOff size={13} />} {aware ? 'Sees' : 'Not using'} what you look at
        </button>
        {aware && <span className="muted ctx-what" title={looking}>{looking || 'nothing open or selected'}</span>}
      </div>
      <div className="assistant-input">
        <textarea
          ref={input}
          value={text}
          placeholder={
            entries.length && entries[entries.length - 1].kind === 'confirm' && (entries[entries.length - 1] as { state: string }).state === 'open'
              ? 'Answer or correct…'
              : entries.length && entries[entries.length - 1].kind === 'plan' && (entries[entries.length - 1] as { state: string }).state === 'proposed'
                ? 'What should the plan do differently?'
                : flow?.status === 'applied'
                  ? 'What should change in this step?'
                  : 'What should change?'
          }
          rows={2}
          onChange={(e) => setText(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter' && !e.shiftKey) {
              e.preventDefault()
              void send()
            }
          }}
        />
        <button className="primary" disabled={!!busy || !text.trim()} onClick={() => void send()} title="Send (Enter)">
          <Send size={14} />
        </button>
      </div>
    </div>
  )
}

/** The chain check's findings (chain_to_scenario), as the backend found them: errors open, the rest folded. */
function ChainCheckList({ c, onSelect }: { c: ChainCheck; onSelect: (id: string) => void }) {
  const [open, setOpen] = useState(() => c.findings.some((f) => f.severity === 'error'))
  if (!c.findings.length) return <div className="chain-check ok small">Chain “{c.chain}”: nothing to fix.</div>
  const n = (s: string) => c.findings.filter((f) => f.severity === s).length
  const counts = [['error', 'to fix'], ['warning', 'to check'], ['info', 'notes']].filter(([s]) => n(s)).map(([s, w]) => `${n(s)} ${w}`)
  return (
    <div className="chain-check small">
      <button className="chain-check-head" onClick={() => setOpen(!open)} aria-expanded={open}>
        {open ? <ChevronDown size={13} /> : <ChevronRight size={13} />} Chain check “{c.chain}”: {counts.join(' · ')}
      </button>
      {open && (
        <ul>
          {c.findings.map((f, k) => (
            <li key={k} className={f.severity}>
              <b>{f.check}</b>
              {f.elements.length > 0 && ': '}
              {f.elements.slice(0, 6).map((name, j) => (
                <span key={j}>
                  {j > 0 && ', '}
                  {c.ids?.[name] ? (
                    <button className="link element" onClick={() => onSelect(c.ids![name])}>{name}</button>
                  ) : (
                    name
                  )}
                </span>
              ))}
              {f.elements.length > 6 && ` and ${f.elements.length - 6} more`}
              {f.suggestion && <div className="muted">→ {f.suggestion}</div>}
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}

function ConfirmCard({ e, onConfirm }: { e: Extract<Entry, { kind: 'confirm' }>; onConfirm: () => void }) {
  const n = e.res.needs
  return (
    <div className={'plan-card confirm ' + e.state}>
      <div className="plan-head">
        <b>Understood</b>
      </div>
      <div>{n.understanding}</div>
      {n.assumptions.length > 0 && (
        <div className="needs">
          <span className="muted small">Assumptions</span>
          <ul>{n.assumptions.map((a, k) => <li key={k}>{a}</li>)}</ul>
        </div>
      )}
      {n.questions.length > 0 && (
        <div className="needs questions">
          <span className="small">Questions</span>
          <ul>{n.questions.map((q, k) => <li key={k}>{q}</li>)}</ul>
        </div>
      )}
      {e.state === 'open' && (
        <div className="plan-actions">
          {n.questions.length === 0 && (
            <button className="primary" onClick={onConfirm}>
              <Check size={14} /> Confirm
            </button>
          )}
          <span className="muted small">{n.questions.length ? 'answer below' : 'or correct it below'}</span>
        </div>
      )}
      {e.state !== 'open' && <div className="muted small">{e.state === 'confirmed' ? 'confirmed' : e.state === 'left' ? 'left open: the workflow went on' : 'corrected'}</div>}
      <Trace res={e.res} />
    </div>
  )
}

function PlanCard({ e, onApprove, onReject, onSelect, onOpenDiagram }: { e: Extract<Entry, { kind: 'plan' }>; onApprove: () => void; onReject: (comment: string) => void; onSelect: (id: string) => void; onOpenDiagram?: (uid: string) => void }) {
  const steps: AgentStep[] = e.res.plan.steps
  const [rejecting, setRejecting] = useState(false)
  const [comment, setComment] = useState('')
  const active = e.state === 'applying' || e.state === 'verifying'
  const [since, setSince] = useState<number | null>(null)
  useEffect(() => setSince(active ? Date.now() : null), [active])
  const elapsed = useElapsed(since)
  const assumptions = e.res.plan.assumptions ?? []
  return (
    <div className={'plan-card ' + e.state}>
      <div className="plan-head">
        <b>{e.res.plan.kind === 'scenario' ? 'Scenario' : 'Plan'}</b> <span className="muted small">{e.res.plan.summary}</span>
      </div>
      {e.res.plan.kind === 'scenario' && <ScenarioProposal dsl={e.res.plan.dsl ?? ''} items={e.res.plan.items ?? []} />}
      <ol>
        {steps.map((s, i) => {
          const r = e.applied?.results.find((x) => x.step === i + 1)
          const c = e.verified?.checks.find((x) => x.step === i + 1)
          return (
            <li key={i} title={s.why ?? ''}>
              <span className="plan-mark">{r ? r.ok ? <Check size={12} className="ok" /> : <X size={12} className="bad" /> : null}</span>
              {r?.ok && r.diagram && onOpenDiagram ? (
                <button className="link" onClick={() => onOpenDiagram(r.diagram!)}>
                  {stepLabel(s)}
                </button>
              ) : r?.ok && r.id ? (
                <button className="link" onClick={() => onSelect(r.id!)}>
                  {stepLabel(s)}
                </button>
              ) : (
                <span>{stepLabel(s)}</span>
              )}
              {r && !r.ok && <div className="bad small">{r.error}</div>}
              {r?.ok && s.op === 'scenario' && r.diagram && onOpenDiagram && (
                <div className="small">
                  <button className="link" onClick={() => onOpenDiagram(r.diagram!)}>
                    Open the scenario diagram
                  </button>
                  {r.changes ? <span className="muted"> · {r.changes} changes</span> : null}
                </div>
              )}
              {r?.ok && r.notShown && r.notShown.length > 0 && (
                <div className="muted small">not shown: {r.notShown.map((x) => `${x.name ?? x.id} (${x.reason ?? ''})`).join('; ')}</div>
              )}
              {c && !c.ok && r?.ok && <div className="bad small">check: {c.detail}</div>}
            </li>
          )
        })}
      </ol>
      {assumptions.length > 0 && (
        <div className="needs">
          <span className="muted small">Assumptions</span>
          <ul>{assumptions.map((a, k) => <li key={k}>{a}</li>)}</ul>
        </div>
      )}
      {e.state === 'proposed' && !rejecting && (
        <div className="plan-actions">
          <button className="primary" onClick={onApprove}>
            <Check size={14} /> Approve and apply
          </button>
          <button className="plain" onClick={() => setRejecting(true)}>
            <Pencil size={14} /> Reject…
          </button>
        </div>
      )}
      {e.state === 'proposed' && rejecting && (
        <div className="reject-box">
          <textarea autoFocus rows={2} value={comment} placeholder="What should be different?" onChange={(ev) => setComment(ev.target.value)}
            onKeyDown={(ev) => {
              if (ev.key === 'Enter' && !ev.shiftKey) {
                ev.preventDefault()
                onReject(comment.trim())
              }
            }} />
          <div className="plan-actions">
            <button className="primary" onClick={() => onReject(comment.trim())}>
              <X size={14} /> Reject and revise
            </button>
            <button className="plain" onClick={() => setRejecting(false)}>
              cancel
            </button>
          </div>
        </div>
      )}
      {(e.state === 'applying' || e.state === 'verifying') && (
        <div className="muted small">
          <Loader size={12} className="spin" /> {e.state === 'applying' ? 'applying…' : 'checking the result…'}
          {elapsed >= 2 && ` ${elapsed}s`}
        </div>
      )}
      {e.state === 'left' && <div className="muted small">not applied: the workflow went on</div>}
      {e.state === 'rejected' && <div className="muted small">rejected{e.comment ? `: “${e.comment}”` : ''}; nothing changed</div>}
      {e.applied?.rolledBack && (
        <div className="muted small">Applying stopped at a failed step; what the plan had done was taken back. Say what to change below.</div>
      )}
      {e.state === 'done' && e.verified && (
        <div className={'plan-verdict ' + (e.verified.ok ? 'ok' : 'bad')}>
          {e.verified.ok ? <Check size={13} /> : <CircleAlert size={13} />} {e.verified.ok ? 'Verified' : 'Not verified'}
          {e.verified.verdict ? ` · ${e.verified.verdict}` : ''}
          {e.applied?.done ? (
            <span className="muted small">
              {' · '}
              {steps.some((s) => s.op === 'scenario') ? 'One undo takes the whole scenario back' : 'Undo takes the steps back one by one'}
            </span>
          ) : null}
        </div>
      )}
      <Trace res={e.res} />
    </div>
  )
}

const ITEM_MARK: Record<ScenarioItem['status'], string> = { resolved: 'found', create: 'new', warning: 'note', error: 'error' }

/**
 * A proposed scenario: its text (data until approved: nothing runs before that) and the resolution table, i.e. what
 * each name in it is in the model, what will be created where, and the warnings. Resolved names fold away.
 */
function ScenarioProposal({ dsl, items }: { dsl: string; items: ScenarioItem[] }) {
  const [showResolved, setShowResolved] = useState(false)
  const shown = items.filter((i) => i.what !== 'scenario')
  const resolved = shown.filter((i) => i.status === 'resolved')
  const create = shown.filter((i) => i.status === 'create')
  const notes = shown.filter((i) => i.status === 'warning' || i.status === 'error')
  const row = (i: ScenarioItem, k: number) => (
    <tr key={k} className={'scn-' + i.status}>
      <td className="muted">{i.line || ''}</td>
      <td>{ITEM_MARK[i.status]}</td>
      <td>{i.what}</td>
      <td>
        {i.text}
        {i.detail ? <span className="muted"> — {i.detail}</span> : null}
      </td>
    </tr>
  )
  return (
    <div className="scn">
      <pre className="scn-text">{dsl}</pre>
      <table className="scn-table">
        <tbody>
          {create.map(row)}
          {notes.map(row)}
          <tr>
            <td colSpan={4}>
              <button className="plain small" onClick={() => setShowResolved(!showResolved)}>
                {showResolved ? <ChevronDown size={12} /> : <ChevronRight size={12} />} {resolved.length} name{resolved.length === 1 ? '' : 's'} found in the model
                {create.length ? `, ${create.length} to create` : ', nothing to create'}
                {notes.length ? `, ${notes.length} note${notes.length === 1 ? '' : 's'}` : ''}
              </button>
            </td>
          </tr>
          {showResolved && resolved.map(row)}
        </tbody>
      </table>
    </div>
  )
}

/** What the model did to get there (tool calls, timings, tokens): for tuning prompts, tools and models. */
/** An answer as the model writes it: paragraphs, "- " and "1. " lists, **bold** and `code`; the names of elements
 * the assistant looked up are links that select the element (tree, properties, diagram). */
function AnswerText({ text, elements, onSelect }: { text: string; elements?: Record<string, string>; onSelect: (id: string) => void }) {
  const names = Object.keys(elements ?? {}).filter((n) => n.length >= 3).sort((a, b) => b.length - a.length)
  const re = names.length ? new RegExp(names.map((n) => n.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')).join('|'), 'g') : null
  const linked = (t: string, key: string) => {
    if (!re) return [t]
    const out: React.ReactNode[] = []
    let last = 0
    for (const m of t.matchAll(re)) {
      if (m.index > last) out.push(t.slice(last, m.index))
      const id = elements![m[0]]
      out.push(<button key={`${key}-${m.index}`} className="link element" title="Select in the model" onClick={() => onSelect(id)}>{m[0]}</button>)
      last = m.index + m[0].length
    }
    if (last < t.length) out.push(t.slice(last))
    return out
  }
  const inline = (t: string, key: string) =>
    t.split(/(\*\*[^*]+\*\*|`[^`]+`|(?<![\w*])\*[^*\s][^*]*\*(?![\w*]))/g).map((part, j) =>
      part.startsWith('**') && part.endsWith('**') && part.length > 4 ? <strong key={j}>{linked(part.slice(2, -2), `${key}-${j}`)}</strong>
        : part.startsWith('`') && part.endsWith('`') && part.length > 2 ? <code key={j}>{part.slice(1, -1)}</code>
          : part.startsWith('*') && part.endsWith('*') && part.length > 2 ? <em key={j}>{linked(part.slice(1, -1), `${key}-${j}`)}</em>
            : <span key={j}>{linked(part, `${key}-${j}`)}</span>)
  const cells = (line: string) => line.trim().replace(/^\||\|$/g, '').split('|').map((c) => c.trim())
  const blocks: { list?: 'ul' | 'ol' | 'table'; lines: string[] }[] = []
  for (const raw of text.split('\n')) {
    const line = raw.trimEnd()
    const item = /^\s*(?:[-*•]|\d+[.)])\s+/.exec(line)
    const kind = /^\s*\|.*\|\s*$/.test(line) ? 'table' : item ? (/^\s*\d/.test(line) ? 'ol' : 'ul') : undefined
    const cur = blocks[blocks.length - 1]
    if (!line.trim()) { blocks.push({ lines: [] }); continue }
    if (kind === 'table' && /^[\s|:-]+$/.test(line)) continue // the header's separator row
    const body = kind === 'table' ? line : item ? line.slice(item[0].length) : line.replace(/^#+\s+/, '')
    if (cur && cur.list === kind && (kind || cur.lines.length)) cur.lines.push(body)
    else blocks.push({ list: kind, lines: [body] })
  }
  return (
    <div className="answer-text">
      {blocks.filter((b) => b.lines.length).map((b, i) =>
        b.list === 'ul' ? <ul key={i}>{b.lines.map((l, j) => <li key={j}>{inline(l, `${i}-${j}`)}</li>)}</ul>
          : b.list === 'ol' ? <ol key={i}>{b.lines.map((l, j) => <li key={j}>{inline(l, `${i}-${j}`)}</li>)}</ol>
            : b.list === 'table' ? (
              <table key={i}>
                <thead><tr>{cells(b.lines[0]).map((c, k) => <th key={k}>{inline(c, `${i}-h${k}`)}</th>)}</tr></thead>
                <tbody>{b.lines.slice(1).map((l, j) => <tr key={j}>{cells(l).map((c, k) => <td key={k}>{inline(c, `${i}-${j}-${k}`)}</td>)}</tr>)}</tbody>
              </table>
            )
              : <p key={i}>{b.lines.map((l, j) => <span key={j}>{j > 0 && <br />}{inline(l, `${i}-${j}`)}</span>)}</p>)}
    </div>
  )
}

function Trace({ res }: { res: AgentPlanResult }) {
  const [open, setOpen] = useState(false)
  if (!res.trace?.length) return null
  const u = res.usage ?? {}
  return (
    <div className="trace">
      <button className="plain small" onClick={() => setOpen(!open)}>
        {open ? <ChevronDown size={12} /> : <ChevronRight size={12} />} {res.trace.length} turn{res.trace.length === 1 ? '' : 's'}
        {'seconds' in res ? ` · ${res.seconds}s` : ''} · {(u.prompt_tokens ?? 0) + (u.completion_tokens ?? 0)} tokens{res.model ? ` · ${res.model}` : ''}
      </button>
      {open && (
        <ol className="trace-turns">
          {res.trace.map((t) => (
            <li key={t.turn}>
              <span className="muted">{t.llm_s}s{t.out ? ` · ${t.out} tok` : ''}</span>{' '}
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
