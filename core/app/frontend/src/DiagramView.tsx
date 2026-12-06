// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { File as SheetIcon, Hand, Pencil, Pin, PinOff, Scan, SquareDashedMousePointer, StickyNote, X } from 'lucide-react'
import { api, type MapElement, type SvgMap } from './api'
import { Icon } from './Icon'
import { colorFor } from './identity'
import { dnd } from './dnd'
import { useTool } from './tool'
import { COARSE_QUERY, LONG_PRESS_MS, TAP_SLOP, useMediaQuery } from './mobile'

export type PeerMark = { client: string; user: string; selection: string | null }
export type PeerCursor = { client: string; user: string; x: number; y: number }

/** An armed palette tool: where it may be applied ('' = the diagram background) and, for edges, the chosen source. */
export type ToolMode = { kind: 'node' | 'container' | 'edge' | 'tool' | 'note'; label: string; targets: Set<string> | null; source: string | null }

type Box = [number, number, number, number]

type Props = {
  uid: string
  version: number
  selectedId: string | null
  onPick: (el: MapElement | null) => void
  onLoaded?: (info: { ms: string | null; elements: number; ids: Set<string> }) => void
  /** other people on this diagram: their selections are outlined in their colour */
  peers?: PeerMark[]
  cursors?: PeerCursor[]
  /** our pointer in diagram (SVG) coordinates, null when it leaves the diagram */
  onCursor?: (x: number | null, y: number | null) => void
  // ---- editing (all coordinates handed out are absolute diagram coordinates: SVG + map origin)
  tool?: ToolMode | null
  onToolClick?: (target: string, at: [number, number]) => void
  onCancelTool?: () => void
  onMove?: (el: MapElement, box: Box) => void
  onRename?: (el: MapElement, text: string) => void
  onDelete?: (el: MapElement) => void
  /** an operation is running: show it and ignore new gestures */
  busy?: string | null
  /** width covered on the right (the palette): "fit" keeps the drawing clear of it */
  padRight?: number
  /** drag and drop: where a view (re-allocation) or a tree element may go ('' = the diagram background) */
  dropTargets?: (q: { element?: string; id?: string }) => Promise<string[]>
  onDrop?: (d: { element?: MapElement; id?: string; name?: string | null; target: string; at: [number, number] }) => void
  reconnectTargets?: (edge: string, end: 'source' | 'target') => Promise<string[]>
  onReconnect?: (edge: MapElement, end: 'source' | 'target', to: string) => void
  onPin?: (el: MapElement, pinned: boolean) => void
  onMessage?: (msg: string) => void
  onUnpinAll?: (uids: string[]) => void
  /** extra diagram actions rendered in the toolbar (auto layout, route edges) */
  actions?: React.ReactNode
  /** pin / unpin several views at once (multi-selection) */
  onPinMany?: (uids: string[], pinned: boolean) => void
  /** right-click: the view under the pointer (selected first) or null for the diagram background; screen position */
  onContextMenu?: (el: MapElement | null, x: number, y: number) => void
  /** move several views by the same offset (a multi-selection dragged); boxes in absolute diagram coordinates */
  onMoveMany?: (moves: { el: MapElement; box: Box }[]) => void
  /** select these model elements' views (e.g. what Capella Select ▸ … picked); nonce re-applies the same list */
  selectSemantic?: { ids: string[]; nonce: number } | null
  /** centre this model element's view once per nonce (a deep link's ?sel=), at a readable zoom */
  focus?: { id: string; nonce: number } | null
  /**
   * what the user sees, for the assistant (debounced): the model elements in the window (null = all of the diagram is
   * in view) and the multi-selection (model element ids)
   */
  onSeen?: (s: { inView: string[] | null; selected: string[] }) => void
  /** the SVG or its map could not be loaded (e.g. the diagram is gone) */
  onLoadError?: (error: string) => void
}

/** A drag in progress that asks Capella where it may end: moving a view, a tree element, or an edge end. */
type Drag = { key: string; targets: Set<string> | null; over: string | null }

type View = { scale: number; tx: number; ty: number }
/**
 * A touch gesture (pointerType "touch"; mouse and pen keep the mouse handlers): one finger pans, two pinch-zoom
 * around their centre, a tap is a click, a double tap zooms; a long press selects what is under the finger, then
 * dragging edits (move, resize, reconnect: the mouse gesture replayed) and releasing opens the context menu.
 */
type Touch1 = {
  kind: 'one'
  id: number
  x0: number
  y0: number
  tx: number
  ty: number
  moved: boolean
  timer: number
  /** the long press fired: the element under the finger then (null = background) */
  pressed: { el: MapElement | null } | null
  /** a long press turned into a drag: the mouse handlers drive it */
  forwarding: boolean
}
type Pinch = { kind: 'pinch'; d0: number; cx: number; cy: number; scale: number; tx: number; ty: number }
type Gesture = {
  mode: 'pan' | 'move' | 'resize' | 'reconnect' | 'marquee' | 'group'
  /** group move: the views that move (outermost selected boxes; children travel with their container) */
  movers?: MapElement[]
  additive?: boolean
  end?: 'source' | 'target'
  x: number
  y: number
  tx: number
  ty: number
  moved: boolean
  el: MapElement | null
  start: [number, number]
  /** held by the middle button: a pure pan, whatever the pointer mode, tool or element under it */
  middle?: boolean
}

/**
 * The puppet's SVG as an <img>, with a transparent SVG overlay in the same coordinate space. The overlay comes from
 * /svgmap (the figures' geometry, cropped like the export), so hit-testing and highlighting need no ids in the SVG.
 * Editing gestures (palette clicks, drag to move, resize handle, F2, Delete) are turned into requests; the picture
 * only changes when the puppet has done it and re-rendered: what you see is always what Capella has.
 */
