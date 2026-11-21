// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

import { Fragment, useEffect, useMemo, useRef, useState } from 'react'
import { Check, Copy, ListOrdered, TriangleAlert } from 'lucide-react'
import { api, type ScenarioLifeline, type ScenarioOutline as Outline, type ScenarioRow } from './api'

type Props = {
  uid: string
  version: number
  selectedId: string | null
  onSelect: (semanticId: string) => void
}

type MessageRow = Extract<ScenarioRow, { k: 'message' }>
type Visible = { row: ScenarioRow; n: number | null; bars: Set<number> }

const ARROW: Record<MessageRow['kind'], string> = { call: '⇒', async: '→', reply: '⇠', create: '→ new', delete: '→ ✕', timer: '↻', unset: '→' }
const KIND_TITLE: Record<MessageRow['kind'], string> = {
  call: 'synchronous call',
  async: 'asynchronous message',
  reply: 'reply',
  create: 'create message',
  delete: 'delete message',
  timer: 'timer',
  unset: 'message',
}

/**
 * A scenario diagram read as its step list: Capella's own ordered lists (lifelines left to right, events top to
 * bottom), which the diagram's layout is computed from. Read only for now; rows select what they show.
 */
export function ScenarioOutline({ uid, version, selectedId, onSelect }: Props) {
  const [o, setO] = useState<Outline | null>(null)
  const [err, setErr] = useState<string | null>(null)
  const [asText, setAsText] = useState(() => localStorage.getItem('puppet.steps.text') === '1')
  const [copied, setCopied] = useState(false)
  const box = useRef<HTMLDivElement>(null)

  useEffect(() => {
    let cancelled = false
    setErr(null)
    api
      .scenario(uid)
      .then((r) => !cancelled && setO(r))
      .catch((e) => !cancelled && setErr(String(e)))
    return () => {
      cancelled = true
    }
  }, [uid, version])

  // rows to show (execution ends fold into the lane bars), with message numbers and the lanes busy at each row
  const visible = useMemo<Visible[]>(() => {
    if (!o) return []
    const active = new Map<number, number>()
    const out: Visible[] = []
    let n = 0
    for (const r of o.rows) {
      if (r.k === 'end' || r.k === 'start') {
        if (r.lifeline == null) continue
        active.set(r.lifeline, Math.max(0, (active.get(r.lifeline) ?? 0) + (r.k === 'end' ? -1 : 1)))
        continue
      }
      if (r.k === 'message') {
        for (const c of r.closes ?? []) if (c.lifeline != null) active.set(c.lifeline, Math.max(0, (active.get(c.lifeline) ?? 0) - 1))
        for (const op of r.opens ?? []) if (op.lifeline != null) active.set(op.lifeline, (active.get(op.lifeline) ?? 0) + 1)
      }
      const bars = new Set([...active].filter(([, c]) => c > 0).map(([l]) => l))
      if (r.k === 'message') for (const c of r.closes ?? []) if (c.lifeline != null) bars.add(c.lifeline)
      out.push({ row: r, n: r.k === 'message' ? ++n : null, bars })
    }
    return out
  }, [o])

  const numberOf = useMemo(() => new Map(visible.filter((v) => v.n).map((v) => [v.row.id, v.n!])), [visible])
  const text = useMemo(() => (o ? toText(o) : ''), [o])

  useEffect(() => {
    if (!selectedId || !box.current) return
    const el = box.current.querySelector(`[data-ids~="${CSS.escape(selectedId)}"]`)
    el?.scrollIntoView({ block: 'nearest' })
  }, [selectedId, visible, asText])

  const setText = (v: boolean) => {
    setAsText(v)
    try {
      localStorage.setItem('puppet.steps.text', v ? '1' : '0')
    } catch {
      /* private mode */
    }
  }

  if (err)
    return (
      <div className="steps">
        <div className="steps-warn">
          <TriangleAlert size={13} />
          {/404/.test(err)
            ? 'The step outline needs the updated puppet and backend: restart them to enable it.'
            : err}
        </div>
      </div>
    )
  if (!o) return <div className="steps"><div className="muted small">reading the scenario…</div></div>

  const L = o.lifelines
  const laneW = Math.max(7, Math.min(14, Math.floor(130 / Math.max(1, L.length))))
  const name = (i: number | null) => (i == null ? '?' : (L[i]?.name ?? `#${i + 1}`))

  return (
    <div className="steps" ref={box}>
      <div className="steps-head">
        <ListOrdered size={15} />
        <span className="steps-title" title={o.name}>
          {o.messages} message{o.messages === 1 ? '' : 's'} · {L.length} lifelines
        </span>
        <span className="seg">
          <button className={asText ? '' : 'on'} onClick={() => setText(false)}>Steps</button>
          <button className={asText ? 'on' : ''} onClick={() => setText(true)}>Text</button>
        </span>
      </div>
      {o.unmapped.length > 0 && (
        <div className="steps-warn">
          <TriangleAlert size={13} /> {o.unmapped.length} element{o.unmapped.length === 1 ? '' : 's'} not placed in the order:{' '}
          {o.unmapped.map((u) => u.name || u.what).join(', ')}
        </div>
      )}

      {asText ? (
        <div className="steps-text">
          <button
            className="icon-btn steps-copy"
            onClick={() => {
              navigator.clipboard?.writeText(text).then(() => {
                setCopied(true)
                setTimeout(() => setCopied(false), 1200)
              })
            }}
            title="Copy the text form"
          >
            {copied ? <Check size={13} /> : <Copy size={13} />}
          </button>
          <pre>{text}</pre>
        </div>
      ) : (
        <>
          <div className="steps-lanes">
            {L.map((l) => (
              <button
                key={l.id}
                className={'lane-chip' + (selectedId && (l.id === selectedId || l.instance?.id === selectedId) ? ' on' : '')}
                data-ids={`${l.id} ${l.instance?.id ?? ''}`}
                onClick={() => onSelect(l.id)}
                title={`${l.name}${l.type ? ` : ${l.type.name}` : ''} (${l.instance?.type ?? 'lifeline'})`}
              >
                <i style={{ background: laneColor(l.index) }} />
                {l.name}
              </button>
            ))}
          </div>
          {o.precondition && <div className="steps-cond"><b>Before</b> {o.precondition}</div>}
          <div className="steps-rows">
            {visible.map(({ row: r, n, bars }, i) => (
              <Fragment key={r.id + ':' + i}>
                <StepRow r={r} n={n} bars={bars} lanes={L} laneW={laneW} name={name} numberOf={numberOf} selectedId={selectedId} onSelect={onSelect} />
              </Fragment>
            ))}
            {visible.length === 0 && <div className="muted small">no events yet</div>}
          </div>
          {o.postcondition && <div className="steps-cond"><b>After</b> {o.postcondition}</div>}
        </>
      )}
    </div>
  )
}

