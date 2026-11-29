// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

import { stereotypeNames } from './tool'
import { dnd, TREE_MIME } from './dnd'
import { ChevronDown, ChevronRight, FileText, Lock } from 'lucide-react'
import { useCallback, useEffect, useRef, useState } from 'react'
import { api, type ModelResource, type TreeItem } from './api'
import { Icon } from './Icon'
import { PeerDots } from './Avatar'
import { useLongPress } from './mobile'

type Level = { items: TreeItem[]; total: number; hidden?: number; loading: boolean; error?: string }

const ROOT = ''
const PAGE = 200

export type Reveal = { ids: string[]; token: number } | null
/** Levels to reload after a change (null ids = everything loaded). */
export type Refresh = { ids: string[] | null; token: number } | null

type Props = {
  selectedId: string | null
  openDiagramUid: string | null
  reveal: Reveal
  /** active explorer filter ids as csv; undefined = Capella's defaults */
  filters: string | undefined
  refresh: Refresh
  /** who (names) has which element selected or which diagram open */
  marks?: Map<string, string[]>
  onSelect: (item: TreeItem) => void
  onOpenRepresentation: (uid: string) => void
  /** right-click on an element or representation: Capella's context menu at that screen position */
  onContextMenu?: (item: TreeItem, x: number, y: number) => void
  /** model federation (feature "resources"): extra root files to show (imports, profiles, libraries; URIs) */
  external?: string[]
  /** the model's files by URI: a badge where an element lives in another file than its parent, a lock if read-only */
  resources?: Map<string, ModelResource>
}

/**
 * Lazy model tree: one request per expanded level, paginated ("load more"). Reveal walks a root->object id path,
 * loading only the levels (and pages) on that path, so it stays cheap on models with millions of objects.
 */