export function DiagramView(props: Props) {
  const { uid, version, selectedId, onPick, onLoaded, peers = [], cursors = [], onCursor, tool, busy } = props
  const toolInfo = useTool()
  const toolName = toolInfo.name
  const hasNotation = toolInfo.has('notation')
  // where each edge's labels are drawn, so a selected edge shows its label too (tools with /notation)
  const [edgeLabels, setEdgeLabels] = useState<{ owner: string; abs: [number, number, number, number] }[]>([])
  const [url, setUrl] = useState<string | null>(null)
  const [map, setMap] = useState<SvgMap | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [loading, setLoading] = useState(false)
  const [view, setView] = useState<View>({ scale: 1, tx: 0, ty: 0 })
  const [hover, setHover] = useState<MapElement | null>(null)
  const [pointer, setPointer] = useState<[number, number] | null>(null)
  const [ghost, setGhost] = useState<Box | null>(null)
  const [groupGhost, setGroupGhost] = useState<Box[] | null>(null)
  const [selUid, setSelUid] = useState<string | null>(null)
  const [editing, setEditing] = useState<{ el: MapElement; text: string } | null>(null)
  const [drag, setDrag] = useState<Drag | null>(null)
  /** multi-selection (Ctrl/⌘+click, Ctrl/⌘+drag): view uids; the properties keep showing the last one clicked */
  const [multi, setMulti] = useState<Set<string>>(new Set())
  const [marquee, setMarquee] = useState<Box | null>(null)
  const [midPan, setMidPan] = useState(false)
  /** what a drag on the background does: pan the view, or draw a selection rectangle */
  const [pointerMode, setPointerMode] = useState<'pan' | 'select'>(() => {
    try {
      return localStorage.getItem('puppet.pointerMode') === 'select' ? 'select' : 'pan'
    } catch {
      return 'pan'
    }
  })
  const choosePointerMode = (m: 'pan' | 'select') => {
    setPointerMode(m)
    try {
      localStorage.setItem('puppet.pointerMode', m)
    } catch {
      /* private mode */
    }
  }
  const spaceDown = useRef(false)
  /** the drawing on a white sheet (like a page), or straight on the infinite canvas */
  const [sheet, setSheet] = useState(() => {
    try {
      return localStorage.getItem('puppet.sheet') !== 'off'
    } catch {
      return true
    }
  })
  const toggleSheet = () => {
    setSheet(!sheet)
    try {
      localStorage.setItem('puppet.sheet', sheet ? 'off' : 'on')
    } catch {
      /* private mode */
    }
  }
  const prevOrigin = useRef<{ uid: string; o: [number, number] } | null>(null)
  const host = useRef<HTMLDivElement>(null)
  const gesture = useRef<Gesture | null>(null)
  const fitted = useRef<string | null>(null)
  // which diagram the loaded map belongs to: on a diagram change the old map is still there until the new one loads
  const mapOf = useRef<string | null>(null)
  const coarse = useMediaQuery(COARSE_QUERY)
  const fingers = useRef(new Map<number, [number, number]>())
  const touchG = useRef<Touch1 | Pinch | null>(null)
  const lastTap = useRef<{ t: number; x: number; y: number } | null>(null)
  /** when a finger last touched the canvas: the browser's own dblclick / contextmenu after it are ignored */
  const lastTouch = useRef(0)
  const [pressHint, setPressHint] = useState<string | null>(null)

  // Load the SVG and its map for each version, at the rate the puppet renders: while a load is in flight, newer
  // versions only mark it stale and one more load follows when it lands (its result is shown meanwhile). Cancelling the
  // load in flight on every version instead showed nothing new while a script kept editing (each feed entry a version,
  // each render queued behind the script's requests on the puppet's UI thread) until it stopped.
  const loader = useRef({ uid: '', gen: 0, busy: false, again: false })
  const objectUrl = useRef<string | null>(null)
  const loadedCb = useRef({ onLoaded, onLoadError: props.onLoadError })
  loadedCb.current = { onLoaded, onLoadError: props.onLoadError }
  useEffect(() => {
    const L = loader.current
    if (L.uid !== uid) {
      L.uid = uid // another diagram: whatever is in flight is of the old one
      L.gen++
      L.busy = false
    }
    if (L.busy) {
      L.again = true
      return
    }
    const load = () => {
      const gen = L.gen
      L.busy = true
      L.again = false
      setLoading(true)
      setError(null)
      Promise.all([api.svg(uid), api.map(uid), hasNotation ? api.edgeLabels(uid).catch(() => []) : Promise.resolve([])])
        .then(([svg, m, labels]) => {
          if (gen !== L.gen) return
          if (objectUrl.current) URL.revokeObjectURL(objectUrl.current)
          objectUrl.current = URL.createObjectURL(svg.blob)
          setUrl(objectUrl.current)
          // the export is cropped to the content: when it grows left or up the origin moves; pan by the same amount so
          // the drawing stays put on screen
          const prev = prevOrigin.current
          if (prev && prev.uid === uid && (prev.o[0] !== m.origin[0] || prev.o[1] !== m.origin[1])) {
            setView((v) => ({ ...v, tx: v.tx + (m.origin[0] - prev.o[0]) * v.scale, ty: v.ty + (m.origin[1] - prev.o[1]) * v.scale }))
          }
          prevOrigin.current = { uid, o: m.origin }
          mapOf.current = uid
          setMap(m)
          setEdgeLabels(labels)
          setMulti((cur) => {
            const ids = new Set(m.elements.map((e) => e.uid))
            const kept = [...cur].filter((u) => ids.has(u))
            return kept.length === cur.size ? cur : new Set(kept)
          })
          setGhost(null)
          setGroupGhost(null)
          setDrag(null)
          const ids = new Set<string>()
          m.elements.forEach((e) => {
            if (e.semanticId) ids.add(e.semanticId)
            if (e.targetId) ids.add(e.targetId)
          })
          loadedCb.current.onLoaded?.({ ms: svg.ms, elements: m.elements.length, ids })
        })
        .catch((e) => {
          if (gen !== L.gen) return
          setError(String(e))
          loadedCb.current.onLoadError?.(String(e))
        })
        .finally(() => {
          if (gen !== L.gen) return
          L.busy = false
          if (L.again) load()
          else setLoading(false)
        })
    }
    load()
  }, [uid, version, hasNotation])
  useEffect(
    () => () => {
      const L = loader.current
      L.gen++ // unmounted: drop what is in flight (a remount starts over)
      L.uid = ''
      L.busy = false
      if (objectUrl.current) URL.revokeObjectURL(objectUrl.current)
      objectUrl.current = null
    },
    [],
  )

  const fit = useCallback(() => {
    if (!map || !host.current) return
    const r = host.current.getBoundingClientRect()
    if (r.width < 60 || r.height < 60) return // not laid out (a hidden pane on a phone)
    const w = r.width - (props.padRight ?? 0)
    const scale = Math.min((w - 40) / map.width, (r.height - 40) / map.height, 1.5)
    setView({ scale, tx: (w - map.width * scale) / 2, ty: Math.max(20, (r.height - map.height * scale) / 2) })
  }, [map, props.padRight])

  // fit to view once per diagram, when its own map has arrived (not the previous diagram's, still shown meanwhile)
  useLayoutEffect(() => {
    if (map && mapOf.current === uid && fitted.current !== uid) {
      fitted.current = uid
      fit()
    }
  }, [map, uid, fit])

  const byUid = useMemo(() => new Map((map?.elements ?? []).map((e) => [e.uid, e])), [map])

  /** a view and everything inside it */
  const subtreeOf = useCallback(
    (uid: string) => {
      const out = new Set([uid])
      let grew = true
      while (grew) {
        grew = false
        for (const e of map?.elements ?? []) if (e.parent && out.has(e.parent) && !out.has(e.uid)) (out.add(e.uid), (grew = true))
      }
      return out
    },
    [map],
  )

  /** innermost box under a point, ignoring some views; '' = the diagram background */
  const containerAt = useCallback(
    (x: number, y: number, exclude: Set<string>) => {
      const nodes = (map?.elements ?? []).filter(
        (e) => e.kind === 'node' && e.box && !exclude.has(e.uid) && x >= e.box[0] && x <= e.box[0] + e.box[2] && y >= e.box[1] && y <= e.box[1] + e.box[3],
      )
      nodes.sort((a, b) => b.depth - a.depth || a.box![2] * a.box![3] - b.box![2] * b.box![3])
      return nodes[0]?.uid ?? ''
    },
    [map],
  )

  /**
   * The drop target under a point: the innermost box there, or its nearest ancestor that accepts the drop (dropping
   * onto a child means "into the closest container that takes it"). `home` (a moved view's own container) wins too:
   * that is a plain move.
   */
  const dropTargetAt = (x: number, y: number, exclude: Set<string>, targets: Set<string> | null | undefined, home?: string) => {
    const inner = containerAt(x, y, exclude)
    if (!targets) return inner
    for (let c: string | null | undefined = inner; c !== undefined && c !== null; c = c === '' ? null : (byUid.get(c)?.parent ?? '')) {
      if (c === home || targets.has(c)) return c
    }
    return inner
  }

  const startDrag = (key: string, query: () => Promise<string[]> | undefined) => {
    setDrag({ key, targets: null, over: null })
    query()
      ?.then((t) => setDrag((d) => (d && d.key === key ? { ...d, targets: new Set(t) } : d)))
      .catch(() => setDrag((d) => (d && d.key === key ? { ...d, targets: new Set() } : d)))
  }
  const setOver = (over: string | null) => setDrag((d) => (d && d.over !== over ? { ...d, over } : d))

  // hit-test order: ports, then edges, then the innermost / smallest node
  const hit = useCallback(
    (x: number, y: number): MapElement | null => {
      if (!map) return null
      const tol = 4 / view.scale
      const inBox = (e: MapElement, t = 0) =>
        !!e.box && x >= e.box[0] - t && x <= e.box[0] + e.box[2] + t && y >= e.box[1] - t && y <= e.box[1] + e.box[3] + t
      const port = map.elements.find((e) => e.kind === 'port' && inBox(e, tol))
      if (port) return port
      let best: MapElement | null = null
      let bestD = tol
      for (const e of map.elements) {
        if (e.kind !== 'edge' || !e.points) continue
        for (let i = 1; i < e.points.length; i++) {
          const d = segDist(x, y, e.points[i - 1], e.points[i])
          if (d <= bestD) {
            bestD = d
            best = e
          }
        }
      }
      if (best) return best
      const nodes = map.elements.filter((e) => (e.kind === 'node' || e.kind === 'note') && inBox(e))
      nodes.sort((a, b) => b.depth - a.depth || a.box![2] * a.box![3] - b.box![2] * b.box![3])
      return nodes[0] ?? null
    },
    [map, view.scale],
  )

  /** With a tool armed: the element under the pointer or its nearest ancestor the tool accepts ('' = diagram). */
  const toolTarget = useCallback(
    (el: MapElement | null): string | null => {
      if (!tool?.targets) return null
      for (let e: MapElement | undefined | null = el; e; e = e.parent ? byUid.get(e.parent) : null) {
        if (tool.targets.has(e.uid)) return e.uid
        if (tool.kind === 'edge') return null // edges start / end exactly where you click
      }
      return tool.targets.has('') ? '' : null
    },
    [tool, byUid],
  )

  const toDiagram = (clientX: number, clientY: number) => {
    const r = host.current!.getBoundingClientRect()
    return [(clientX - r.left - view.tx) / view.scale, (clientY - r.top - view.ty) / view.scale] as [number, number]
  }
  const abs = (p: [number, number]): [number, number] => [p[0] + (map?.origin[0] ?? 0), p[1] + (map?.origin[1] ?? 0)]

  const onWheel = (e: React.WheelEvent) => {
    const r = host.current!.getBoundingClientRect()
    const px = e.clientX - r.left
    const py = e.clientY - r.top
    const k = Math.exp(-e.deltaY * 0.0015)
    setView((v) => {
      const scale = Math.min(6, Math.max(0.1, v.scale * k))
      const f = scale / v.scale
      return { scale, tx: px - (px - v.tx) * f, ty: py - (py - v.ty) * f }
    })
  }

  const selected = useMemo(
    () => (map && selectedId ? map.elements.filter((e) => e.semanticId === selectedId || e.targetId === selectedId) : []),
    [map, selectedId],
  )
  // the one view we act on: the one clicked here, else the first view of the selected object
  // a selection made elsewhere (tree, properties) replaces a selected note
  useEffect(() => {
    if (selectedId) setSelUid((u) => (u && u.startsWith('gmf:') ? null : u))
  }, [selectedId])
  const selNote = selUid && byUid.get(selUid)?.kind === 'note' ? byUid.get(selUid)! : null
  const selEl = selNote ?? selected.find((e) => e.uid === selUid) ?? selected[0] ?? null

  const startRename = (el: MapElement | null) => {
    if (!el || !props.onRename || el.kind === 'port') return
    setEditing({ el, text: (el.kind === 'note' ? el.text : el.name) ?? '' })
  }

  const onKeyDown = (e: React.KeyboardEvent) => {
    if (editing) return
    if (e.key === ' ') {
      spaceDown.current = true
      e.preventDefault()
      return
    }
    if ((e.key === 'v' || e.key === 'V') && !e.ctrlKey && !e.metaKey) choosePointerMode('select')
    if ((e.key === 'h' || e.key === 'H') && !e.ctrlKey && !e.metaKey) choosePointerMode('pan')
    if (e.key === 'Escape') {
      if (tool) props.onCancelTool?.()
      else {
        setMulti(new Set())
        onPick(null)
      }
    } else if ((e.key === 'Delete' || e.key === 'Backspace') && selEl && props.onDelete && !busy) {
      e.preventDefault()
      props.onDelete(selEl)
    } else if (e.key === 'F2' && selEl) {
      e.preventDefault()
      startRename(selEl)
    }
  }

  const resizeHandle = (selEl?.kind === 'node' || selEl?.kind === 'note') && selEl.box && props.onMove && !tool ? selEl.box : null
  const hk = (coarse ? 14 : 7) / view.scale // handle size in diagram units (bigger for a finger)

  /** over the resize handle or an edge-end handle of the selection: those gestures win over a selection rectangle */
  const nearHandle = (p: [number, number]) => {
    if (resizeHandle) {
      const [x, y, w, h] = resizeHandle
      if (Math.abs(p[0] - (x + w)) <= hk && Math.abs(p[1] - (y + h)) <= hk) return true
    }
    if (selEl?.kind === 'edge' && selEl.points && selEl.points.length > 1) {
      const pts = selEl.points
      return [pts[0], pts[pts.length - 1]].some((q) => Math.hypot(p[0] - q[0], p[1] - q[1]) <= hk * 1.2)
    }
    return false
  }

  const onMouseDown = (e: React.MouseEvent) => {
    host.current?.focus()
    // the wheel button pans from anywhere, as in most canvas tools; preventDefault stops the browser's autoscroll
    if (e.button === 1) {
      e.preventDefault()
      if (gesture.current && !gesture.current.middle) return
      gesture.current = { mode: 'pan', middle: true, x: e.clientX, y: e.clientY, tx: view.tx, ty: view.ty, moved: false, el: null, start: [0, 0] }
      setMidPan(true)
      return
    }
    if (e.button !== 0) return
    if (gesture.current?.middle) {
      if (e.buttons & 4) return
      // its release happened outside the window: drop the stale pan
      setMidPan(false)
    }
    const p = toDiagram(e.clientX, e.clientY)
    const el = hit(p[0], p[1])
    let mode: Gesture['mode'] = 'pan'
    const additive = e.ctrlKey || e.metaKey || e.shiftKey
    const onMultiMember = !!el && el.kind !== 'edge' && multi.size > 1 && multi.has(el.uid)
    const onSelectedBox = (!!el && !!selEl && el.uid === selEl.uid && el.kind !== 'edge') || onMultiMember
    if (!tool && !busy && !spaceDown.current && !additive && onMultiMember && props.onMoveMany) {
      const sel = [...multi].map((u) => byUid.get(u)).filter((x): x is MapElement => !!x && x.kind !== 'edge' && !!x.box)
      const ids = new Set(sel.map((x) => x.uid))
      const insideSelected = (x: MapElement) => {
        for (let q = x.parent ? byUid.get(x.parent) : undefined; q; q = q.parent ? byUid.get(q.parent) : undefined) if (ids.has(q.uid)) return true
        return false
      }
      const movers = sel.filter((x) => !insideSelected(x))
      gesture.current = { mode: 'group', movers, x: e.clientX, y: e.clientY, tx: view.tx, ty: view.ty, moved: false, el, start: p }
      return
    }
    if (!tool && !busy && !spaceDown.current && (additive || (pointerMode === 'select' && !onSelectedBox && !nearHandle(p)))) {
      gesture.current = { mode: 'marquee', additive, x: e.clientX, y: e.clientY, tx: view.tx, ty: view.ty, moved: false, el, start: p }
      return
    }
    if (!tool && !busy && resizeHandle) {
      const [x, y, w, h] = resizeHandle
      if (Math.abs(p[0] - (x + w)) <= hk && Math.abs(p[1] - (y + h)) <= hk) mode = 'resize'
    }
    // the ends of a selected edge can be dragged to another element (Capella's reconnect tools decide where)
    if (!tool && !busy && props.onReconnect && selEl?.kind === 'edge' && selEl.points && selEl.points.length > 1) {
      const pts = selEl.points
      const near = (q: [number, number]) => Math.hypot(p[0] - q[0], p[1] - q[1]) <= hk * 1.2
      const end = near(pts[0]) ? 'source' : near(pts[pts.length - 1]) ? 'target' : null
      if (end) {
        gesture.current = { mode: 'reconnect', end, x: e.clientX, y: e.clientY, tx: view.tx, ty: view.ty, moved: false, el: selEl, start: p }
        return
      }
    }
    // dragging moves the selected element (click once to select); anywhere else it pans
    if (mode === 'pan' && !tool && !busy && props.onMove && el && selEl && el.uid === selEl.uid && el.kind !== 'edge') mode = 'move'
    gesture.current = { mode, x: e.clientX, y: e.clientY, tx: view.tx, ty: view.ty, moved: false, el, start: p }
  }

  const onMouseMove = (e: React.MouseEvent) => {
    const g = gesture.current
    const p = toDiagram(e.clientX, e.clientY)
    if (g && (g.middle ? e.buttons & 4 : e.buttons === 1)) {
      const dx = e.clientX - g.x
      const dy = e.clientY - g.y
      if (Math.abs(dx) + Math.abs(dy) > 3) g.moved = true
      if (!g.moved) return
      if (g.mode === 'marquee') {
        setMarquee([Math.min(g.start[0], p[0]), Math.min(g.start[1], p[1]), Math.abs(p[0] - g.start[0]), Math.abs(p[1] - g.start[1])])
        return
      }
      if (g.mode === 'group' && g.movers) {
        const ddx = p[0] - g.start[0]
        const ddy = p[1] - g.start[1]
        setGroupGhost(g.movers.map((m) => [m.box![0] + ddx, m.box![1] + ddy, m.box![2], m.box![3]]))
        return
      }
      if (g.mode === 'pan') setView((v) => ({ ...v, tx: g.tx + dx, ty: g.ty + dy }))
      else if (g.mode === 'reconnect' && g.el) {
        if (!drag) startDrag('re:' + g.el.uid + g.end, () => props.reconnectTargets?.(g.el!.uid, g.end!))
        const h = hit(p[0], p[1])
        setOver(h && h.kind !== 'edge' ? h.uid : null)
        setPointer(p)
      } else if (g.el?.box) {
        if (g.mode === 'move' && g.el.kind === 'node' && props.dropTargets) {
          if (!drag) startDrag('mv:' + g.el.uid, () => props.dropTargets?.({ element: g.el!.uid }))
          setOver(dropTargetAt(p[0], p[1], subtreeOf(g.el.uid), drag?.targets, g.el.parent ?? ''))
        }
        const [x, y, w, h] = g.el.box
        const ddx = p[0] - g.start[0]
        const ddy = p[1] - g.start[1]
        setGhost(g.mode === 'move' ? [x + ddx, y + ddy, w, h] : [x, y, Math.max(20, w + ddx), Math.max(14, h + ddy)])
      }
      return
    }
    setHover(hit(p[0], p[1]))
    setPointer(p)
    onCursor?.(p[0], p[1])
  }

  const onMouseUp = (e: React.MouseEvent) => {
    const g = gesture.current
    if (g?.middle) {
      // other buttons released mid-pan must neither end it nor click
      if (e.button !== 1) return
      gesture.current = null
      setMidPan(false)
      return
    }
    gesture.current = null
    if (!g) return
    const p = toDiagram(e.clientX, e.clientY)
    if (g.mode === 'marquee') {
      setMarquee(null)
      // a box, never an edge: clicking near a line that crosses a box means the box
      const boxAt = (x: number, y: number) => {
        const h = hit(x, y)
        if (h && h.kind !== 'edge') return h
        const c = containerAt(x, y, new Set())
        return c ? byUid.get(c) ?? null : null
      }
      if (!g.moved && !g.additive) {
        // select mode, plain click: an ordinary single selection
        const el = boxAt(p[0], p[1]) ?? hit(p[0], p[1])
        setMulti(new Set())
        setSelUid(el?.uid ?? null)
        onPick(el)
        return
      }
      const seed = new Set(g.additive ? (multi.size ? multi : selEl && selEl.kind !== 'edge' ? [selEl.uid] : []) : [])
      if (g.moved && marquee) {
        const [x, y, w, h] = marquee
        for (const el of map?.elements ?? [])
          if (el.kind !== 'edge' && el.box && el.box[0] >= x && el.box[1] >= y && el.box[0] + el.box[2] <= x + w && el.box[1] + el.box[3] <= y + h)
            seed.add(el.uid)
      } else {
        const el = boxAt(p[0], p[1])
        if (el) {
          if (seed.has(el.uid)) seed.delete(el.uid)
          else {
            seed.add(el.uid)
            setSelUid(el.uid)
            onPick(el)
          }
        }
      }
      setMulti(seed)
      if (seed.size === 1 && g.moved) {
        const only = byUid.get([...seed][0])
        if (only) {
          setSelUid(only.uid)
          onPick(only)
        }
      }
      return
    }
    if (g.mode === 'group') {
      if (g.moved && g.movers && groupGhost) {
        props.onMoveMany?.(
          g.movers.map((m, i) => {
            const [ax, ay] = abs([groupGhost[i][0], groupGhost[i][1]])
            return { el: m, box: [Math.round(ax), Math.round(ay), Math.round(m.box![2]), Math.round(m.box![3])] as Box }
          }),
        )
      } else {
        setGroupGhost(null)
        // a click on a member without dragging selects just that one (as in most editors)
        if (g.el) {
          setMulti(new Set())
          setSelUid(g.el.uid)
          onPick(g.el)
        }
      }
      return
    }
    if (g.moved) {
      const d = drag
      setDrag(null)
      if (g.mode === 'reconnect' && g.el) {
        if (d?.over && d.targets?.has(d.over)) props.onReconnect?.(g.el, g.end!, d.over)
        else if (d?.over) props.onMessage?.(`${toolName} does not allow connecting “${g.el.name || g.el.type}” to “${byUid.get(d.over)?.name ?? 'that'}”`)
        return
      }
      if (g.mode !== 'pan' && g.el && ghost) {
        const [ax, ay] = abs([ghost[0], ghost[1]])
        const box: Box = [Math.round(ax), Math.round(ay), Math.round(ghost[2]), Math.round(ghost[3])]
        const status = g.mode === 'move' && d ? dropStatus(g.el, d) : 'move'
        if (status === 'move') props.onMove?.(g.el, box)
        else if (status === 'drop') props.onDrop?.({ element: g.el, target: d!.over!, at: [box[0], box[1]] })
        else {
          setGhost(null)
          const into = d?.over ? byUid.get(d.over)?.name || 'there' : 'the diagram'
          props.onMessage?.(status === 'pending' ? `still asking ${toolName} where it may go — try again` : `${toolName} does not allow moving “${g.el.name || g.el.type}” into “${into}”`)
        }
      } else setGhost(null)
      return
    }
    const el = hit(p[0], p[1])
    if (tool) {
      if (busy) return
      const t = toolTarget(el)
      if (t !== null) props.onToolClick?.(t, abs(p))
      return
    }
    // the pin badge on the selected box toggles its pin
    if (selEl?.pinned && selEl.box && props.onPin) {
      const bx = selEl.box[0] + selEl.box[2]
      const by = selEl.box[1]
      if (Math.hypot(p[0] - bx, p[1] - by) <= 9 / view.scale) {
        props.onPin(selEl, false)
        return
      }
    }
    setMulti(new Set())
    setSelUid(el?.uid ?? null)
    onPick(el)
  }

  // ---- touch (see Touch1): the mouse handlers are replayed with synthetic events for taps and long-press drags
  const fake = (x: number, y: number, buttons: number) =>
    ({ clientX: x, clientY: y, button: 0, buttons, ctrlKey: false, metaKey: false, shiftKey: false, altKey: false, preventDefault() {} }) as unknown as React.MouseEvent
  const onCanvas = (t: EventTarget | null) => t === host.current || !!(t as Element | null)?.closest?.('.diagram-canvas')
  const abortForwarded = () => {
    gesture.current = null
    setGhost(null)
    setGroupGhost(null)
    setMarquee(null)
    setDrag(null)
  }
  const endTouch1 = () => {
    const g = touchG.current
    if (g?.kind === 'one') window.clearTimeout(g.timer)
    setPressHint(null)
  }
  const onPointerDown = (e: React.PointerEvent) => {
    if (e.pointerType !== 'touch' || !onCanvas(e.target)) return
    e.preventDefault() // no emulated mouse events: these handlers do it all
    lastTouch.current = Date.now()
    host.current?.focus()
    fingers.current.set(e.pointerId, [e.clientX, e.clientY])
    const cur = touchG.current
    if (fingers.current.size === 1) {
      const g: Touch1 = { kind: 'one', id: e.pointerId, x0: e.clientX, y0: e.clientY, tx: view.tx, ty: view.ty, moved: false, timer: 0, pressed: null, forwarding: false }
      g.timer = window.setTimeout(() => {
        if (touchG.current !== g || g.moved || busy) return
        const p = toDiagram(g.x0, g.y0)
        const el = tool ? null : hit(p[0], p[1])
        g.pressed = { el }
        navigator.vibrate?.(15)
        // select it first (not on a handle of the selection: that drag resizes / reconnects what is selected)
        if (el && !nearHandle(p) && !(multi.size > 1 && multi.has(el.uid))) {
          setMulti(new Set())
          setSelUid(el.uid)
          onPick(el)
        }
        const canEdit = !!el && el.kind !== 'edge' && !!props.onMove
        const menu = !!props.onContextMenu && el?.kind !== 'note'
        setPressHint([canEdit && 'drag to move it', menu && 'release for the menu'].filter(Boolean).join(' · ') || null)
      }, LONG_PRESS_MS)
      touchG.current = g
    } else if (fingers.current.size === 2) {
      // a second finger: pinch (whatever the first one was doing)
      if (cur?.kind === 'one') {
        endTouch1()
        if (cur.forwarding) abortForwarded()
      }
      const [a, b] = [...fingers.current.values()]
      const r = host.current!.getBoundingClientRect()
      touchG.current = { kind: 'pinch', d0: Math.max(10, Math.hypot(a[0] - b[0], a[1] - b[1])), cx: (a[0] + b[0]) / 2 - r.left, cy: (a[1] + b[1]) / 2 - r.top, scale: view.scale, tx: view.tx, ty: view.ty }
    }
  }
  const onPointerMove = (e: React.PointerEvent) => {
    if (e.pointerType !== 'touch' || !fingers.current.has(e.pointerId)) return
    fingers.current.set(e.pointerId, [e.clientX, e.clientY])
    lastTouch.current = Date.now()
    const g = touchG.current
    if (g?.kind === 'pinch' && fingers.current.size >= 2) {
      const [a, b] = [...fingers.current.values()]
      const r = host.current!.getBoundingClientRect()
      const cx = (a[0] + b[0]) / 2 - r.left
      const cy = (a[1] + b[1]) / 2 - r.top
      const scale = Math.min(6, Math.max(0.1, (g.scale * Math.hypot(a[0] - b[0], a[1] - b[1])) / g.d0))
      // the diagram point under the starting centre stays under the fingers' centre
      setView({ scale, tx: cx - ((g.cx - g.tx) / g.scale) * scale, ty: cy - ((g.cy - g.ty) / g.scale) * scale })
      return
    }
    if (g?.kind !== 'one' || g.id !== e.pointerId) return
    const dx = e.clientX - g.x0
    const dy = e.clientY - g.y0
    if (!g.moved && Math.hypot(dx, dy) > TAP_SLOP) {
      g.moved = true
      window.clearTimeout(g.timer)
      if (g.pressed && !busy) {
        g.forwarding = true
        setPressHint(null)
        onMouseDown(fake(g.x0, g.y0, 1))
      }
    }
    if (!g.moved) return
    if (g.forwarding) onMouseMove(fake(e.clientX, e.clientY, 1))
    else setView((v) => ({ ...v, tx: g.tx + dx, ty: g.ty + dy }))
  }
  const onPointerUp = (e: React.PointerEvent) => {
    if (e.pointerType !== 'touch' || !fingers.current.has(e.pointerId)) return
    fingers.current.delete(e.pointerId)
    lastTouch.current = Date.now()
    const g = touchG.current
    const cancelled = e.type === 'pointercancel'
    if (g?.kind === 'pinch') {
      // one finger left: it pans on from where it is
      const rest = [...fingers.current.entries()][0]
      touchG.current = rest ? { kind: 'one', id: rest[0], x0: rest[1][0], y0: rest[1][1], tx: view.tx, ty: view.ty, moved: true, timer: 0, pressed: null, forwarding: false } : null
      lastTap.current = null
      return
    }
    if (g?.kind !== 'one' || g.id !== e.pointerId) return
    endTouch1()
    touchG.current = null
    if (g.forwarding) {
      if (cancelled) abortForwarded()
      else onMouseUp(fake(e.clientX, e.clientY, 0))
      return
    }
    if (cancelled || g.moved) return
    if (g.pressed) {
      if (props.onContextMenu && !tool && g.pressed.el?.kind !== 'note') props.onContextMenu(g.pressed.el, g.x0, g.y0)
      return
    }
    // a tap; a second one soon after at the same spot zooms in (and back to fit when already close)
    const now = Date.now()
    const lt = lastTap.current
    if (!tool && lt && now - lt.t < 320 && Math.hypot(e.clientX - lt.x, e.clientY - lt.y) < 30) {
      lastTap.current = null
      if (view.scale >= 2.5) fit()
      else {
        const r = host.current!.getBoundingClientRect()
        const px = e.clientX - r.left
        const py = e.clientY - r.top
        setView((v) => {
          const scale = Math.min(6, v.scale * 2)
          const f = scale / v.scale
          return { scale, tx: px - (px - v.tx) * f, ty: py - (py - v.ty) * f }
        })
      }
      return
    }
    lastTap.current = { t: now, x: e.clientX, y: e.clientY }
    onMouseDown(fake(e.clientX, e.clientY, 1))
    onMouseUp(fake(e.clientX, e.clientY, 0))
    // others see where we tapped (a finger has no hover to stream)
    const p = toDiagram(e.clientX, e.clientY)
    onCursor?.(p[0], p[1])
  }

  const onContextMenu = (e: React.MouseEvent) => {
    if (Date.now() - lastTouch.current < 1000) {
      e.preventDefault() // Android's own long-press menu: the touch handlers already handled the long press
      return
    }
    if (!props.onContextMenu || tool) return
    e.preventDefault()
    const p = toDiagram(e.clientX, e.clientY)
    const el = hit(p[0], p[1])
    if (el && !(multi.size > 1 && multi.has(el.uid))) {
      setMulti(new Set())
      setSelUid(el.uid)
      onPick(el)
    }
    props.onContextMenu(el, e.clientX, e.clientY)
  }

  // what the user sees (the assistant's context): after panning / zooming / selecting settles
  const onSeen = props.onSeen
  useEffect(() => {
    if (!onSeen || !map || !host.current) return
    const t = window.setTimeout(() => {
      const r = host.current?.getBoundingClientRect()
      if (!r || r.width < 60) return
      const [x0, y0] = [-view.tx / view.scale, -view.ty / view.scale]
      const [x1, y1] = [(r.width - (props.padRight ?? 0) - view.tx) / view.scale, (r.height - view.ty) / view.scale]
      const sem = (e: MapElement) => e.semanticId ?? e.targetId
      const boxed = map.elements.filter((e) => e.box && e.kind !== 'note' && sem(e))
      const inside = boxed.filter(({ box: [x, y, w, h] = [0, 0, 0, 0] }) => x < x1 && x + w > x0 && y < y1 && y + h > y0)
      const ids = (els: MapElement[]) => [...new Set(els.map(sem).filter((x): x is string => !!x))]
      onSeen({
        inView: inside.length === boxed.length ? null : ids(inside).slice(0, 150),
        selected: ids([...multi].map((u) => byUid.get(u)).filter((e): e is MapElement => !!e)),
      })
    }, 400)
    return () => window.clearTimeout(t)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [view, map, multi, onSeen, props.padRight])

  // views of model elements picked elsewhere (Capella Select ▸ …): a multi-selection here
  useEffect(() => {
    const want = props.selectSemantic
    if (!want || !map) return
    const ids = new Set(want.ids)
    const views = map.elements.filter((e) => (e.semanticId && ids.has(e.semanticId)) || (e.targetId && ids.has(e.targetId)))
    setMulti(new Set(views.map((v) => v.uid)))
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [props.selectSemantic?.nonce, map])

  // a deep link's element: its view selected and in the middle (after the first fit, which ran in a layout effect)
  const focused = useRef(0)
  useEffect(() => {
    const f = props.focus
    if (!f || !map || focused.current === f.nonce || !host.current) return
    const el = map.elements.find((e) => (e.semanticId === f.id || e.targetId === f.id) && e.box) ?? map.elements.find((e) => e.semanticId === f.id || e.targetId === f.id)
    focused.current = f.nonce
    if (!el) return
    setSelUid(el.uid)
    const [cx, cy] = center(el)
    const r = host.current.getBoundingClientRect()
    if (r.width < 60) return
    setView((v) => {
      const scale = Math.min(1.5, Math.max(v.scale, 0.8))
      return { scale, tx: r.width / 2 - cx * scale, ty: r.height / 2 - cy * scale }
    })
  }, [props.focus, map])

  /** moving a view: same container = plain move; another one = a Capella drop, if it accepts it */
  function dropStatus(el: MapElement, d: Drag): 'move' | 'drop' | 'none' | 'pending' {
    const over = d.over ?? ''
    if (over === (el.parent ?? '')) return 'move'
    if (!d.targets) return 'pending'
    return d.targets.has(over) ? 'drop' : 'none'
  }
  const g0 = gesture.current
  const moveStatus = drag && g0?.mode === 'move' && g0.el ? dropStatus(g0.el, drag) : null
  const treeDrag = drag?.key.startsWith('tree:') ? drag : null
  const dropOk = (d: Drag | null) => !!d && d.over !== null && !!d.targets?.has(d.over)

  const target = tool && pointer ? toolTarget(hover) : null
  const targetEl = target ? byUid.get(target) : null
  const sourceEl = tool?.source ? byUid.get(tool.source) : null
  const cursor = midPan ? 'grabbing' : busy ? 'progress' : tool ? (target !== null ? 'crosshair' : 'not-allowed') : hover ? 'pointer' : pointerMode === 'select' ? 'default' : 'grab'

  return (
    <div
      className={'diagram-host' + (tool ? ' tool-armed' : '')}
      ref={host}
      tabIndex={0}
      onKeyDown={onKeyDown}
      onKeyUp={(e) => {
        if (e.key === ' ') spaceDown.current = false
      }}
      onWheel={onWheel}
      onMouseDown={onMouseDown}
      onContextMenu={onContextMenu}
      onMouseMove={onMouseMove}
      onMouseUp={onMouseUp}
      onPointerDown={onPointerDown}
      onPointerMove={onPointerMove}
      onPointerUp={onPointerUp}
      onPointerCancel={onPointerUp}
      onAuxClick={(e) => {
        // Linux pastes the primary selection on middle click
        if (e.button === 1) e.preventDefault()
      }}
      onDragOver={(e) => {
        const t = dnd.current
        if (!t || !props.dropTargets || busy) return
        e.preventDefault()
        const p = toDiagram(e.clientX, e.clientY)
        if (!drag || drag.key !== 'tree:' + t.id) startDrag('tree:' + t.id, () => props.dropTargets?.({ id: t.id }))
        setOver(dropTargetAt(p[0], p[1], new Set(), drag?.targets))
        e.dataTransfer.dropEffect = dropOk(drag) ? 'copy' : 'none'
      }}
      onDragLeave={(e) => {
        if (!host.current?.contains(e.relatedTarget as Node)) setDrag(null)
      }}
      onDrop={(e) => {
        e.preventDefault()
        const t = dnd.current
        const d = drag
        setDrag(null)
        if (!t || !d) return
        const p = toDiagram(e.clientX, e.clientY)
        if (dropOk(d)) props.onDrop?.({ id: t.id, name: t.name, target: d.over!, at: abs(p) })
        else props.onMessage?.(d.targets ? `${toolName} does not show “${t.name ?? t.type}” there` : `still asking ${toolName} where it may go — try again`)
      }}
      onDoubleClick={(e) => {
        if (tool || Date.now() - lastTouch.current < 1000) return // a double tap zooms (touch handlers)
        const p = toDiagram(e.clientX, e.clientY)
        startRename(hit(p[0], p[1]))
      }}
      onMouseLeave={() => {
        gesture.current = null
        setMidPan(false)
        setGhost(null)
        setHover(null)
        setPointer(null)
        onCursor?.(null, null)
      }}
      style={{ cursor }}
    >
      {map && url && (
        <div
          className={'diagram-canvas' + (sheet ? '' : ' no-sheet')}
          style={{
            width: map.width,
            height: map.height,
            transform: `translate(${view.tx}px, ${view.ty}px) scale(${view.scale})`,
          }}
        >
          <img src={url} width={map.width} height={map.height} draggable={false} alt="" />
          <svg className="overlay" width={map.width} height={map.height} viewBox={`0 0 ${map.width} ${map.height}`}>
            {peers.map((p) => {
              const els = map.elements.filter((e) => p.selection && (e.semanticId === p.selection || e.targetId === p.selection))
              const c = colorFor(p.user)
              const tag = els.find((e) => e.box)?.box
              return (
                <g key={'peer' + p.client} style={{ color: c }} className="peer-sel">
                  {els.map((e) => shape(e, 'peer', view.scale))}
                  {tag && (
                    <g transform={`translate(${tag[0]}, ${tag[1]}) scale(${1 / view.scale})`}>
                      <rect x={0} y={-17} rx={3} width={p.user.length * 6.6 + 10} height={15} fill={c} />
                      <text x={5} y={-6} fill="#fff" fontSize={11} fontFamily="Inter, sans-serif">
                        {p.user}
                      </text>
                    </g>
                  )}
                </g>
              )
            })}
            {tool?.targets &&
              map.elements.filter((e) => tool.targets!.has(e.uid) && e.uid !== target).map((e) => shape(e, 'target', view.scale))}
            {tool && target === '' && (
              <rect className="target-on" x={1} y={1} width={map.width - 2} height={map.height - 2} strokeWidth={3 / view.scale} />
            )}
            {targetEl && shape(targetEl, 'target-on', view.scale)}
            {sourceEl && shape(sourceEl, 'sel', view.scale)}
            {sourceEl && pointer && (
              <line
                className="rubber"
                x1={center(sourceEl)[0]}
                y1={center(sourceEl)[1]}
                x2={pointer[0]}
                y2={pointer[1]}
                strokeWidth={2 / view.scale}
              />
            )}
            {drag?.targets &&
              map.elements.filter((e) => drag.targets!.has(e.uid) && e.uid !== drag.over).map((e) => shape(e, 'target', view.scale))}
            {drag && drag.over !== null && (moveStatus === null || moveStatus === 'drop' || moveStatus === 'none') &&
              (drag.over === ''
                ? (treeDrag || moveStatus) && (
                    <rect className={dropOk(drag) ? 'target-on' : 'target-bad'} x={1} y={1} width={map.width - 2} height={map.height - 2} strokeWidth={3 / view.scale} />
                  )
                : byUid.get(drag.over) && shape(byUid.get(drag.over)!, dropOk(drag) ? 'target-on' : 'target-bad', view.scale))}
            {g0?.mode === 'reconnect' && g0.el?.points && pointer && drag && (() => {
              const pts = g0.el!.points!
              const fixed = g0.end === 'source' ? pts[pts.length - 1] : pts[0]
              return <line className="rubber" x1={fixed[0]} y1={fixed[1]} x2={pointer[0]} y2={pointer[1]} strokeWidth={2 / view.scale} />
            })()}
            {!tool && selected.map((e) => shape(e, e === selEl ? 'sel' : 'sel2', view.scale))}
            {!tool && map && selected.filter((e) => e.kind === 'edge').flatMap((e) =>
              edgeLabels.filter((l) => l.owner === e.uid).map((l, i) => (
                <rect key={'lbl' + e.uid + i} className="sel-label" x={l.abs[0] - map.origin[0] - 3} y={l.abs[1] - map.origin[1] - 2}
                  width={l.abs[2] + 6} height={l.abs[3] + 4} rx={3} strokeWidth={1.5 / Math.max(view.scale, 0.3)} />
              )))}
            {!tool && selNote && shape(selNote, 'sel', view.scale)}
            {!tool && [...multi].map((u) => byUid.get(u)).filter((e) => e && !selected.includes(e)).map((e) => shape(e!, 'sel', view.scale))}
            {!tool && multi.size > 1 &&
              [...multi].map((u) => byUid.get(u)).filter((e) => e?.pinned && e.box).map((e) => (
                <g key={'mp' + e!.uid} transform={`translate(${e!.box![0] + e!.box![2]}, ${e!.box![1]}) scale(${1 / view.scale})`} className="pin-badge">
                  <circle cx={0} cy={0} r={8} />
                  <Pin x={-5.5} y={-5.5} width={11} height={11} strokeWidth={2.2} className="pin-glyph" />
                </g>
              ))}
            {marquee && <rect className="marquee" x={marquee[0]} y={marquee[1]} width={marquee[2]} height={marquee[3]} strokeWidth={1 / view.scale} />}
            {!tool && selEl?.kind === 'edge' && selEl.points && props.onReconnect &&
              [selEl.points[0], selEl.points[selEl.points.length - 1]].map((q, i) => (
                <circle key={'end' + i} className="handle" cx={q[0]} cy={q[1]} r={hk * 0.7} strokeWidth={1.5 / view.scale} />
              ))}
            {!tool && selEl?.pinned && selEl.box && (
              <g transform={`translate(${selEl.box[0] + selEl.box[2]}, ${selEl.box[1]}) scale(${1 / view.scale})`} className="pin-badge">
                <circle cx={0} cy={0} r={8} />
                <Pin x={-5.5} y={-5.5} width={11} height={11} strokeWidth={2.2} className="pin-glyph" />
              </g>
            )}
            {!tool && hover && !selected.includes(hover) && shape(hover, 'hover', view.scale)}
            {resizeHandle && !ghost && (
              <rect
                className="handle"
                x={resizeHandle[0] + resizeHandle[2] - hk / 2}
                y={resizeHandle[1] + resizeHandle[3] - hk / 2}
                width={hk}
                height={hk}
                strokeWidth={1 / view.scale}
              />
            )}
            {groupGhost?.map((b, i) => <rect key={i} className="ghost" x={b[0]} y={b[1]} width={b[2]} height={b[3]} strokeWidth={1.5 / view.scale} />)}
            {ghost && <rect className={'ghost' + (moveStatus === 'drop' ? ' ok' : moveStatus === 'none' ? ' bad' : '')} x={ghost[0]} y={ghost[1]} width={ghost[2]} height={ghost[3]} strokeWidth={1.5 / view.scale} />}
            {cursors.map((c) => (
              <g key={'cur' + c.client} transform={`translate(${c.x}, ${c.y}) scale(${1 / view.scale})`} className="peer-cursor">
                <path d="M0,0 L0,16 L4.5,12 L8,19 L10.5,18 L7,11 L13,11 Z" fill={colorFor(c.user)} stroke="#fff" strokeWidth={1.2} />
                <rect x={12} y={16} rx={3} width={c.user.length * 6.6 + 10} height={15} fill={colorFor(c.user)} />
                <text x={17} y={27} fill="#fff" fontSize={11} fontFamily="Inter, sans-serif">
                  {c.user}
                </text>
              </g>
            ))}
          </svg>
        </div>
      )}
      {editing && map && (
        <InlineEdit
          key={editing.el.uid}
          note={editing.el.kind === 'note'}
          initial={(editing.el.kind === 'note' ? editing.el.text : editing.el.name) ?? ''}
          selectAll={editing.el.kind === 'note' && (editing.el.text ?? '') === 'Note'}
          style={editing.el.kind === 'note' ? noteBox(editing.el, view) : inlineBox(editing.el, view)}
          onDone={(text) => {
            const el = editing.el
            setEditing(null)
            if (text !== null && text !== ((el.kind === 'note' ? el.text : el.name) ?? '')) props.onRename?.(el, text)
          }}
        />
      )}
      {tool ? (
        <div className="hover-tip tool-tip">
          <b>{tool.label}</b>
          <span className="muted">
            {tool.targets === null
              ? 'finding where it applies…'
              : tool.kind === 'edge'
                ? tool.source
                  ? 'click where the edge ends'
                  : 'click where the edge starts'
                : target === ''
                  ? 'click to place it on the diagram'
                  : targetEl
                    ? `click to apply in “${targetEl.name || targetEl.type}”`
                    : `${tool.targets.size} places it applies · Esc to cancel`}
          </span>
        </div>
      ) : (
        hover && !drag && (
          <div className="hover-tip">
            <Icon k={hover.icon} type={hover.type} /> <b>{hover.name || '(unnamed)'}</b> <span className="muted">{hover.type}</span>
          </div>
        )
      )}
      {!tool && multi.size > 1 && props.onPinMany && (() => {
        const els = [...multi].map((u) => byUid.get(u)).filter((e): e is MapElement => !!e)
        const pinnedOnes = els.filter((e) => e.pinned)
        return (
          <div className="sel-bar" onMouseDown={(e) => e.stopPropagation()} onMouseUp={(e) => e.stopPropagation()}>
            <b>{els.length} selected</b>
            <span className="muted small">{pinnedOnes.length} pinned</span>
            <button disabled={!pinnedOnes.length} onClick={() => props.onPinMany!(pinnedOnes.map((e) => e.uid), false)}>
              <PinOff size={13} /> Unpin {pinnedOnes.length || ''}
            </button>
            <button disabled={pinnedOnes.length === els.length} onClick={() => props.onPinMany!(els.filter((e) => !e.pinned).map((e) => e.uid), true)}>
              <Pin size={13} /> Pin {els.length - pinnedOnes.length || ''}
            </button>
            <button className="plain" title="Clear the multi-selection (Esc)" onClick={() => setMulti(new Set())}>
              <X size={14} />
            </button>
          </div>
        )
      })()}
      {!tool && multi.size <= 1 && selEl?.kind === 'note' && props.onRename && (
        <div className="sel-bar" onMouseDown={(e) => e.stopPropagation()} onMouseUp={(e) => e.stopPropagation()}>
          <StickyNote size={14} /> <b>{selEl.name || 'Note'}</b>
          <button onClick={() => startRename(selEl)} title="Edit the text (F2 or double-click)">
            <Pencil size={13} /> Edit
          </button>
        </div>
      )}
      {!tool && multi.size <= 1 && selEl && selEl.kind !== 'edge' && selEl.kind !== 'note' && props.onPin && (
        <div className="sel-bar" onMouseDown={(e) => e.stopPropagation()} onMouseUp={(e) => e.stopPropagation()}>
          <Icon k={selEl.icon} type={selEl.type} /> <b>{selEl.name || selEl.type}</b>
          <button
            className={selEl.pinned ? 'on' : ''}
            title={selEl.pinned ? 'Pinned: automatic layouts leave it where it is. Click to unpin.' : 'Not pinned: automatic layouts may move it. Click to pin.'}
            onClick={() => props.onPin!(selEl, !selEl.pinned)}
          >
            {selEl.pinned ? <><Pin size={13} /> pinned</> : <><PinOff size={13} /> not pinned</>}
          </button>
        </div>
      )}
      {pressHint && !drag && <div className="hover-tip tool-tip press-hint">{pressHint}</div>}
      {drag && (treeDrag || moveStatus || g0?.mode === 'reconnect') && (
        <div className="hover-tip tool-tip">
          {drag.targets === null
            ? `asking ${toolName} where it may go…`
            : g0?.mode === 'reconnect'
              ? dropOk(drag) ? 'release to reconnect here' : `${drag.targets.size} possible ends`
              : moveStatus === 'move'
                ? 'move (same container)'
                : dropOk(drag)
                  ? `release to ${treeDrag ? 'show it' : 'move it'} in “${drag.over === '' ? 'the diagram' : byUid.get(drag.over!)?.name}”`
                  : `not here · ${drag.targets.size} places accept it`}
        </div>
      )}
      <div className="diagram-bar" onMouseDown={(e) => e.stopPropagation()} onMouseUp={(e) => e.stopPropagation()}>
        <button className={pointerMode === 'pan' ? 'on' : ''} title="Pan (H): drag moves the view · Ctrl/Shift+drag selects · hold Space to pan in any mode" onClick={() => choosePointerMode('pan')}>
          <Hand size={16} />
        </button>
        <button className={pointerMode === 'select' ? 'on' : ''} title="Select (V): drag draws a selection rectangle · Ctrl/Shift+click adds or removes · Space+drag pans" onClick={() => choosePointerMode('select')}>
          <SquareDashedMousePointer size={16} />
        </button>
        <span className="sep" />
        <button onClick={fit} title="Fit to view">
          <Scan size={16} />
        </button>
        <button className={sheet ? 'on-soft' : ''} onClick={toggleSheet} title={sheet ? 'Showing the diagram on a white sheet: click for the bare infinite canvas' : 'Showing the bare infinite canvas: click to put the diagram on a white sheet'}>
          <SheetIcon size={16} />
        </button>
        <button className="zoom" onClick={() => setView((v) => ({ ...v, scale: 1 }))} title="Zoom level · click for 100%">
          {Math.round(view.scale * 100)}%
        </button>
        {props.actions && (
          <>
            <span className="sep" />
            {props.actions}
          </>
        )}
        {props.onUnpinAll && <span className="sep" />}
        {props.onUnpinAll && map && map.elements.some((e) => e.pinned) && (
          <button
            aria-label="Unpin all"
            title="Pinned elements keep their place in automatic layouts. Desktop Capella pins whatever was placed by hand, so older diagrams are mostly pinned."
            onClick={() => props.onUnpinAll!(map.elements.filter((e) => e.pinned).map((e) => e.uid))}
          >
            <PinOff size={15} /> <span><span className="lbl">Unpin all </span>({map.elements.filter((e) => e.pinned).length})</span>
          </button>
        )}
      </div>
      {(loading || busy) && <div className="diagram-msg">{busy ?? 'rendering…'}</div>}
      {error && <div className="diagram-msg error">{error}</div>}
    </div>
  )
}

function center(e: MapElement): [number, number] {
  if (e.box) return [e.box[0] + e.box[2] / 2, e.box[1] + e.box[3] / 2]
  const p = e.points ?? [[0, 0]]
  return p[Math.floor(p.length / 2)] as [number, number]
}

/**
 * The in-place editor of a note's text or an element's name. Leaving it (blur, a tap elsewhere) saves a changed text,
 * as do Enter (a name) or Ctrl/Cmd+Enter (a note) and the Save button; Esc or Cancel drops it. Either way it ends
 * once: the blur that follows Esc (the editor unmounting) saves nothing.
 */
function InlineEdit({ note, initial, selectAll, style, onDone }: { note: boolean; initial: string; selectAll: boolean; style: React.CSSProperties; onDone: (text: string | null) => void }) {
  const [text, setText] = useState(initial)
  const ended = useRef(false)
  const ref = useRef<HTMLTextAreaElement & HTMLInputElement>(null)
  const end = (t: string | null) => {
    if (ended.current) return
    ended.current = true
    onDone(t)
  }
  useEffect(() => {
    // the default text of a new note is replaced by typing; a name is selected as a whole too
    if (selectAll || !note) ref.current?.select()
  }, [selectAll, note])
  const common = {
    autoFocus: true,
    value: text,
    onChange: (e: React.ChangeEvent<HTMLTextAreaElement & HTMLInputElement>) => setText(e.target.value),
    onMouseDown: (e: React.MouseEvent) => e.stopPropagation(),
    onMouseUp: (e: React.MouseEvent) => e.stopPropagation(),
    onKeyDown: (e: React.KeyboardEvent) => {
      e.stopPropagation()
      if (e.key === 'Escape') end(null)
      else if (e.key === 'Enter' && (!note || e.ctrlKey || e.metaKey)) {
        e.preventDefault()
        end(text)
      }
    },
    onBlur: (e: React.FocusEvent) => {
      // a click on Cancel blurs first: that one is not a save
      if ((e.relatedTarget as HTMLElement | null)?.dataset?.inlineCancel) return
      end(text)
    },
  }
  const top = (Number(style.top) || 0) + (note ? Number(style.height) || 0 : 30) + 4
  return (
    <>
      {note ? (
        <textarea ref={ref} className="inline-rename inline-note" style={style} placeholder="Note text" {...common} />
      ) : (
        <input ref={ref} className="inline-rename" style={style} {...common} />
      )}
      <div className="inline-edit-actions" style={{ left: style.left, top }}>
        {/* mousedown kept from taking the focus: the editor's blur would end it before the click */}
        <button className="primary" onMouseDown={(e) => { e.preventDefault(); e.stopPropagation() }} onClick={() => end(text)} title={note ? 'Save (Ctrl+Enter, or click outside)' : 'Save (Enter, or click outside)'}>
          Save
        </button>
        <button data-inline-cancel="1" onMouseDown={(e) => { e.preventDefault(); e.stopPropagation() }} onClick={() => end(null)} title="Cancel (Esc)">
          Cancel
        </button>
        <span className="muted small">{note ? 'Ctrl+Enter' : 'Enter'} · Esc</span>
      </div>
    </>
  )
}

function noteBox(e: MapElement, v: View): React.CSSProperties {
  const [x, y, w, h] = e.box ?? [0, 0, 180, 70]
  return { left: v.tx + x * v.scale, top: v.ty + y * v.scale, width: Math.max(220, w * v.scale), height: Math.max(110, h * v.scale) }
}

function inlineBox(e: MapElement, v: View): React.CSSProperties {
  const [cx, cy] = center(e)
  const w = Math.max(140, (e.box?.[2] ?? 120) * v.scale)
  return { left: v.tx + cx * v.scale - w / 2, top: v.ty + (e.box ? e.box[1] * v.scale + 4 : cy * v.scale - 12), width: w }
}

function shape(e: MapElement, cls: string, scale: number) {
  const sw = (cls === 'sel' || cls === 'target-on' ? 3 : 2) / Math.max(scale, 0.3)
  if (e.points) {
    return (
      <polyline key={cls + e.uid} className={cls} points={e.points.map((p) => p.join(',')).join(' ')} strokeWidth={sw + 2} />
    )
  }
  const [x, y, w, h] = e.box!
  const pad = cls === 'peer' ? 4 : e.kind === 'port' ? 2 : 1
  return (
    <rect key={cls + e.uid} className={cls} x={x - pad} y={y - pad} width={w + 2 * pad} height={h + 2 * pad} rx={2} strokeWidth={sw} />
  )
}

function segDist(x: number, y: number, a: [number, number], b: [number, number]) {
  const dx = b[0] - a[0]
  const dy = b[1] - a[1]
  const l2 = dx * dx + dy * dy
  const t = l2 === 0 ? 0 : Math.max(0, Math.min(1, ((x - a[0]) * dx + (y - a[1]) * dy) / l2))
  return Math.hypot(x - (a[0] + t * dx), y - (a[1] + t * dy))
}