function StepRow(p: {
  r: ScenarioRow
  n: number | null
  bars: Set<number>
  lanes: ScenarioLifeline[]
  laneW: number
  name: (i: number | null) => string
  numberOf: Map<string, number>
  selectedId: string | null
  onSelect: (id: string) => void
}) {
  const { r, n, bars, lanes, laneW, name, numberOf, selectedId, onSelect } = p
  const indent = { paddingLeft: 6 + 12 * r.depth }
  const gutter = <Gutter r={r} bars={bars} lanes={lanes.length} laneW={laneW} />

  if (r.k === 'open' || r.k === 'operand' || r.k === 'close') {
    const sel = selectedId === r.id || (r.k === 'operand' && selectedId === r.of)
    return (
      <div
        className={`step frag frag-${r.k}` + (sel ? ' on' : '')}
        data-ids={r.id}
        onClick={r.k === 'close' ? undefined : () => onSelect(r.k === 'operand' && r.of ? r.of : r.id)}
      >
        {gutter}
        <div className="step-body" style={indent}>
          {r.k === 'open' && (
            <>
              <span className="op">{r.op}</span>
              {r.name && r.name !== 'combined fragment' && <span className="muted"> {r.name}</span>}
            </>
          )}
          {r.k === 'operand' && <span className="guard">{r.guard ? `[${r.guard}]` : <span className="muted">[no guard]</span>}</span>}
          {r.k === 'close' && <span className="muted">end</span>}
        </div>
      </div>
    )
  }

  if (r.k === 'ref') {
    return (
      <div className={'step' + (selectedId === r.id ? ' on' : '')} data-ids={r.id} onClick={() => onSelect(r.id)}>
        {gutter}
        <div className="step-body" style={indent}>
          <span className="op">ref</span> {r.scenario?.name ?? r.name}
        </div>
      </div>
    )
  }

  if (r.k === 'state') {
    const what = r.kind === 'Function' || r.kind?.endsWith('Function') ? 'performs' : r.kind === 'Mode' ? 'is in mode' : 'is in state'
    return (
      <div className={'step' + (selectedId === r.id || selectedId === r.what?.id ? ' on' : '')} data-ids={`${r.id} ${r.what?.id ?? ''}`} onClick={() => onSelect(r.id)}>
        {gutter}
        <div className="step-body" style={indent}>
          <span className="who">{name(r.lifeline)}</span> <span className="muted">{what}</span> <span className="what">{r.what?.name ?? '?'}</span>
        </div>
      </div>
    )
  }

  if (r.k !== 'message') return null
  const ex = r.exchange?.name && r.exchange.name !== r.name ? r.exchange.name : null
  const back = r.returnsTo ? numberOf.get(r.returnsTo) : undefined
  return (
    <div className={'step msg' + (selectedId === r.id || selectedId === r.exchange?.id ? ' on' : '')} data-ids={`${r.id} ${r.exchange?.id ?? ''}`} onClick={() => onSelect(r.id)}>
      {gutter}
      <div className="step-body" style={indent}>
        <span className="num">{n}</span>
        <span className="who">{name(r.from)}</span>{' '}
        <span className={'arrow ' + r.kind} title={KIND_TITLE[r.kind]}>{ARROW[r.kind]}</span>{' '}
        <span className="who">{name(r.to)}</span>
        <div className="what">
          {r.name || <span className="muted">(unnamed)</span>}
          {ex && <span className="muted"> · {ex}</span>}
          {back && <span className="muted"> · returns {back}</span>}
          {r.items.length > 0 && <span className="items"> {r.items.map((it) => it?.name).join(', ')}</span>}
          {!r.exchange && r.kind !== 'reply' && <span className="muted"> · no exchange</span>}
        </div>
      </div>
    </div>
  )
}

