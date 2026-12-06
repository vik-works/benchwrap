// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

import { useLayoutEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import type { StmCandidate, StmEdit, StmText } from './api'
import { complete, refsToSave, shiftRefs, tokenize, wordAt, type EditRef, type Token } from './stmtext'

type Props = {
  value: StmText
  candidates: StmCandidate[]
  byName: Map<string, StmCandidate[]>
  editable: boolean
  /** what an empty field offers ("add a guard") */
  placeholder: string
  /** the block whose names are known, for the tooltip of an unknown one */
  scope?: string
  onSelect: (id: string) => void
  /** before editing: take the element's lease; false = someone else edits it */
  onStart: () => Promise<boolean>
  /** save (one undo step); resolves to an error message or null */
  onSave: (edit: StmEdit) => Promise<string | null>
  /** the editor closed (saved, cancelled, nothing changed) */
  onEnd: () => void
}

const fromValue = (v: StmText): EditRef[] => v.refs.filter((r) => r.id && r.name).map((r) => ({ start: r.start, length: r.length, id: r.id!, name: r.name! }))

/**
 * A state machine text as an expression: shown coloured like the diagram label (references blue and clickable), edited
 * in place as code (a textarea over a highlighted copy of its text, both monospaced so they line up). While typing a
 * name, a completion list of the candidates (keyboard: ↑ ↓, Enter or Tab picks, Esc closes; Ctrl+Space opens it);
 * a picked name becomes a live reference, kept while the text at its place stays the element's name. Enter or leaving
 * the field saves, Shift+Enter is a new line, Esc cancels.
 */
export function ExprField({ value, candidates, byName, editable, placeholder, scope, onSelect, onStart, onSave, onEnd }: Props) {
  const [editing, setEditing] = useState(false)
  const [text, setText] = useState(value.text)
  const [refs, setRefs] = useState<EditRef[]>(() => fromValue(value))
  const [caret, setCaret] = useState(0)
  const [popup, setPopup] = useState<{ start: number; end: number; items: StmCandidate[]; sel: number } | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const ta = useRef<HTMLTextAreaElement>(null)
  const caretMark = useRef<HTMLSpanElement>(null)
  const pendingCaret = useRef<number | null>(null)
  const [popPos, setPopPos] = useState<{ left: number; top: number } | null>(null)
  const saving = useRef(false)

  // the shown value follows the model while not editing
  const shown = editing ? text : value.text
  const shownRefs = editing ? refs : fromValue(value)
  const tokens = useMemo(() => tokenize(shown, shownRefs, byName), [shown, shownRefs, byName])
  // the word being completed is not "unknown" yet
  const typing = popup?.start
  const unknown = useMemo(() => [...new Set(tokens.filter((t) => t.kind === 'unknown' && t.start !== typing).map((t) => t.text))], [tokens, typing])

  useLayoutEffect(() => {
    if (pendingCaret.current !== null && ta.current) {
      ta.current.setSelectionRange(pendingCaret.current, pendingCaret.current)
      pendingCaret.current = null
    }
    if (popup && caretMark.current) {
      const host = caretMark.current.offsetParent as HTMLElement | null
      const box = caretMark.current.getBoundingClientRect()
      const hb = host?.getBoundingClientRect()
      if (hb) setPopPos({ left: 0, top: box.bottom - hb.top + 2 }) // the field's width: never wider than the panel
    }
  }, [text, popup, caret])

  const start = async () => {
    if (!editable || editing || busy) return
    if (!(await onStart())) return
    setText(value.text)
    setRefs(fromValue(value))
    setError(null)
    setEditing(true)
    pendingCaret.current = value.text.length
    setCaret(value.text.length)
    requestAnimationFrame(() => ta.current?.focus())
  }

  const close = () => {
    setEditing(false)
    setPopup(null)
    onEnd()
  }

  const save = async () => {
    if (saving.current) return // Enter + blur must not send twice
    const trimmed = text.trim()
    const lead = text.length - text.trimStart().length
    const out = refsToSave(text, refs, byName)
      .map((r) => ({ ...r, start: r.start - lead }))
      .filter((r) => r.start >= 0 && r.start + r.length <= trimmed.length)
    const before = value.refs.filter((r) => r.id).map((r) => `${r.start}:${r.length}:${r.id}`).join('\n')
    if (trimmed === value.text && out.map((r) => `${r.start}:${r.length}:${r.id}`).join('\n') === before) {
      close() // nothing changed: no edit, no history entry
      return
    }
    saving.current = true
    setBusy(true)
    const err = await onSave({ text: trimmed, refs: out }).finally(() => {
      saving.current = false
      setBusy(false)
    })
    if (err) setError(err)
    else close()
  }

  const update = (next: string, at: number) => {
    setRefs((rs) => shiftRefs(text, next, rs))
    setText(next)
    setCaret(at)
    const w = wordAt(next, at)
    if (w && w.prefix.length > 0 && at === w.end) {
      const items = complete(candidates, w.prefix)
      setPopup(items.length ? { start: w.start, end: w.end, items, sel: 0 } : null)
    } else setPopup(null)
  }

  const pick = (c: StmCandidate) => {
    if (!popup) return
    const { start: a, end: b } = popup
    const next = text.slice(0, a) + c.name + text.slice(b)
    const moved = shiftRefs(text, next, refs).filter((r) => r.start + r.length <= a || r.start >= a + c.name.length)
    setRefs([...moved, { start: a, length: c.name.length, id: c.id, name: c.name }])
    setText(next)
    setPopup(null)
    pendingCaret.current = a + c.name.length
    setCaret(a + c.name.length)
  }

  const openPopup = () => {
    const at = ta.current?.selectionStart ?? caret
    const w = wordAt(text, at) ?? { start: at, end: at, prefix: '' }
    const items = complete(candidates, w.prefix)
    setCaret(at)
    setPopup(items.length ? { start: w.start, end: w.end, items, sel: 0 } : null)
  }

  if (!editing) {
    const empty = !value.text
    return (
      <div
        className={`expr expr-view${editable ? ' editable-expr' : ''}${empty ? ' empty' : ''}`}
        title={editable ? 'Click to edit' : undefined}
        onClick={() => void start()}
        tabIndex={editable ? 0 : undefined}
        onKeyDown={(e) => {
          if (editable && (e.key === 'Enter' || e.key === 'F2')) {
            e.preventDefault()
            void start()
          }
        }}
      >
        {empty ? <span className="dim">{editable ? placeholder : '—'}</span> : render(tokens, shown, { onSelect, scope, view: true })}
      </div>
    )
  }

  return (
    <div className="expr-edit-wrap">
      <div className={`expr expr-edit${busy ? ' busy' : ''}`}>
        <pre className="expr-hl" aria-hidden>
          {render(tokens, text, { scope, caretAt: popup ? caret : -1, caretRef: caretMark })}
          {'\n'}
        </pre>
        <textarea
          ref={ta}
          className="expr-ta"
          spellCheck={false}
          autoCapitalize="off"
          autoCorrect="off"
          value={text}
          onChange={(e) => update(e.target.value, e.target.selectionStart)}
          onSelect={(e) => setCaret((e.target as HTMLTextAreaElement).selectionStart)}
          onKeyDown={(e) => {
            if (popup) {
              if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
                e.preventDefault()
                const n = popup.items.length
                setPopup({ ...popup, sel: (popup.sel + (e.key === 'ArrowDown' ? 1 : n - 1)) % n })
                return
              }
              if (e.key === 'Enter' || e.key === 'Tab') {
                e.preventDefault()
                pick(popup.items[popup.sel])
                return
              }
              if (e.key === 'Escape') {
                e.preventDefault()
                setPopup(null)
                return
              }
            }
            if (e.key === ' ' && e.ctrlKey) {
              e.preventDefault()
              openPopup()
            } else if (e.key === 'Enter' && !e.shiftKey) {
              e.preventDefault()
              void save()
            } else if (e.key === 'Escape') {
              e.preventDefault()
              close()
            }
          }}
          onBlur={() => {
            setPopup(null)
            if (document.hasFocus()) void save() // a window switch must not save a half-typed text
          }}
        />
        {popup && popPos && (
          <div className="expr-pop" style={{ left: popPos.left, right: 0, top: popPos.top }} onMouseDown={(e) => e.preventDefault()}>
            {popup.items.map((c, i) => (
              <div
                key={c.id}
                className={`expr-opt${i === popup.sel ? ' sel' : ''}`}
                onMouseEnter={() => setPopup({ ...popup, sel: i })}
                onClick={() => pick(c)}
                ref={i === popup.sel ? (el) => el?.scrollIntoView({ block: 'nearest' }) : undefined}
              >
                <span className="expr-opt-name">{c.name}</span>
                <span className="expr-opt-meta">
                  {c.metaclass}
                  {c.type ? ` : ${c.type}` : ''}
                </span>
              </div>
            ))}
          </div>
        )}
      </div>
      <div className="expr-hint small">
        {error ? (
          <span className="error">{error}</span>
        ) : unknown.length ? (
          <span className="expr-unknown-note" title={unknownTip(scope)}>
            unknown: {unknown.join(', ')}
          </span>
        ) : (
          <span className="dim">Enter saves · Shift+Enter new line · Esc cancels · Ctrl+Space names</span>
        )}
      </div>
    </div>
  )
}