export function ModelTree({ selectedId, openDiagramUid, reveal, filters, refresh, marks, onSelect, onOpenRepresentation, onContextMenu, external, resources }: Props) {
  const [levels, setLevels] = useState<Record<string, Level>>({})
  const [expanded, setExpanded] = useState<Set<string>>(new Set())
  const levelsRef = useRef(levels)
  levelsRef.current = levels
  const box = useRef<HTMLDivElement>(null)
  const filtersRef = useRef(filters)
  filtersRef.current = filters
  const expandedRef = useRef(expanded)
  expandedRef.current = expanded
  const externalKey = (external ?? []).join(',')
  const externalRef = useRef(external)
  externalRef.current = external
  // touch: a long press opens the context menu (iOS has no contextmenu event; Android's would just repeat it)
  const longPress = useLongPress((item: TreeItem, x: number, y: number) => {
    if (!onContextMenu || item.kind === 'group') return
    if (item.kind !== 'representation') onSelect(item)
    onContextMenu(item, x, y)
  })

  const loadPage = useCallback(async (parent: string, offset: number): Promise<Level> => {
    setLevels((l) => ({ ...l, [parent]: { ...(l[parent] ?? { items: [], total: 0 }), loading: true } }))
    try {
      const page = await api.tree(parent || null, offset, PAGE, filtersRef.current, externalRef.current)
      setLevels((l) => {
        const prev = offset === 0 ? [] : (l[parent]?.items ?? [])
        return { ...l, [parent]: { items: [...prev, ...page.items], total: page.total, hidden: page.hidden, loading: false } }
      })
      const prev = offset === 0 ? [] : (levelsRef.current[parent]?.items ?? [])
      return { items: [...prev, ...page.items], total: page.total, hidden: page.hidden, loading: false }
    } catch (e) {
      setLevels((l) => ({ ...l, [parent]: { items: [], total: 0, loading: false, error: String(e) } }))
      throw e
    }
  }, [])

  // (re)load root and every expanded level whenever the filter set changes (and on mount)
  useEffect(() => {
    setLevels({})
    levelsRef.current = {}
    loadPage(ROOT, 0).catch(() => {})
    for (const id of expandedRef.current) loadPage(id, 0).catch(() => {})
  }, [filters, loadPage])

  // the external roots changed (a resource revealed, a model switch): reload the root level only
  const firstExternal = useRef(true)
  useEffect(() => {
    if (firstExternal.current) {
      firstExternal.current = false
      return
    }
    loadPage(ROOT, 0).catch(() => {})
  }, [externalKey, loadPage])

  const toggle = (item: TreeItem) => {
    setExpanded((s) => {
      const n = new Set(s)
      if (n.has(item.id)) n.delete(item.id)
      else {
        n.add(item.id)
        if (!levelsRef.current[item.id]) loadPage(item.id, 0).catch(() => {})
      }
      return n
    })
  }

  // live updates: reload the affected levels that are loaded (first page)
  useEffect(() => {
    if (!refresh) return
    const keys = refresh.ids === null ? Object.keys(levelsRef.current) : refresh.ids.filter((id) => levelsRef.current[id])
    for (const k of keys) loadPage(k, 0).catch(() => {})
  }, [refresh, loadPage])

  // reveal: make every ancestor expanded and loaded far enough to contain the next id on the path
  useEffect(() => {
    if (!reveal) return
    let cancelled = false
    ;(async () => {
      const ids = reveal.ids
      let parent = ROOT
      for (let i = 0; i < ids.length && !cancelled; i++) {
        let level = levelsRef.current[parent]
        if (!level || (level.items.length === 0 && level.total === 0)) level = await loadPage(parent, 0)
        // a root just added (an imported model, a profile): the root level may predate it
        if (parent === ROOT && !level.items.some((it) => it.id === ids[i])) level = await loadPage(ROOT, 0)
        while (!level.items.some((it) => it.id === ids[i]) && level.items.length < level.total && !cancelled) {
          level = await loadPage(parent, level.items.length)
        }
        if (i < ids.length - 1) {
          const id = ids[i]
          setExpanded((s) => (s.has(id) ? s : new Set(s).add(id)))
        }
        parent = ids[i]
      }
      requestAnimationFrame(() => {
        const el = box.current?.querySelector(`[data-id="${CSS.escape(ids[ids.length - 1])}"]`)
        el?.scrollIntoView({ block: 'center', behavior: 'smooth' })
      })
    })().catch(() => {})
    return () => {
      cancelled = true
    }
  }, [reveal, loadPage])

  const fileBadge = (item: TreeItem, parentRes: string | null | undefined) => {
    if (!resources?.size || item.kind !== 'object' || !item.resource) return null
    const r = resources.get(item.resource)
    const lock = r?.readOnly ? <Lock size={11} className="ro-lock" aria-label="read-only" /> : null
    if (parentRes === undefined || item.resource === parentRes) return lock
    const name = r?.name ?? item.resource.split('/').pop()
    const where = r?.path ?? item.resource
    return (
      <>
        {lock}
        <span className={`file-badge ${r?.kind ?? ''}`} title={`lives in ${where}${r ? ` (${r.kind}${r.readOnly ? ', read-only' : ''})` : ''}`}>
          <FileText size={10} /> {name}
        </span>
      </>
    )
  }

  const renderLevel = (parent: string, depth: number, parentRes?: string | null) => {
    const level = levels[parent]
    if (!level) return null
    return (
      <>
        {level.items.map((item) => {
          const isRep = item.kind === 'representation'
          const isGroup = item.kind === 'group'
          const open = expanded.has(item.id)
          const hasKids = !isRep && (item.childCount ?? 0) > 0
          const selected = isRep ? item.id === openDiagramUid : item.id === selectedId
          const { swallowClick, ...pressHandlers } = longPress(item)
          return (
            <div key={item.kind + item.id}>
              <div
                className={`row${selected ? ' selected' : ''}${isRep ? ' rep' : ''}${isGroup ? ' group-node' : ''}`}
                style={{ paddingLeft: 6 + depth * 14 }}
                data-id={item.id}
                draggable={item.kind === 'object'}
                onDragStart={(e) => {
                  dnd.current = { id: item.id, name: item.name, type: item.type }
                  e.dataTransfer.setData(TREE_MIME, item.id)
                  e.dataTransfer.setData('text/plain', item.name ?? item.id)
                  e.dataTransfer.effectAllowed = 'copy'
                }}
                onDragEnd={() => (dnd.current = null)}
                {...pressHandlers}
                onClick={() => !swallowClick() && (isRep ? onOpenRepresentation(item.id) : isGroup ? hasKids && toggle(item) : onSelect(item))}
                onContextMenu={(e) => {
                  if (!onContextMenu || isGroup) return
                  e.preventDefault()
                  if (swallowClick()) return // the long press already opened it
                  if (!isRep) onSelect(item)
                  onContextMenu(item, e.clientX, e.clientY)
                }}
                title={`${item.type ?? ''}  ${item.id}`}
              >
                <span
                  className={`twisty${hasKids ? '' : ' none'}`}
                  onClick={(e) => {
                    e.stopPropagation()
                    if (hasKids) toggle(item)
                  }}
                >
                  {hasKids ? (open ? <ChevronDown size={14} /> : <ChevronRight size={14} />) : ''}
                </span>
                <Icon k={item.icon} type={stereotypeNames(item.stereotypes)[0] ?? item.type} rep={isRep} />
                <span className="label">
                  {item.stereotypes?.length ? <span className="muted small stereo">«{stereotypeNames(item.stereotypes).join(', ')}» </span> : null}
                  {item.name || <i className="muted">{item.type}</i>}
                  {isRep && item.type && <span className="muted small"> {item.type}</span>}
                </span>
                {fileBadge(item, depth === 0 ? (item.resource && resources?.get(item.resource)?.kind === 'model' ? item.resource : null) : parentRes)}
                <PeerDots names={marks?.get(item.id) ?? []} />
                {hasKids && item.countKnown !== false && <span className="count">{item.childCount}</span>}
              </div>
              {open && renderLevel(item.id, depth + 1, item.resource)}
            </div>
          )
        })}
        {level.loading && <div className="row muted" style={{ paddingLeft: 20 + depth * 14 }}>loading…</div>}
        {!level.loading && !!level.hidden && level.items.length >= level.total && (
          <div className="row dim small filtered" style={{ paddingLeft: 26 + depth * 14 }} title="hidden by the active Project Explorer filters">
            {level.hidden} hidden by filters
          </div>
        )}
        {level.error && <div className="row error" style={{ paddingLeft: 20 + depth * 14 }}>{level.error}</div>}
        {!level.loading && level.items.length < level.total && (
          <div
            className="row more"
            style={{ paddingLeft: 20 + depth * 14 }}
            onClick={() => loadPage(parent, level.items.length).catch(() => {})}
          >
            load more ({level.items.length} of {level.total})
          </div>
        )}
      </>
    )
  }

  return (
    <div className="tree" ref={box}>
      {renderLevel(ROOT, 0)}
    </div>
  )
}

/** Two-letter badge from a metaclass (or stereotype) name: PhysicalComponent -> PC, LogicalFunction -> LF. */
export function badge(type: string | null | undefined): string {
  if (!type) return '?'
  const caps = type.replace(/[^A-Z]/g, '')
  return (caps.length >= 2 ? caps.slice(0, 2) : type.slice(0, 2)).toUpperCase()
}
