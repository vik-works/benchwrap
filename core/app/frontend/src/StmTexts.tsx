// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

import { useEffect, useMemo, useRef, useState } from 'react'
import { ArrowRight } from 'lucide-react'
import { api, type Ref, type StmCandidate, type StmEdit, type StmPart, type StmText, type StmTexts as Data, type StmTransition } from './api'
import { ExprField } from './ExprField'
import { Icon } from './Icon'
import { Section } from './Section'
import { candidatesByName } from './stmtext'

/** The metaclasses that get the section (feature "stmTexts"). */
export const STM_METACLASSES = new Set(['Transition', 'State'])

type Props = {
  id: string
  /** the element's version: a change (anyone's) re-reads the texts */
  version: number
  /** read-only resource, someone else's lease */
  readOnly: boolean
  onSelect: (id: string) => void
}

/**
 * "Transition" / "State" at the top of the properties: source → target, then trigger, guard and effect (a State: entry,
 * do, exit and its internal transitions) as expression fields, coloured like the diagram and edited in place with
 * completion of the names the state machine knows (/api/stmTexts).
 */
export function StmTexts({ id, version, readOnly, onSelect }: Props) {
  const [data, setData] = useState<Data | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [msg, setMsg] = useState<string | null>(null)
  const candidates = useRef<StmCandidate[]>([])
  const editors = useRef(new Map<string, number>()) // element id -> open editors (one lease per element)

  useEffect(() => {
    let live = true
    api
      .stmTexts(id)
      .then((d) => {
        if (!live) return
        if (d.candidates) candidates.current = d.candidates
        setData(d)
        setError(null)
      })
      .catch((e) => live && setError(String(e.message ?? e)))
    return () => {
      live = false
    }
  }, [id, version])

  // leases: kept alive while editing, released when the last editor of an element closes or the section goes
  useEffect(() => {
    const t = window.setInterval(() => editors.current.forEach((n, el) => n > 0 && api.lock(el, 'texts').catch(() => {})), 10000)
    const open = editors.current
    return () => {
      window.clearInterval(t)
      open.forEach((n, el) => n > 0 && api.unlock(el).catch(() => {}))
      open.clear()
    }
  }, [id])

  const byName = useMemo(() => candidatesByName(data?.candidates ?? candidates.current), [data])
  if (error) return <div className="error pad small">{error}</div>
  if (!data) return null
  const cands = data.candidates ?? candidates.current
  const editable = !readOnly && !data.readOnly

  const field = (el: string, part: StmPart, value: StmText, placeholder: string, opts: { kind?: StmEdit['kind']; locked?: boolean } = {}) => (
    <ExprField
      key={`${el}:${part}`}
      value={value}
      candidates={cands}
      byName={byName}
      editable={editable && !opts.locked}
      placeholder={placeholder}
      onSelect={onSelect}
      onStart={async () => {
        setMsg(null)
        const r = await api.lock(el, part).catch(() => ({ locked: false, holder: undefined }))
        if (!r.locked) {
          setMsg(`${r.holder?.user ?? 'Someone'} is editing ${r.holder?.feature ?? 'this element'}`)
          return false
        }
        editors.current.set(el, (editors.current.get(el) ?? 0) + 1)
        return true
      }}
      onEnd={() => {
        const n = (editors.current.get(el) ?? 1) - 1
        editors.current.set(el, n)
        if (n <= 0) api.unlock(el).catch(() => {})
      }}
      onSave={async (edit) => {
        try {
          const r = await api.stmTextsSet(el, { [part]: opts.kind && edit.text ? { ...edit, kind: opts.kind } : edit })
          if (el === id) setData({ ...r, candidates: cands })
          else api.stmTexts(id).then((d) => setData({ ...d, candidates: d.candidates ?? cands })).catch(() => {})
          return null
        } catch (e) {
          return String((e as Error).message ?? e)
        }
      }}
    />
  )

  const transitionFields = (t: StmTransition) => {
    const fixedKind = t.trigger.kind === 'time' || t.trigger.kind === 'call' || t.trigger.kind === 'other'
    return (
      <div className="stm-grid">
        <div className="stm-label">
          Trigger
          {t.trigger.kind !== 'change' && t.trigger.kind !== 'none' && <span className="tag">{t.trigger.kind}</span>}
          {!!t.trigger.more && <span className="tag" title="more triggers: only the first is shown">+{t.trigger.more}</span>}
        </div>
        {field(t.id, 'trigger', t.trigger, 'add a trigger (a change expression, or a signal)', { locked: fixedKind || !!t.trigger.more })}
        <div className="stm-label">Guard</div>
        {field(t.id, 'guard', t.guard, 'add a guard')}
        <div className="stm-label">Effect</div>
        {field(t.id, 'effect', t.effect, 'add an effect')}
      </div>
    )
  }

  return (
    <Section id="stm" title={data.kind === 'transition' ? (data.internal ? 'Internal transition' : 'Transition') : 'State'}>
      {msg && <div className="lock-banner error-banner">{msg}</div>}
      {data.kind === 'transition' ? (
        <>
          <div className="stm-ends">
            <End r={data.source} onSelect={onSelect} />
            <ArrowRight size={13} className="dim" />
            <End r={data.target} onSelect={onSelect} />
          </div>
          {transitionFields(data)}
        </>
      ) : (
        <>
          <div className="stm-grid">
            <div className="stm-label">Entry</div>
            {field(data.id, 'entry', data.entry, 'add an entry behaviour')}
            <div className="stm-label">Do</div>
            {field(data.id, 'do', data.do, 'add a do activity')}
            <div className="stm-label">Exit</div>
            {field(data.id, 'exit', data.exit, 'add an exit behaviour')}
          </div>
          {data.internal.length > 0 && (
            <div className="stm-internal">
              <div className="stm-sub">Internal transitions</div>
              {data.internal.map((t) => (
                <div key={t.id} className="stm-int">
                  <a className="stm-int-head" onClick={() => onSelect(t.id)} title="select this internal transition">
                    {t.trigger.text || t.guard.text ? `${t.trigger.text}${t.guard.text ? ` [${t.guard.text}]` : ''}` : 'internal transition'}
                  </a>
                  {transitionFields(t)}
                </div>
              ))}
            </div>
          )}
        </>
      )}
    </Section>
  )
}

function End({ r, onSelect }: { r: Ref | null; onSelect: (id: string) => void }) {
  if (!r) return <span className="dim">?</span>
  return (
    <span className="chip" onClick={() => onSelect(r.id)} title={`${r.type} — select`}>
      <Icon k={r.icon} type={r.type} />
      {r.name || <i>{r.type}</i>}
    </span>
  )
}
