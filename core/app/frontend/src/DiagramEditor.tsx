// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

import { useEffect, useRef, useState } from 'react'
import { Check, CheckCheck, EyeOff, Link2, ListOrdered, Palette as PaletteIcon, Trash2, X } from 'lucide-react'
import { api, type DialogItem, type Interaction, type MapElement, type Palette as PaletteData, type PaletteTool, type ToolResult } from './api'
import { DiagramView, type PeerCursor, type PeerMark, type ToolMode } from './DiagramView'
import { Icon } from './Icon'
import { Palette } from './Palette'
import { ScenarioOutline } from './ScenarioOutline'
import { DiagramFilters } from './DiagramFilters'
import { ContextMenu, describeRun, type MenuRequest } from './ContextMenu'
import type { ToolMenuItem } from './api'
import { useTool } from './tool'
import { isMobile, MOBILE_QUERY, useMediaQuery } from './mobile'

type Props = {
  uid: string
  version: number
  selectedId: string | null
  onPick: (el: MapElement | null) => void
  onLoaded?: (info: { ms: string | null; elements: number; ids: Set<string> }) => void
  peers?: PeerMark[]
  cursors?: PeerCursor[]
  onCursor?: (x: number | null, y: number | null) => void
  /** an edit went through (or failed): message for the status line; the diagram is re-rendered */
  onChanged: (msg: string) => void
  /** select (and reveal) what an edit created */
  onSelect: (semanticId: string) => void
  editable: boolean
  /**
   * Sequence diagrams: vertical position is event order, so only the safe subset is offered (notes, rename, delete
   * from the model; the puppet re-runs Sirius' sequence layout after each change). No palette tools, moves or drops.
   */
  sequence?: boolean
  /** extra diagram actions (auto layout, route edges) for the diagram toolbar */
  actions?: React.ReactNode
  /** context menu ▸ New ▸ <kind>: create that representation on the element (and open it) */
  onNewDiagram?: (semanticId: string, kind: string) => void
  /** diagram name, for the context menu's title on the background */
  name?: string
  /** centre this model element's view once (a deep link's ?sel=) */
  focus?: { id: string; nonce: number } | null
  /** context menu ▸ Copy link: to this element on this diagram (null = the diagram itself) */
  onCopyLink?: (semanticId: string | null) => void
  /** what the user sees of the diagram (the assistant's context) */
  onSeen?: (s: { inView: string[] | null; selected: string[] }) => void
  /** the diagram could not be loaded (e.g. it is gone) */
  onLoadError?: (error: string) => void
}

/** Not a Sirius tool: a GMF note, available on every diagram (like the desktop palette's Note). */
const NOTE_TOOL: PaletteTool = { name: '__note', label: 'Note', kind: 'note', group: null, enabled: true, icon: null, doc: 'A free-text note on the diagram (not part of the model)' }

type TransferDialog = { tool: PaletteTool; body: Record<string, unknown>; title: string; available: DialogItem[]; shown: DialogItem[] }
/** Capella's selection dialog ("which function / exchange?"): answered with pick= ids, not show / hide */
type SelectDialog = { tool: PaletteTool; body: Record<string, unknown>; title: string; available: DialogItem[] }