/** One lane per lifeline: execution bars, and the message's arrow from sender to receiver. */
function Gutter({ r, bars, lanes, laneW }: { r: ScenarioRow; bars: Set<number>; lanes: number; laneW: number }) {
  const w = lanes * laneW
  const cx = (i: number) => i * laneW + laneW / 2
  const covers = r.k === 'open' || r.k === 'ref' ? new Set(r.covers) : null
  return (
    <svg className="gutter" width={w} height="100%" preserveAspectRatio="none" viewBox={`0 0 ${w} 20`}>
      {Array.from({ length: lanes }, (_, i) => (
        <line key={i} x1={cx(i)} x2={cx(i)} y1={0} y2={20} className={'lane' + (covers?.has(i) ? ' covered' : '')} stroke={laneColor(i)} />
      ))}
      {[...bars].map((i) => (
        <rect key={'b' + i} x={cx(i) - 2.5} y={0} width={5} height={20} fill={laneColor(i)} opacity={0.55} />
      ))}
      {r.k === 'message' && r.from != null && r.to != null && r.from !== r.to && (
        <line x1={cx(r.from)} x2={cx(r.to)} y1={10} y2={10} className={'garrow ' + r.kind} />
      )}
      {r.k === 'message' && r.from != null && r.from === r.to && <circle cx={cx(r.from)} cy={10} r={3} className="garrow" />}
      {r.k === 'message' && r.to != null && <circle cx={cx(r.to)} cy={10} r={2.4} className="ghead" />}
      {r.k === 'state' && r.lifeline != null && <rect x={cx(r.lifeline) - 4} y={6} width={8} height={8} rx={3} className="gstate" />}
    </svg>
  )
}