const unknownTip = (scope?: string) =>
  `Not a name this state machine knows: no port, property or operation of ${scope ?? 'its block'}, no signal, nothing in “External”`

/** The tokens as spans; in the view, references are links; in the editor, a mark at the caret places the completion list. */
function render(
  tokens: Token[],
  text: string,
  o: { onSelect?: (id: string) => void; scope?: string; view?: boolean; caretAt?: number; caretRef?: React.RefObject<HTMLSpanElement | null> },
): ReactNode[] {
  const out: ReactNode[] = []
  let pos = 0
  const mark = (at: number) => {
    if (o.caretAt === at && o.caretRef) out.push(<span key={`caret${at}`} ref={o.caretRef} className="expr-caret" />)
  }
  for (const t of tokens) {
    if (t.start > pos) out.push(text.slice(pos, t.start))
    if (o.caretAt !== undefined && o.caretAt >= pos && o.caretAt < t.start) mark(o.caretAt)
    const inside = o.caretAt !== undefined && o.caretAt >= t.start && o.caretAt < t.end
    const cls = `x-${t.kind}`
    const tip =
      t.kind === 'ref' && t.ref ? `${t.ref.name} — click to select` : t.kind === 'name' && t.candidate ? `${t.candidate.metaclass} ${t.text}` : t.kind === 'unknown' ? unknownTip(o.scope) : undefined
    const id = t.kind === 'ref' ? t.ref?.id : t.kind === 'name' ? t.candidate?.id : undefined
    const content = inside ? (
      <>
        {t.text.slice(0, o.caretAt! - t.start)}
        <span ref={o.caretRef} className="expr-caret" />
        {t.text.slice(o.caretAt! - t.start)}
      </>
    ) : (
      t.text
    )
    if (o.view && id && o.onSelect) {
      out.push(
        <span
          key={t.start}
          className={`${cls} x-link`}
          title={tip}
          onClick={(e) => {
            e.stopPropagation()
            o.onSelect!(id)
          }}
        >
          {content}
        </span>,
      )
    } else if (t.kind === 'plain' || t.kind === 'number' || t.kind === 'keyword') {
      out.push(<span key={t.start}>{content}</span>)
    } else {
      out.push(
        <span key={t.start} className={cls} title={o.view ? tip : undefined}>
          {content}
        </span>,
      )
    }
    pos = t.end
  }
  if (pos < text.length) out.push(text.slice(pos))
  if (o.caretAt !== undefined && o.caretAt >= pos) mark(o.caretAt)
  return out
}
