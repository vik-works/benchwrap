// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import { Check, ChevronRight, Lock } from 'lucide-react'
import { apiUrl } from './base'
import { isCoarse } from './mobile'
import { api, type ToolMenuItem, type MenuRunResult, type MenuTarget } from './api'

export type MenuRequest = { x: number; y: number; title: string; target: MenuTarget }
/** the browser's own entries, above Capella's (e.g. "Copy link") */
export type ExtraItem = { label: string; icon?: React.ReactNode; onPick: () => void }

type Props = MenuRequest & {
  extra?: ExtraItem[]
  /** the tool's name, for the notes and tips ("Capella", "Papyrus") */
  toolName?: string
  onPick: (path: string[], item: ToolMenuItem) => void
  onClose: () => void
}

const desktopTip = (tool: string) => `Opens a ${tool} dialog or view: needs a desktop ${tool} session (not in the browser yet)`
const offTip = (tool: string) => `${tool} has this disabled here`
/** when a finger last touched a menu: the browser then also sends emulated mouse hovers, which must not open submenus */
let touchedAt = 0

/**
 * Capella's own context menu for a tree element or a diagram view, as the puppet reads it from the real workbench:
 * same items, same order, same enablement. What the browser can't do yet stays visible, greyed, with a lock.
 */
export function ContextMenu({ x, y, title, target, extra, toolName = 'Capella', onPick, onClose }: Props) {
  const [items, setItems] = useState<ToolMenuItem[] | null>(null)
  const [err, setErr] = useState<string | null>(null)
  const box = useRef<HTMLDivElement>(null)
  const [pos, setPos] = useState({ left: x, top: y })

  useEffect(() => {
    let cancelled = false
    api
      .menu(target)
      .then((r) => !cancelled && setItems(r.items))
      .catch((e) => !cancelled && setErr(String(e).replace(/^Error: /, '')))
    return () => {
      cancelled = true
    }
  }, [target])

  useEffect(() => {
    // touch: the long press that opened it may still send its emulated mouse events; ignore those
    const since = Date.now()
    const coarse = isCoarse()
    const down = (e: MouseEvent) => {
      if (coarse && Date.now() - since < 500) return
      if (box.current && !box.current.contains(e.target as Node)) onClose()
    }
    const key = (e: KeyboardEvent) => e.key === 'Escape' && onClose()
    window.addEventListener('mousedown', down, true)
    window.addEventListener('keydown', key)
    return () => {
      window.removeEventListener('mousedown', down, true)
      window.removeEventListener('keydown', key)
    }
  }, [onClose])

  // keep it on screen
  useLayoutEffect(() => {
    const r = box.current?.getBoundingClientRect()
    if (!r) return
    setPos({ left: Math.max(4, Math.min(x, window.innerWidth - r.width - 6)), top: Math.max(4, Math.min(y, window.innerHeight - r.height - 6)) })
  }, [x, y, items, err])

  return (
    <div
      className="cmenu cmenu-root"
      ref={box}
      style={pos}
      onContextMenu={(e) => e.preventDefault()}
      onPointerDownCapture={(e) => e.pointerType === 'touch' && (touchedAt = Date.now())}
    >
      <div className="cmenu-title" title={title}>{title}</div>
      {!!extra?.length && (
        <ul className="cmenu-list cmenu-extra">
          {extra.map((it) => (
            <li
              key={it.label}
              className="cmenu-item"
              onClick={(e) => {
                e.stopPropagation()
                onClose()
                it.onPick()
              }}
            >
              <span className="cmenu-check">{it.icon}</span>
              <span className="cmenu-label">{it.label}</span>
            </li>
          ))}
          <li className="cmenu-sep" />
        </ul>
      )}
      {err && <div className="cmenu-note error">{err}</div>}
      {!items && !err && <div className="cmenu-note muted">asking {toolName}…</div>}
      {items && <MenuList items={items} path={[]} tool={toolName} onPick={onPick} />}
    </div>
  )
}

function MenuList({ items, path, tool, onPick }: { items: ToolMenuItem[]; path: string[]; tool: string; onPick: Props['onPick'] }) {
  const [open, setOpen] = useState<string | null>(null)
  return (
    <ul className="cmenu-list">
      {items.map((it, i) =>
        it.sep ? (
          <li key={i} className="cmenu-sep" />
        ) : (
          <Item key={it.label + i} it={it} path={[...path, it.label]} tool={tool} open={open === it.label} setOpen={setOpen} onPick={onPick} />
        ),
      )}
    </ul>
  )
}

function Item({ it, path, tool, open, setOpen, onPick }: { it: ToolMenuItem; path: string[]; tool: string; open: boolean; setOpen: (l: string | null) => void; onPick: Props['onPick'] }) {
  const desktop = it.mode === 'desktop'
  const usable = it.enabled && !desktop
  const sub = !!it.children?.length
  return (
    <li
      className={'cmenu-item' + (usable ? '' : ' off') + (desktop ? ' desktop' : '') + (open ? ' open' : '')}
      title={desktop ? desktopTip(tool) : !it.enabled ? offTip(tool) : undefined}
      // hover opens submenus for a mouse only: on touch the tap that emulates the hover would close it again
      onPointerEnter={(e) => e.pointerType === 'mouse' && Date.now() - touchedAt > 1500 && setOpen(sub && it.enabled ? it.label : null)}
      onClick={(e) => {
        e.stopPropagation()
        if (sub) setOpen(open ? null : it.label)
        else if (usable) onPick(path, it)
      }}
    >
      <span className="cmenu-check">{it.checked ? <Check size={12} /> : it.icon ? <img src={apiUrl(`/api/icon/${it.icon}`)} alt="" width={16} height={16} /> : null}</span>
      <span className="cmenu-label">{it.label}</span>
      {desktop && <Lock size={11} className="cmenu-lock" />}
      {sub && <ChevronRight size={13} className="cmenu-more" />}
      {sub && open && <SubMenu items={it.children!} path={path} tool={tool} onPick={onPick} />}
    </li>
  )
}

function SubMenu({ items, path, tool, onPick }: { items: ToolMenuItem[]; path: string[]; tool: string; onPick: Props['onPick'] }) {
  const ref = useRef<HTMLDivElement>(null)
  const [flip, setFlip] = useState({ x: false, dy: 0 })
  useLayoutEffect(() => {
    const r = ref.current?.getBoundingClientRect()
    if (!r) return
    setFlip({ x: r.right > window.innerWidth - 4, dy: Math.min(0, window.innerHeight - 6 - r.bottom) })
  }, [])
  return (
    <div ref={ref} className={'cmenu cmenu-sub' + (flip.x ? ' flip' : '')} style={{ marginTop: flip.dy }} onClick={(e) => e.stopPropagation()}>
      <MenuList items={items} path={path} tool={tool} onPick={onPick} />
    </div>
  )
}

/** What a run reported, as one status line (a dialog the tool opened was cancelled: say so). */
export function describeRun(path: string[], r: MenuRunResult, toolName = 'Capella'): string {
  const what = path.join(' ▸ ')
  const dialogs = (r.interactions ?? []).filter((i) => i.type === 'dialog') as { title?: string }[]
  if (dialogs.length) return `${what}: ${toolName} opened “${dialogs[0].title ?? 'a dialog'}”, which the browser can't answer yet; cancelled`
  if (r.created?.length) return `${what}: created ${r.created.length === 1 ? 'one element' : `${r.created.length} elements`}`
  return r.changed ? `${what}: done` : `${what}: nothing changed`
}