const PALETTE = ['#2f6fde', '#d9822b', '#1ea05a', '#b04fc4', '#c8382c', '#178a9e', '#8a6d1f', '#5a64d8', '#d4479a', '#5b8a2f']
const laneColor = (i: number) => PALETTE[i % PALETTE.length]

/** A deterministic text form of the outline: one line per event, fragments as indented blocks. */
export function toText(o: Outline): string {
  const alias = o.lifelines.map((_, i) => `L${i + 1}`)
  const q = (s: string | null | undefined) => JSON.stringify(s ?? '')
  const lines: string[] = [`scenario ${q(o.name)} ${o.kind.toLowerCase()}`]
  for (const l of o.lifelines) lines.push(`  lifeline ${alias[l.index]} ${q(l.name)}${l.instance ? `  # ${l.instance.type}${l.type ? ` : ${l.type.name}` : ''}` : ''}`)
  if (o.precondition) lines.push(`  before ${q(o.precondition)}`)
  lines.push('')
  const a = (i: number | null) => (i == null ? '?' : alias[i])
  const ARR: Record<string, string> = { call: '=>', async: '->', reply: '<--', create: '->+', delete: '->x', timer: '->>', unset: '->' }
  let n = 0
  for (const r of o.rows) {
    const pad = '  '.repeat(r.depth)
    switch (r.k) {
      case 'message': {
        n++
        const ex = r.exchange ? (r.exchange.name !== r.name ? `  via ${q(r.exchange.name)}` : '') : r.kind === 'reply' ? '' : '  # no exchange'
        const items = r.items.length ? `  carrying ${r.items.map((i) => q(i?.name)).join(', ')}` : ''
        lines.push(`${pad}${a(r.from)} ${ARR[r.kind]} ${a(r.to)} : ${q(r.name)}${ex}${items}`)
        break
      }
      case 'state':
        lines.push(`${pad}${a(r.lifeline)} ${r.kind === 'Mode' ? 'mode' : r.kind?.endsWith('Function') ? 'does' : 'state'} ${q(r.what?.name)}`)
        break
      case 'open':
        lines.push(`${pad}${r.op} over ${[...r.covers].sort((a, b) => a - b).map((c) => alias[c]).join(' ')}`)
        break
      case 'operand': {
        const first = o.rows.find((x) => x.k === 'operand' && x.of === r.of) === r
        const op = o.rows.find((x) => x.k === 'open' && x.id === r.of)
        const par = op?.k === 'open' && op.op === 'par'
        const word = first ? (par ? 'branch' : 'when') : par ? 'and' : 'else'
        lines.push(`${'  '.repeat(Math.max(0, r.depth))}${word}${r.guard ? ` [${r.guard}]` : ''}`)
        break
      }
      case 'close':
        lines.push(`${pad}end`)
        break
      case 'ref':
        lines.push(`${pad}ref ${q(r.scenario?.name ?? r.name)} over ${[...r.covers].sort((a, b) => a - b).map((c) => alias[c]).join(' ')}`)
        break
    }
  }
  if (o.postcondition) lines.push('', `  after ${q(o.postcondition)}`)
  return lines.join('\n') + '\n'
}
