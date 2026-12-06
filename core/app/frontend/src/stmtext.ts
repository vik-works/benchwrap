// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

import type { StmCandidate } from './api'

/**
 * State machine texts (EULYNX trigger, guard, effect, entry/do/exit) split into coloured tokens, by the rules the Papyrus
 * puppet paints its diagram labels with (ColouredLabel.java): references blue, string literals red and TRUE/FALSE
 * purple in the monospaced font, operators in the monospaced font, the rest plain. Here also: names that are no
 * reference but exactly one candidate's name ("name", linked on save) and names nobody knows ("unknown").
 */

/** A reference while editing: the name it had when made (it is valid while the text at its place still is that name). */
export type EditRef = { start: number; length: number; id: string; name: string }

export type TokenKind = 'ref' | 'name' | 'unknown' | 'literal' | 'bool' | 'op' | 'keyword' | 'number' | 'plain'
export type Token = { start: number; end: number; text: string; kind: TokenKind; ref?: EditRef; candidate?: StmCandidate }

const TOKEN = /[ \t]+|\n|:=|<>|<=|>=|==|!=|&&|\|\||[\p{L}\p{N}_]+|./gu
const OPERATORS = new Set([':=', '<>', '<=', '>=', '==', '!=', '&&', '||', '=', '<', '>', 'AND', 'OR', 'NOT', 'XOR'])
const BOOLS = new Set(['TRUE', 'FALSE', 'true', 'false'])
/** words of the notation itself, never names */
const KEYWORDS = new Set(['else', 'when', 'after', 'at', 'all', 'entry', 'exit', 'do', 'mod', 'div', 'MOD', 'DIV'])
const WORD = /^[\p{L}_][\p{L}\p{N}_]*$/u
const NUMBER = /^\p{N}[\p{N}_]*$/u
export const WORD_CHAR = /[\p{L}\p{N}_]/u

export function candidatesByName(cs: StmCandidate[] | undefined): Map<string, StmCandidate[]> {
  const m = new Map<string, StmCandidate[]>()
  for (const c of cs ?? []) m.set(c.name, [...(m.get(c.name) ?? []), c])
  return m
}

/** The references still valid: the text at their place is their element's name; sorted, no overlaps. */
export function validRefs(text: string, refs: EditRef[]): EditRef[] {
  const out: EditRef[] = []
  let pos = 0
  for (const r of [...refs].sort((a, b) => a.start - b.start)) {
    if (r.start < pos || r.length <= 0 || text.slice(r.start, r.start + r.length) !== r.name) continue
    // whole words only: "Mem_Set_Aspect2" does not contain a reference to Mem_Set_Aspect
    if ((r.start > 0 && WORD_CHAR.test(text[r.start - 1])) || WORD_CHAR.test(text[r.start + r.length] ?? '')) continue
    out.push(r)
    pos = r.start + r.length
  }
  return out
}

export function tokenize(text: string, refs: EditRef[], byName: Map<string, StmCandidate[]>): Token[] {
  const valid = validRefs(text, refs)
  const out: Token[] = []
  let literal = false
  let ri = 0
  TOKEN.lastIndex = 0
  for (let m = TOKEN.exec(text); m; m = TOKEN.exec(text)) {
    const start = m.index
    const t = m[0]
    while (ri < valid.length && valid[ri].start + valid[ri].length <= start) ri++
    const r = valid[ri]
    if (!literal && r && r.start <= start) {
      const end = r.start + r.length
      if (r.start === start) out.push({ start, end, text: text.slice(start, end), kind: 'ref', ref: r })
      TOKEN.lastIndex = Math.max(TOKEN.lastIndex, end)
      continue
    }
    let kind: TokenKind = 'plain'
    if (t === '"') {
      kind = 'literal'
      literal = !literal
    } else if (literal) kind = t === '\n' ? 'plain' : 'literal'
    else if (BOOLS.has(t)) kind = 'bool'
    else if (OPERATORS.has(t)) kind = 'op'
    else if (KEYWORDS.has(t)) kind = 'keyword'
    else if (NUMBER.test(t)) kind = 'number'
    else if (WORD.test(t)) kind = byName.has(t) ? 'name' : 'unknown'
    const tok: Token = { start, end: start + t.length, text: t, kind }
    if (kind === 'name') tok.candidate = byName.get(t)![0]
    out.push(tok)
  }
  // blanks between two runs of one monospaced kind belong to them (one stretch, as on the diagram)
  for (let i = 1; i + 1 < out.length; i++) {
    const k = out[i - 1].kind
    if (/^[ \t]+$/.test(out[i].text) && out[i].kind === 'plain' && k === out[i + 1].kind && (k === 'op' || k === 'literal' || k === 'bool')) out[i].kind = k
  }
  return out
}

/**
 * The references to save: the valid ones, plus a reference for every name that is exactly one candidate's name and
 * not referenced yet (typed instead of picked).
 */
export function refsToSave(text: string, refs: EditRef[], byName: Map<string, StmCandidate[]>): { start: number; length: number; id: string }[] {
  const out: { start: number; length: number; id: string }[] = []
  for (const t of tokenize(text, refs, byName)) {
    if (t.kind === 'ref' && t.ref) out.push({ start: t.start, length: t.end - t.start, id: t.ref.id })
    else if (t.kind === 'name' && byName.get(t.text)?.length === 1) out.push({ start: t.start, length: t.end - t.start, id: t.candidate!.id })
  }
  return out
}

/** References after the text changed from `before` to `after` (one contiguous change, as typing makes). */
export function shiftRefs(before: string, after: string, refs: EditRef[]): EditRef[] {
  let p = 0
  const max = Math.min(before.length, after.length)
  while (p < max && before[p] === after[p]) p++
  let s = 0
  while (s < max - p && before[before.length - 1 - s] === after[after.length - 1 - s]) s++
  const oldEnd = before.length - s
  const delta = after.length - before.length
  const out: EditRef[] = []
  for (const r of refs) {
    const end = r.start + r.length
    if (end <= p) out.push(r)
    else if (r.start >= oldEnd) out.push({ ...r, start: r.start + delta })
    else if (r.start <= p && end >= oldEnd) out.push({ ...r, length: r.length + delta }) // edited inside: valid again only if it is the name again
  }
  return out
}

/** The word around the caret: [start, end) and the part before the caret; null inside a string literal. */
export function wordAt(text: string, caret: number): { start: number; end: number; prefix: string } | null {
  let quotes = 0
  for (let i = 0; i < caret; i++) if (text[i] === '"') quotes++
  if (quotes % 2) return null
  let a = caret
  while (a > 0 && WORD_CHAR.test(text[a - 1])) a--
  let b = caret
  while (b < text.length && WORD_CHAR.test(text[b])) b++
  return { start: a, end: b, prefix: text.slice(a, caret) }
}

/** Candidates for a prefix: names starting with it first, then names containing it. */
export function complete(cs: StmCandidate[], prefix: string, max = 60): StmCandidate[] {
  const p = prefix.toLowerCase()
  const starts: StmCandidate[] = []
  const has: StmCandidate[] = []
  for (const c of cs) {
    const n = c.name.toLowerCase()
    if (n.startsWith(p)) starts.push(c)
    else if (p && n.includes(p)) has.push(c)
  }
  return [...starts, ...has].slice(0, max)
}