/** The diagram plus Capella's palette: every gesture becomes one Sirius tool run (or move / rename / delete). */
export function DiagramEditor(props: Props) {
  const { uid, onChanged, onSelect, editable } = props
  // optional parts of the puppet contract (its /capabilities): what this diagram editor may offer
  const toolInfo = useTool()
  const has = toolInfo.has
  const full = editable && !props.sequence
  const canPalette = full && has('palette')
  const canNotes = editable && has('notes')
  const paletteAvailable = canPalette || canNotes
  const [palette, setPalette] = useState<PaletteData | null>(null)
  const [paletteErr, setPaletteErr] = useState<string | null>(null)
  const mobile = useMediaQuery(MOBILE_QUERY)
  // shown unless hidden before; on a phone it starts hidden (it is a sheet over the diagram there)
  const [showPalette, setShowPalette] = useState(() => {
    const v = localStorage.getItem('puppet.palette.hidden')
    return v === null ? !isMobile() : v !== '1'
  })
  // sequence diagrams: the right-hand panel is the step outline or the palette (one at a time). On a phone both are
  // sheets over the diagram, so a diagram always opens with neither (one tap on Steps or Palette brings it up).
  const [seqPanel, setSeqPanel] = useState<'steps' | 'palette' | null>(() => {
    if (isMobile()) return null
    let v: string | null = null
    try {
      v = localStorage.getItem('puppet.seqPanel')
    } catch {
      /* private mode */
    }
    return v === 'palette' || v === 'none' ? (v === 'none' ? null : 'palette') : 'steps'
  })
  useEffect(() => {
    if (isMobile()) setSeqPanel(null) // the editor stays mounted across diagrams: each one opens collapsed on a phone
  }, [uid])
  const pickSeqPanel = (v: 'steps' | 'palette') => {
    const next = seqPanel === v ? null : v
    setSeqPanel(next)
    try {
      localStorage.setItem('puppet.seqPanel', next ?? 'none')
    } catch {
      /* private mode */
    }
  }
  const paletteShown = paletteAvailable && (props.sequence ? seqPanel === 'palette' : showPalette)
  const stepsShown = !!props.sequence && has('scenario') && seqPanel === 'steps'
  const [armed, setArmed] = useState<PaletteTool | null>(null)
  const [targets, setTargets] = useState<Set<string> | null>(null)
  const [source, setSource] = useState<string | null>(null)
  const [busy, setBusy] = useState<string | null>(null)
  const [transfer, setTransfer] = useState<TransferDialog | null>(null)
  const [choose, setChoose] = useState<SelectDialog | null>(null)
  const [deleting, setDeleting] = useState<MapElement | null>(null)
  const armToken = useRef(0)

  useEffect(() => {
    setPalette(null)
    setPaletteErr(null)
    disarm()
    if (!canPalette) return
    let cancelled = false
    api
      .palette(uid)
      .then((p) => !cancelled && setPalette(p))
      .catch((e) => !cancelled && setPaletteErr(String(e)))
    return () => {
      cancelled = true
    }
  }, [uid, canPalette])

  function disarm() {
    armToken.current++
    setArmed(null)
    setTargets(null)
    setSource(null)
  }

  const arm = (t: PaletteTool | null) => {
    disarm()
    if (!t) return
    const token = armToken.current
    setArmed(t)
    // phone: the palette sheet covers the diagram; put it away so the next tap can land on the diagram
    if (mobile && !props.sequence) setShowPalette(false)
    if (t.kind === 'note') {
      setTargets(new Set(['']))
      return
    }
    api
      .targets(uid, t.name)
      .then((r) => token === armToken.current && setTargets(new Set(r.targets)))
      .catch((e) => {
        onChanged(`${t.label}: ${e}`)
        disarm()
      })
  }

  const run = async (tool: PaletteTool, body: Record<string, unknown>) => {
    setBusy(`${tool.label}…`)
    try {
      const r = await api.tool(uid, { tool: tool.name, ...body })
      const dlg = r.interactions.find((i): i is Extract<Interaction, { type: 'dialog' }> => i.type === 'dialog' && i.action.startsWith('closed'))
      if (dlg && dlg.dialog === 'SelectElementsDialog' && !('pick' in body)) {
        // Capella asked "which one?" (a selection, e.g. the function a chain involves): ask, then run again with pick=
        if (!dlg.available.length) {
          onChanged(`${tool.label}: ${toolInfo.name} offers nothing to choose here`)
          return
        }
        setChoose({ tool, body, title: tool.label, available: dlg.available })
        return
      }
      if (dlg && dlg.dialog !== 'SelectElementsDialog' && !('show' in body)) {
        // Capella asked "which ones?" (insert/remove): ask the person, then run the tool again with the answer
        setTransfer({ tool, body, title: tool.label, available: dlg.available, shown: dlg.shown ?? [] })
        return
      }
      onChanged(describe(tool, r, toolInfo.name))
      const created = r.added.find((a) => a.uid === r.placed) ?? r.added.find((a) => a.kind !== 'DEdge' && a.kind !== 'edge' && !r.added.some((b) => b.uid === a.parent)) ?? r.added[0]
      if (created?.targetId) onSelect(created.targetId)
    } catch (e) {
      onChanged(`${tool.label} failed: ${e}`)
    } finally {
      setBusy(null)
      disarm()
    }
  }

  const onToolClick = (target: string, at: [number, number]) => {
    if (!armed) return
    if (armed.kind === 'note') {
      disarm()
      void act('Adding note…', async () => {
        await api.noteCreate(uid, Math.round(at[0]), Math.round(at[1]), 'Note')
        return 'added a note · double-click it (or F2) to write'
      })
      return
    }
    if (armed.kind === 'edge') {
      if (!source) {
        const token = armToken.current
        setSource(target)
        setTargets(null)
        api
          .targets(uid, armed.name, target)
          .then((r) => {
            if (token !== armToken.current) return
            if (!r.targets.length) {
              onChanged(`${armed.label}: nothing on this diagram can be linked from there`)
              disarm()
            } else setTargets(new Set(r.targets))
          })
          .catch((e) => onChanged(String(e)))
        return
      }
      void run(armed, { source, target })
      return
    }
    void run(armed, { ...(target ? { container: target } : {}), x: Math.round(at[0]), y: Math.round(at[1]) })
  }

  const act = async (label: string, f: () => Promise<string>) => {
    setBusy(label)
    try {
      onChanged(await f())
    } catch (e) {
      onChanged(`${label.replace('…', '')} failed: ${String(e).replace(/^Error: /, '')}`)
    } finally {
      setBusy(null)
    }
  }

  // ---- Capella's own context menu (read from the real diagram editor in the puppet)
  const [menu, setMenu] = useState<(MenuRequest & { el: MapElement | null }) | null>(null)
  const [selectSem, setSelectSem] = useState<{ ids: string[]; nonce: number } | null>(null)
  const openMenu = (el: MapElement | null, x: number, y: number) => {
    if (el?.kind === 'note') return // a GMF note: no Capella menu behind it
    setMenu({
      x,
      y,
      el,
      title: el ? `${el.name || '(unnamed)'} · ${el.type ?? el.kind}` : `${props.name ?? 'Diagram'} · background`,
      target: { where: 'diagram', diagram: uid, target: el?.uid ?? null, targetId: el ? el.semanticId ?? el.targetId : null },
    })
  }
  const onMenuPick = (path: string[], item: ToolMenuItem) => {
    const m = menu
    setMenu(null)
    if (!m) return
    const el = m.el
    const sem = el ? el.semanticId ?? el.targetId : null
    switch (item.mode) {
      case 'delete':
        if (el) setDeleting(el)
        return
      case 'deleteFromDiagram':
        if (el)
          void act('Removing…', async () => {
            const r = await api.remove(uid, el.uid, sem, false)
            return r.executed ? `removed “${el.name || el.type}” from the diagram` : `${toolInfo.name} did not remove it`
          })
        return
      case 'select':
        if (sem) onSelect(sem)
        return
      case 'newDiagram':
        if (sem && props.onNewDiagram) props.onNewDiagram(sem, path[path.length - 1])
        return
    }
    void act(`${path[path.length - 1]}…`, async () => {
      const r = await api.menuRun(m.target, path)
      if (item.mode === 'copy') {
        if (!r.text) return `${path.join(' ▸ ')}: ${toolInfo.name} copied nothing`
        await navigator.clipboard.writeText(r.text).catch(() => {})
        return `copied “${r.text.length > 80 ? r.text.slice(0, 80) + '…' : r.text}”`
      }
      if (path[0] === 'Capella Select' && r.selection.length) {
        setSelectSem({ ids: r.selection, nonce: Date.now() })
        return `${path.join(' ▸ ')}: ${r.selection.length} selected`
      }
      if (r.created?.length) onSelect(r.created[0])
      else if (path[0].startsWith('Show Related') && r.selection.length) onSelect(r.selection[0])
      return describeRun(path, r, toolInfo.name)
    })
  }

  const paletteData: PaletteData | null =
    canPalette && !palette
      ? null
      : { diagram: uid, sections: [...(canNotes ? [{ id: '__general', label: 'General', tools: [NOTE_TOOL] }] : []), ...(canPalette && palette ? palette.sections : [])] }

  const tool: ToolMode | null = armed ? { kind: armed.kind, label: armed.label, targets, source } : null

  return (
    <div className="diagram-editor">
      <DiagramView
        {...props}
        tool={tool}
        busy={busy}
        actions={
          <>
            {props.actions}
            {has('filters') && <DiagramFilters uid={uid} version={props.version} disabled={!editable} onChanged={onChanged} />}
          </>
        }
        padRight={mobile ? 0 : stepsShown ? 400 : paletteShown ? 250 : 0}
        onCancelTool={disarm}
        onToolClick={onToolClick}
        onMove={
          editable && (has('move') || canNotes)
            ? (el, [x, y, w, h]) =>
                el.kind === 'note'
                  ? act('Moving…', async () => {
                      const same = el.box && Math.abs(el.box[2] - w) < 1 && Math.abs(el.box[3] - h) < 1
                      await api.noteMove(uid, el.uid, x, y, same ? undefined : w, same ? undefined : h)
                      return same ? 'moved the note' : 'resized the note'
                    })
                  : !full
                    ? onChanged('on sequence diagrams the vertical position is the order of events: moving is not supported yet')
                    : !has('move')
                    ? onChanged(`moving is not available with ${toolInfo.name} yet`)
                    : act('Moving…', async () => {
                  const same = el.box && Math.abs(el.box[2] - w) < 1 && Math.abs(el.box[3] - h) < 1
                  const r = (await api.move(uid, { [el.uid]: same ? { x, y } : { x, y, w, h } })) as { route?: { edges: number; error?: string } | null }
                  return `${same ? 'moved' : 'resized'} and pinned “${el.name || el.type}”${routed(r.route)}`
                })
            : undefined
        }
        onMoveMany={
          editable && has('move')
            ? (moves) =>
                !full && moves.some((m) => m.el.kind !== 'note')
                  ? onChanged('on sequence diagrams the vertical position is the order of events: moving is not supported yet')
                  : act('Moving…', async () => {
                      const nodes: Record<string, { x: number; y: number }> = {}
                      for (const m of moves) if (m.el.kind !== 'note') nodes[m.el.uid] = { x: m.box[0], y: m.box[1] }
                      const r = Object.keys(nodes).length ? ((await api.move(uid, nodes)) as { route?: { edges: number; error?: string } | null }) : null
                      // notes are GMF-only views: their own requests
                      for (const m of moves) if (m.el.kind === 'note') await api.noteMove(uid, m.el.uid, m.box[0], m.box[1])
                      const n = moves.length
                      return `moved ${n} element${n === 1 ? '' : 's'} together${Object.keys(nodes).length ? ' and pinned them' : ''}${routed(r?.route)}`
                    })
            : undefined
        }
        onRename={
          editable
            ? (el, text) =>
                act('Renaming…', async () => {
                  if (el.kind === 'note') {
                    await api.noteText(uid, el.uid, text)
                    return 'note updated'
                  }
                  const sem = el.semanticId ?? el.targetId
                  if (!has('directEdit')) {
                    // no direct-edit tool on this puppet: rename the element itself
                    if (!sem) return 'nothing to rename there'
                    const r = await api.set({ id: sem, feature: 'name', value: text, baseVersion: 0 })
                    if (!r.ok) throw new Error(r.error ?? (r.holder ? `${r.holder.user} is editing it` : 'changed meanwhile'))
                    return `renamed “${el.name}” → “${text}”`
                  }
                  const r = await api.rename(uid, el.uid, sem, text)
                  return r.executed ? `renamed “${el.name}” → “${text}”` : `${toolInfo.name} did not accept that name`
                })
            : undefined
        }
        onDelete={
          editable && (has('delete') || canNotes)
            ? (el) => (el.kind === 'note' ? canNotes : has('delete')) && setDeleting(el)
            : undefined
        }
        onContextMenu={editable && has('menus') ? openMenu : undefined}
        selectSemantic={selectSem}
        onMessage={onChanged}
        onPinMany={
          full && has('pin')
            ? (uids, pinned) =>
                act(pinned ? 'Pinning…' : 'Unpinning…', async () => {
                  const r = await api.pin(uid, uids, pinned)
                  return `${pinned ? 'pinned' : 'unpinned'} ${r.changed} element${r.changed === 1 ? '' : 's'}${pinned ? '' : ': automatic layouts may move them now'}`
                })
            : undefined
        }
        onUnpinAll={
          full && has('pin')
            ? (uids) =>
                act('Unpinning…', async () => {
                  const r = await api.pin(uid, uids, false)
                  return `unpinned ${r.changed} elements: ELK layout may now move them`
                })
            : undefined
        }
        dropTargets={full && has('drop') ? (q) => api.dropTargets(uid, q) : undefined}
        onDrop={
          full && has('drop')
            ? (d) =>
                act(d.element ? 'Moving…' : 'Adding…', async () => {
                  const r = await api.drop(uid, { element: d.element?.uid, id: d.id, target: d.target, x: Math.round(d.at[0]), y: Math.round(d.at[1]) })
                  if (!r.executed) return `${toolInfo.name} did not apply that drop`
                  if (d.id) onSelect(d.id)
                  const what = d.element ? `“${d.element.name || d.element.type}”` : `“${d.name ?? 'element'}”`
                  return `${d.element ? 'moved' : 'added'} ${what}${routed(r.route)}`
                })
            : undefined
        }
        reconnectTargets={full && has('reconnect') ? (edge, end) => api.reconnectTargets(uid, edge, end) : undefined}
        onReconnect={
          full && has('reconnect')
            ? (edge, end, to) =>
                act('Reconnecting…', async () => {
                  const r = await api.reconnect(uid, edge.uid, end, to)
                  return r.executed ? `reconnected “${edge.name || edge.type}”${routed(r.route)}` : `${toolInfo.name} did not reconnect it`
                })
            : undefined
        }
        onPin={
          full && has('pin')
            ? (el, pinned) =>
                act(pinned ? 'Pinning…' : 'Unpinning…', async () => {
                  await api.pin(uid, [el.uid], pinned)
                  return `${pinned ? 'pinned' : 'unpinned'} “${el.name || el.type}”${pinned ? '' : ': automatic layouts may move it now'}`
                })
            : undefined
        }
      />

      {props.sequence ? (
        <div className="panel-toggles">
          {has('scenario') && (
            <button className={stepsShown ? 'on' : ''} aria-label="Steps" onClick={() => pickSeqPanel('steps')} title="The scenario as Capella orders it: lifelines and events">
              <ListOrdered size={15} /> <span className="lbl">Steps</span>
            </button>
          )}
          {paletteAvailable && (
            <button className={paletteShown ? 'on' : ''} aria-label="Palette" onClick={() => pickSeqPanel('palette')} title="Palette (notes)">
              <PaletteIcon size={15} /> <span className="lbl">Palette</span>
            </button>
          )}
        </div>
      ) : (
        paletteAvailable && (
          <button
            className={'palette-toggle' + (showPalette ? ' on' : '')}
            onClick={() => {
              setShowPalette(!showPalette)
              localStorage.setItem('puppet.palette.hidden', showPalette ? '1' : '0')
            }}
            title={`${toolInfo.name}'s palette for this diagram`}
            aria-label="Palette"
          >
            <PaletteIcon size={15} /> <span className="lbl">Palette</span>
          </button>
        )
      )}
      {mobile && armed && (
        <button className="tool-cancel" onClick={disarm} title="Put the tool away">
          <X size={15} /> {armed.label}
        </button>
      )}
      {paletteShown && <Palette palette={paletteData} error={paletteErr} active={armed?.name ?? null} onArm={arm} />}
      {stepsShown && <ScenarioOutline uid={uid} version={props.version} selectedId={props.selectedId} onSelect={onSelect} />}

      {choose && (
        <SelectPicker
          d={choose}
          onCancel={() => setChoose(null)}
          onOk={(pick) => {
            const c = choose
            setChoose(null)
            if (pick.length) void run(c.tool, { ...c.body, pick })
          }}
        />
      )}

      {transfer && (
        <TransferPicker
          d={transfer}
          onCancel={() => setTransfer(null)}
          onOk={(show, hide) => {
            const t = transfer
            setTransfer(null)
            if (!show.length && !hide.length) return
            void run(t.tool, { ...t.body, show, hide })
          }}
        />
      )}

      {menu && (
        <ContextMenu
          x={menu.x}
          y={menu.y}
          title={menu.title}
          target={menu.target}
          extra={
            props.onCopyLink
              ? [
                  {
                    label: menu.el ? 'Copy link to this element' : 'Copy link to this diagram',
                    icon: <Link2 size={13} />,
                    onPick: () => props.onCopyLink!(menu.el ? (menu.el.semanticId ?? menu.el.targetId ?? null) : null),
                  },
                ]
              : undefined
          }
          toolName={toolInfo.name}
          onPick={onMenuPick}
          onClose={() => setMenu(null)}
        />
      )}
      {deleting?.kind === 'note' && (
        <div className="modal-back" onMouseDown={() => setDeleting(null)}>
          <div className="modal" onMouseDown={(e) => e.stopPropagation()}>
            <h3>Delete this note?</h3>
            <div className="muted small">“{deleting.name || 'empty note'}” and its attachments go; “Undo” brings it back.</div>
            <div className="row-buttons">
              <button className="plain" onClick={() => setDeleting(null)} autoFocus>
                <X size={14} /> Cancel
              </button>
              <button
                className="danger"
                onClick={() => {
                  const el = deleting
                  setDeleting(null)
                  props.onPick(null)
                  void act('Deleting…', async () => {
                    await api.noteDelete(uid, el.uid)
                    return 'deleted the note'
                  })
                }}
              >
                <Trash2 size={14} /> Delete note
              </button>
            </div>
          </div>
        </div>
      )}
      {deleting && deleting.kind !== 'note' && (
        <div className="modal-back" onMouseDown={() => setDeleting(null)}>
          <div className="modal" onMouseDown={(e) => e.stopPropagation()}>
            <h3>Delete “{deleting.name || deleting.type}”?</h3>
            <div className="muted small">
              Removing from the diagram only hides it here. Deleting from the model removes the {deleting.type} everywhere, with {toolInfo.name}'s
              cleanup of what depends on it.
            </div>
            <div className="row-buttons">
              <button className="plain" onClick={() => setDeleting(null)} autoFocus>
                <X size={14} /> Cancel
              </button>
              <button
                className="plain"
                onClick={() => {
                  const el = deleting
                  setDeleting(null)
                  void act('Removing…', async () => {
                    const r = await api.remove(uid, el.uid, el.semanticId ?? el.targetId, false)
                    return r.executed ? `removed “${el.name || el.type}” from the diagram` : `${toolInfo.name} did not remove it`
                  })
                }}
              >
                <EyeOff size={14} /> Remove from diagram
              </button>
              <button
                className="danger"
                onClick={() => {
                  const el = deleting
                  setDeleting(null)
                  void act('Deleting…', async () => {
                    const r = await api.remove(uid, el.uid, el.semanticId ?? el.targetId, true)
                    if (r.executed) props.onPick(null) // it is gone: nothing left to show in the properties
                    return r.executed ? `deleted “${el.name || el.type}” from the model (${-r.semanticDelta} objects)` : `${toolInfo.name} did not delete it`
                  })
                }}
              >
                <Trash2 size={14} /> Delete from model
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  )
}

function routed(r: { edges: number; error?: string } | null | undefined) {
  if (!r) return ''
  if (r.error) return ` (edges not re-routed: ${r.error})`
  return r.edges ? ` · ${r.edges} edge${r.edges > 1 ? 's' : ''} re-routed` : ''
}

function describe(tool: PaletteTool, r: ToolResult & { route?: { edges: number; error?: string } | null }, toolName: string) {
  if (r.noop || !r.executed) {
    const q = r.interactions.find((i) => i.type === 'callback')
    return `${tool.label}: ${toolName} did not apply it here${q && 'question' in q ? ` (it asked: ${q.question})` : ''}`
  }
  const parts = [`${tool.label}: ${r.added.length} shown`]
  if (r.removed.length) parts.push(`${r.removed.length} hidden`)
  if (r.semanticDelta) parts.push(`${r.semanticDelta > 0 ? '+' : ''}${r.semanticDelta} model objects`)
  return `${parts.join(', ')} · ${r.ms} ms${routed(r.route)}`
}

/** Capella's selection dialog ("which one?"), answered in the browser: a click picks one, Ctrl/⌘+click several. */
function SelectPicker({ d, onOk, onCancel }: { d: SelectDialog; onOk: (pick: string[]) => void; onCancel: () => void }) {
  const [picked, setPicked] = useState<string[]>([])
  const [q, setQ] = useState('')
  const items = d.available.filter((x) => !q || (x.name ?? '').toLowerCase().includes(q.toLowerCase()))
  const click = (id: string, many: boolean) =>
    setPicked((cur) => (many ? (cur.includes(id) ? cur.filter((x) => x !== id) : [...cur, id]) : cur.length === 1 && cur[0] === id ? [] : [id]))
  return (
    <div className="modal-back" onMouseDown={onCancel}>
      <div className="modal transfer select" onMouseDown={(e) => e.stopPropagation()}>
        <h3>{d.title}</h3>
        <div className="muted small">Capella asks which element to use. Click one (Ctrl/⌘+click for several), double-click to take it at once.</div>
        <input
          className="filter"
          placeholder="Filter…"
          value={q}
          onChange={(e) => setQ(e.target.value)}
          onKeyDown={(e) => e.key === 'Enter' && items.length === 1 && onOk([items[0].id])}
          autoFocus
        />
        <div className="transfer-list">
          {items.map((x) => (
            <button
              key={x.id}
              className={'transfer-item' + (picked.includes(x.id) ? ' on' : '')}
              aria-pressed={picked.includes(x.id)}
              onClick={(e) => click(x.id, e.ctrlKey || e.metaKey)}
              onDoubleClick={() => onOk([x.id])}
              title={x.type}
            >
              <Icon k={x.icon} type={x.type} /> {x.name || '(unnamed)'} <span className="muted small">{x.type}</span>
            </button>
          ))}
          {!items.length && <div className="muted small">nothing matches</div>}
        </div>
        <div className="row-buttons">
          <button className="plain" onClick={onCancel}>
            <X size={14} /> Cancel
          </button>
          <button disabled={!picked.length} onClick={() => onOk(picked)}>
            <Check size={14} /> OK{picked.length > 1 ? ` (${picked.length})` : ''}
          </button>
        </div>
      </div>
    </div>
  )
}

/** Capella's insert/remove ("transfer") dialog, answered in the browser. */
function TransferPicker({ d, onOk, onCancel }: { d: TransferDialog; onOk: (show: string[], hide: string[]) => void; onCancel: () => void }) {
  const initiallyShown = new Set(d.shown.map((x) => x.id))
  const [shown, setShown] = useState<Set<string>>(() => new Set(initiallyShown))
  const [q, setQ] = useState('')
  const all = [...d.available, ...d.shown]
  const match = (x: DialogItem) => !q || (x.name ?? '').toLowerCase().includes(q.toLowerCase())
  const flip = (id: string) => {
    const n = new Set(shown)
    if (n.has(id)) n.delete(id)
    else n.add(id)
    setShown(n)
  }
  const show = [...shown].filter((id) => !initiallyShown.has(id))
  const hide = [...initiallyShown].filter((id) => !shown.has(id))
  const list = (side: boolean) => (
    <div className="transfer-list">
      {all
        .filter((x) => shown.has(x.id) === side && match(x))
        .map((x) => (
          <button key={x.id} className="transfer-item" onClick={() => flip(x.id)} title={x.type}>
            <Icon k={x.icon} type={x.type} /> {x.name || '(unnamed)'}
            {initiallyShown.has(x.id) !== side && <span className="changed">{side ? 'new' : 'remove'}</span>}
          </button>
        ))}
    </div>
  )
  return (
    <div className="modal-back" onMouseDown={onCancel}>
      <div className="modal transfer" onMouseDown={(e) => e.stopPropagation()}>
        <h3>{d.title}</h3>
        <div className="muted small">Capella asks which elements to show on the diagram. Click to move between the lists.</div>
        <input className="filter" placeholder="Filter…" value={q} onChange={(e) => setQ(e.target.value)} autoFocus />
        <div className="transfer-cols">
          <div>
            <div className="small muted">Available ({all.filter((x) => !shown.has(x.id)).length})</div>
            {list(false)}
          </div>
          <div>
            <div className="small muted">Shown ({shown.size})</div>
            {list(true)}
          </div>
        </div>
        <div className="row-buttons">
          <button className="plain" onClick={() => setShown(new Set(all.map((x) => x.id)))}>
            <CheckCheck size={14} /> All
          </button>
          <button className="plain" onClick={onCancel}>
            <X size={14} /> Cancel
          </button>
          <button disabled={!show.length && !hide.length} onClick={() => onOk(show, hide)}>
            <Check size={14} /> OK{show.length || hide.length ? ` (+${show.length} −${hide.length})` : ''}
          </button>
        </div>
      </div>
    </div>
  )
}
