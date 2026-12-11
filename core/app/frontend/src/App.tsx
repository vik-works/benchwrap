// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { ArrowLeft, Check, ChevronRight, CircleAlert, Download, Eye, FilePlus2, Link2, FolderTree, Loader2, GitCommitHorizontal, Sparkles, History as HistoryIcon, House, ListTree, LogIn, PanelLeftClose, PanelLeftOpen, PanelRightClose, PanelRightOpen, Route, SlidersHorizontal, Trash2, Undo2, Users, WandSparkles, Workflow, X } from 'lucide-react'
import { api, clientId, jobRunning, type ChangeEvent, type BrowseResult, type DiagramInfo, type ImportJob, type ShareState, type MapElement, type ModelResource, type ObjectProps, type Resources, type RootModel, type Status, type TreeFilter } from './api'
import { makeTool, ToolContext } from './tool'
import { FilterMenu } from './FilterMenu'
import { History } from './History'
import { Avatar } from './Avatar'
import { getUser, setUser as storeUser } from './identity'
import type { Lock, Peer } from './api'
import type { PeerCursor } from './DiagramView'
import { DiagramList } from './DiagramList'
import { DiagramEditor } from './DiagramEditor'
import { ContextMenu, describeRun, type MenuRequest } from './ContextMenu'
import type { ToolMenuItem, TreeItem } from './api'
import { TableView } from './TableView'
import { Home, rememberRecent } from './Home'
import { ModelTree, type Refresh, type Reveal } from './ModelTree'
import { Properties } from './Properties'
import { Assistant } from './Assistant'
import { Splitter, useStoredFlag, useStoredWidth } from './Splitter'
import { ResourcesPanel } from './Resources'
import { apiUrl, lobbyApi, lobbyRoot, modelId, onInstanceState, parked, setInstanceState } from './base'
import { Lobby } from './Lobby'
import { Legal, legalHref, useLegalHash } from './Legal'
import { ReportIssue } from './ReportIssue'
import { InstanceNotice, keptTime, resumedAt, resumedHint, useKept, useNewerBuild, useResumedAt } from './InstanceNotice'
import { APP_VERSION } from './version'
import { MOBILE_QUERY, useMediaQuery } from './mobile'
import { Icon } from './Icon'
import { ImportCard, NewModel } from './NewModel'
import { CreationPanel } from './NewModelLobby'
import { ShareButton } from './Share'
import { linkFor, parseHash, shareLink, writeRoute, type Route as LinkRoute } from './deeplink'

const LEFT_W = 340
const RIGHT_W = 380
/** a collapsed side panel: a rail with its name */
const RAIL_W = 30
// puppet routes of the operations the diagram editor (and the Undo button) re-render after themselves; the feed's own
// echo of these is skipped. Others of ours (e.g. /set from Properties) re-render from the feed. A route missing here
// only costs one extra render.
const EDITOR_ROUTES = new Set(['/layout', '/move', '/tool', '/drop', '/reconnect', '/pin', '/directEdit', '/noteCreate',
  '/noteDelete', '/noteMove', '/noteText', '/filter', '/route', '/autoRoute', '/delete', '/undo', '/create'])

function Workbench() {
  const [status, setStatus] = useState<Status | null>(null)
  // what the puppet offers (its /capabilities): optional panels and requests are gated on it
  const tool = useMemo(() => makeTool(status?.tool, status?.capabilities, status?.public), [status])
  // the assistant: offered by the deployment (always, except in a public sandbox that does not switch it on), and shown
  // only while its language model answers (e.g. while the GPU box is up): re-checked every 30 s
  const assistantEnabled = !!status && (status.assistant ? status.assistant.enabled : !status.public)
  const [assistantUp, setAssistantUp] = useState(true)
  useEffect(() => {
    if (status?.assistant) setAssistantUp(status.assistant.available)
  }, [status])
  useEffect(() => {
    if (!assistantEnabled || !status?.assistant) return
    const t = window.setInterval(() => {
      api
        .agentInfo()
        .then((i) => setAssistantUp(i.available !== false))
        .catch(() => setAssistantUp(false))
    }, 30000)
    return () => window.clearInterval(t)
  }, [assistantEnabled, status?.assistant])
  const toolRef = useRef(tool)
  toolRef.current = tool
  const [tab, setTab] = useState<'model' | 'diagrams' | 'history' | 'resources'>('model')
  const [diagrams, setDiagrams] = useState<DiagramInfo[]>([])
  const [diagram, setDiagram] = useState<string | null>(null)
  // phone (MOBILE_QUERY): one pane at a time, picked in the bottom bar; desktop shows all three columns
  const mobile = useMediaQuery(MOBILE_QUERY)
  const [pane, setPane] = useState<'left' | 'main' | 'right'>('main')
  // deep links (#/diagram/<uid>?sel=<id>, #/object/<id>, &model=<handle>): the page's own one waits for the
  // backend (status, diagram list, root models); back / forward and edited hashes come through the same way
  const [pendingRoute, setPendingRoute] = useState<LinkRoute | null>(() => {
    const r = parseHash(location.hash)
    return r.kind === 'home' && !r.model ? null : r
  })
  const [diagramsLoaded, setDiagramsLoaded] = useState(false)
  /** a link for another root model than the open one: switching affects everyone here, so ask */
  const [modelAsk, setModelAsk] = useState<LinkRoute | null>(null)
  const [applying, setApplying] = useState(false)
  const [focus, setFocus] = useState<{ id: string; nonce: number } | null>(null)
  const [toast, setToast] = useState<string | null>(null)
  const toastTimer = useRef<number | undefined>(undefined)
  const showToast = useCallback((msg: string, ms = 3500) => {
    setToast(msg)
    window.clearTimeout(toastTimer.current)
    toastTimer.current = window.setTimeout(() => setToast(null), ms)
  }, [])
  /** open a diagram (or table); on a phone that also brings its pane to the front */
  const openDiagram = useCallback((uid: string | null) => {
    setDiagram(uid)
    setPane('main')
  }, [])
  const [version, setVersion] = useState(0)
  const [propsVersion, setPropsVersion] = useState(0)
  const [treeRefresh, setTreeRefresh] = useState<Refresh>(null)
  const [live, setLive] = useState<{ ok: boolean; last: ChangeEvent | null }>({ ok: false, last: null })
  const diagramIds = useRef<Set<string>>(new Set())
  const [user, setUserState] = useState<string | null>(getUser())
  // under the lobby: the proxy's identity (X-Forwarded-Email) wins over a chosen name; undefined = not asked yet
  const [lobbyUser, setLobbyUser] = useState<string | null | undefined>(modelId ? undefined : null)
  useEffect(() => {
    if (!modelId) return
    fetch(`${lobbyApi}/me`)
      .then((r) => r.json())
      .then((d: { user?: string | null }) => {
        setLobbyUser(d.user ?? null)
        if (d.user) setUserState(d.user)
      })
      .catch(() => setLobbyUser(null))
  }, [])
  // the lobby stopped this model's instance (idle reaper, kill switch): its proxy answers 503 {"state"}
  const [instanceDown, setInstanceDown] = useState<string | null>(null)
  useEffect(() => onInstanceState(setInstanceDown), [])
  const [peers, setPeers] = useState<Peer[]>([])
  const [locks, setLocks] = useState<Lock[]>([])
  const [historyVersion, setHistoryVersion] = useState(0)
  const [lastCommit, setLastCommit] = useState<string | null>(null)
  const [cursors, setCursors] = useState<Record<string, { diagram: string | null; x: number; y: number; t: number }>>({})
  const lastCursor = useRef(0)
  const rerender = useRef<number | undefined>(undefined)
  const [selectedId, setSelectedId] = useState<string | null>(null)
  /** what the user sees of the open diagram (DiagramView), for the assistant */
  const [seen, setSeen] = useState<{ inView: string[] | null; selected: string[] } | null>(null)
  const [obj, setObj] = useState<ObjectProps | null>(null)
  const [objLoading, setObjLoading] = useState(false)
  const [objError, setObjError] = useState<string | null>(null)
  const [reveal, setReveal] = useState<Reveal>(null)
  // model federation (feature "resources"): the model's files, the project's root models, extra tree roots
  const [resources, setResources] = useState<Resources | null>(null)
  const [resourcesError, setResourcesError] = useState<string | null>(null)
  const [rootModels, setRootModels] = useState<RootModel[]>([])
  const [external, setExternal] = useState<string[]>([])
  const [switching, setSwitching] = useState<string | null>(null)
  const resourceMap = useMemo(() => new Map((resources?.resources ?? []).map((r) => [r.uri, r])), [resources])
  const resourceMapRef = useRef(resourceMap)
  resourceMapRef.current = resourceMap
  const [browse, setBrowse] = useState<{ data: BrowseResult | null; loading: boolean; error: string | null }>({
    data: null,
    loading: false,
    error: null,
  })
  const [busy, setBusy] = useState<string | null>(null)
  // "New model from…" (importers): the session's current or last job, live from the "import" events
  const [importJob, setImportJob] = useState<ImportJob | null>(null)
  /** "Share in the lobby" (the lobby sets BENCHWRAP_LOBBY_SHARE): live from the "share" events */
  const [share, setShare] = useState<ShareState | null>(null)
  const [importOpen, setImportOpen] = useState<false | 'form' | 'job'>(false)
  /** the importer and parameters the dialog opens with (a link: #/import/<importer>?…, the lobby card's action) */
  const [importPreset, setImportPreset] = useState<{ importer: string; values: Record<string, string> } | null>(null)
  /** the job whose card was closed here; jobs seen running in this tab (only those get a card when finished) */
  const [importDismissed, setImportDismissed] = useState<string | null>(null)
  const importSeen = useRef<Set<string>>(new Set())
  /** when a resume of kept work began (lobby): Undo cannot reach what was done before */
  const resumed = useResumedAt()
  const [log, setLog] = useState<string>('')
  const revealToken = useRef(0)
  const [filterDefs, setFilterDefs] = useState<TreeFilter[]>([])
  // null = Capella's defaults (not stored); a set = the user's explicit choice (stored per browser)
  const [userFilters, setUserFilters] = useState<Set<string> | null>(() => {
    try {
      const v = localStorage.getItem('puppet.treeFilters')
      return v ? new Set(JSON.parse(v) as string[]) : null
    } catch {
      return null
    }
  })
  const [hiddenNotice, setHiddenNotice] = useState<{ name: string; filterIds: string[]; internal: boolean; ids: string[] } | null>(null)
  const filtersCsv = userFilters ? [...userFilters].sort().join(',') : undefined
  const filtersCsvRef = useRef(filtersCsv)
  filtersCsvRef.current = filtersCsv
  const activeFilters = userFilters ?? new Set(filterDefs.filter((f) => f.activeByDefault).map((f) => f.id))
  const setFilters = useCallback(
    (s: Set<string>) => {
      const defaults = filterDefs.filter((f) => f.activeByDefault).map((f) => f.id)
      const isDefault = s.size === defaults.length && defaults.every((id) => s.has(id))
      setUserFilters(isDefault ? null : s)
      try {
        if (isDefault) localStorage.removeItem('puppet.treeFilters')
        else localStorage.setItem('puppet.treeFilters', JSON.stringify([...s]))
      } catch {
        /* ignore */
      }
    },
    [filterDefs],
  )
  const [leftW, setLeftW] = useStoredWidth('puppet.leftWidth', LEFT_W)
  const [rightW, setRightW] = useStoredWidth('puppet.rightWidth', RIGHT_W)
  // collapsible side panels (stored per browser); collapsed they keep their content mounted, just hidden
  const [leftOpen, setLeftOpen] = useStoredFlag('puppet.leftOpen', true)
  const [rightOpen, setRightOpen] = useStoredFlag('puppet.rightOpen', true)
  const [assistantTab, setAssistantTab] = useStoredFlag('puppet.assistantTab', false)
  const assistantShown = assistantTab && assistantEnabled && assistantUp
  useEffect(() => {
    const key = (e: KeyboardEvent) => {
      if (e.ctrlKey || e.metaKey || e.altKey) return
      const t = e.target as HTMLElement | null
      if (t && (t.closest('input, textarea, select, [contenteditable="true"]') || t.isContentEditable)) return
      if (e.key === '[') setLeftOpen((v) => !v)
      else if (e.key === ']') setRightOpen((v) => !v)
    }
    window.addEventListener('keydown', key)
    return () => window.removeEventListener('keydown', key)
  }, [setLeftOpen, setRightOpen])

  useEffect(() => {
    api
      .status()
      .then((s) => {
        setStatus(s)
        document.title = s.tool ? `BenchWrap · ${s.tool}` : 'BenchWrap'
        if (s.capabilities?.features.includes('treeFilters')) api.treeFilters().then(setFilterDefs).catch((e) => setLog(String(e)))
      })
      .catch((e) => setStatus({ ok: false, puppet: '?', error: String(e) }))
    api
      .diagrams()
      .then((ds) => {
        setDiagrams(ds)
        setDiagramsLoaded(true)
        // the app starts on Home (Capella's activity explorer as an index, or the diagram list); recent diagrams are listed there
      })
      .catch((e) => setLog(String(e)))
  }, [])

  useEffect(() => {
    if (diagram) rememberRecent(diagram)
  }, [diagram])

  const importersOn = !!status?.importers
  useEffect(() => {
    if (!status?.share) {
      setShare(null)
      return
    }
    api.share().then(setShare).catch(() => setShare(null))
  }, [status?.share, status?.model])
  useEffect(() => {
    if (!importersOn) return
    api
      .importers()
      .then((d) => {
        if (d.job && jobRunning(d.job)) importSeen.current.add(d.job.id)
        setImportJob((j) => j ?? d.job)
      })
      .catch(() => {})
  }, [importersOn])

  const hasResources = tool.has('resources')
  const hasModel = !!status?.model
  const loadResources = useCallback(() => {
    if (!hasModel) {
      setResources(null)
      api
        .models()
        .then((m) => setRootModels(m.models))
        .catch(() => {})
      return
    }
    api
      .resources()
      .then((r) => {
        setResources(r)
        setResourcesError(null)
      })
      .catch((e) => setResourcesError(String(e)))
    api
      .models()
      .then((m) => setRootModels(m.models))
      .catch(() => {})
  }, [hasModel])
  const [resourcesVersion, setResourcesVersion] = useState(0)
  useEffect(() => {
    if (hasResources) loadResources()
  }, [hasResources, resourcesVersion, loadResources])
  // dirty flags follow the edits: re-read the file list shortly after changes while the tab is shown
  const resourcesTimer = useRef<number | undefined>(undefined)
  const tabRef = useRef(tab)
  tabRef.current = tab
  const resourcesSoon = useCallback(() => {
    if (!toolRef.current.has('resources') || tabRef.current !== 'resources') return
    window.clearTimeout(resourcesTimer.current)
    resourcesTimer.current = window.setTimeout(() => setResourcesVersion((v) => v + 1), 800)
  }, [])
  useEffect(() => {
    if (tab === 'resources') setResourcesVersion((v) => v + 1)
  }, [tab])

  /** Switch the session's model (everyone on this backend follows through the feed's "model" event). */
  const switchModel = useCallback(async (m: string) => {
    setSwitching(m)
    try {
      await api.openModel(m)
    } catch (e) {
      setLog(String(e))
    } finally {
      setSwitching(null)
    }
  }, [])

  // selection -> properties (the latest selection wins)
  useEffect(() => {
    if (!selectedId) {
      setObj(null)
      return
    }
    let cancelled = false
    setObjLoading(true)
    setObjError(null)
    api
      .object(selectedId)
      .then((o) => !cancelled && setObj(o))
      .catch((e) => !cancelled && setObjError(String(e)))
      .finally(() => !cancelled && setObjLoading(false))
    return () => {
      cancelled = true
    }
  }, [selectedId, propsVersion])

  // selection -> semantic browser, in parallel with the properties (it is the slower of the two); Capella only
  const canBrowse = tool.has('browse')
  useEffect(() => {
    if (!selectedId || !canBrowse) {
      setBrowse({ data: null, loading: false, error: null })
      return
    }
    let cancelled = false
    setBrowse((b) => ({ ...b, loading: true, error: null }))
    api
      .browse(selectedId)
      .then((d) => !cancelled && setBrowse({ data: d, loading: false, error: null }))
      .catch((e) => !cancelled && setBrowse({ data: null, loading: false, error: String(e) }))
    return () => {
      cancelled = true
    }
  }, [selectedId, propsVersion, canBrowse])

  /**
   * Re-read the diagram list. With dropGone, a diagram shown here that is no longer in it (deleted, or the model was
   * reopened without it) is closed instead of being asked for again and again.
   */
  const refreshDiagrams = useCallback(
    (dropGone: boolean) => {
      api
        .diagrams()
        .then((ds) => {
          setDiagrams(ds)
          setDiagramsLoaded(true)
          const d = diagramRef.current
          if (dropGone && d && !ds.some((x) => x.uid === d)) {
            setDiagram(null)
            showToast('The diagram you had open no longer exists')
          }
        })
        .catch(() => {})
    },
    [showToast],
  )

  // multiplayer M1: the puppet's change feed. Every committed operation (from any tab or user) arrives here once;
  // re-render the open diagram if it is affected, refresh properties of a touched selection, reload tree levels.
  const diagramRef = useRef(diagram)
  diagramRef.current = diagram
  const selectedRef = useRef(selectedId)
  selectedRef.current = selectedId
  useEffect(() => {
    // The browser reconnects an EventSource by itself after a dropped stream, but gives up for good on a non-200
    // answer (the lobby's 503 while the instance is stopped, a 502 while the backend restarts): then we retry, backing
    // off. After any gap events were missed, so the first open after it resynchronises everything.
    let es: EventSource | null = null
    let timer: number | undefined
    let delay = 2000
    let gap = false
    let closed = false
    const resync = () => {
      handle({ type: 'reset' })
      api.status().then(setStatus).catch(() => {})
      api
        .diagrams()
        .then((ds) => {
          setDiagrams(ds)
          setDiagramsLoaded(true)
        })
        .catch(() => {})
    }
    const connect = () => {
      if (closed) return
      if (parked()) {
        timer = window.setTimeout(connect, 5000) // stopped: no feed until a probe says otherwise (parked())
        return
      }
      const src = new EventSource(apiUrl(`/api/events?client=${clientId}`))
      es = src
      src.onopen = () => {
        setLive((l) => ({ ...l, ok: true }))
        setInstanceState(null)
        delay = 2000
        if (gap) {
          gap = false
          resync()
        }
      }
      src.onerror = () => {
        setLive((l) => ({ ...l, ok: false }))
        gap = true
        if (src.readyState === EventSource.CLOSED) {
          src.close()
          api.status().catch(() => {}) // under the lobby, a 503 here tells the banner why
          timer = window.setTimeout(connect, delay)
          delay = Math.min(delay * 2, 30000)
        }
      }
      src.onmessage = (m) => handle(JSON.parse(m.data) as ChangeEvent)
    }
    const handle = (e: ChangeEvent) => {
      if (e.type === 'import') {
        if (jobRunning(e.job)) importSeen.current.add(e.job.id)
        setImportJob(e.job)
        return
      }
      if (e.type === 'share') {
        setShare(e.share)
        if (e.by && e.by !== getUser()) showToast(e.share.shared ? `${e.by} shared this model in the lobby` : `${e.by} stopped sharing it in the lobby`)
        return
      }
      if (e.type === 'presence') {
        setPeers(e.peers.filter((p) => p.client !== clientId))
        return
      }
      if (e.type === 'commit') {
        setHistoryVersion((v) => v + 1)
        setLastCommit(`committed ${e.hash.slice(0, 7)} · ${e.author} · ${e.ms} ms`)
        return
      }
      if (e.type === 'push') {
        setHistoryVersion((v) => v + 1)
        if (!e.ok) setLastCommit(`push failed: ${e.error}`)
        return
      }
      if (e.type === 'tag') {
        setHistoryVersion((v) => v + 1)
        return
      }
      if (e.type === 'restored') {
        // the model's files are another version now: diagrams may be gone or back (the "reset" that follows reloads
        // the tree and the views)
        setHistoryVersion((v) => v + 1)
        api
          .diagrams()
          .then((ds) => {
            setDiagrams(ds)
            if (diagramRef.current && !ds.some((x) => x.uid === diagramRef.current)) setDiagram(null)
          })
          .catch(() => {})
        showToast(`${e.by ?? 'Someone'} restored the model to the version ${e.label ?? e.version?.slice(0, 7) ?? ''}. Undo starts over from here.`, 8000)
        return
      }
      if (e.type === 'commit-error') {
        setLastCommit(`commit failed: ${e.error}`)
        return
      }
      if (e.type === 'locks') {
        setLocks(e.locks)
        return
      }
      if (e.type === 'cursor') {
        if (e.client === clientId) return
        setCursors((c) => {
          const n = { ...c }
          if (e.x === null || e.y === null) delete n[e.client]
          else n[e.client] = { diagram: e.diagram, x: e.x, y: e.y, t: Date.now() }
          return n
        })
        return
      }
      if (e.type === 'model') {
        // the backend now serves another model: start over (the "reset" that follows reloads tree and views)
        setDiagram(null)
        setSelectedId(null)
        setExternal([])
        setResources(null)
        setStatus((s) => (s ? { ...s, model: e.model } : s)) // remounts the tree before the reset
        api.status().then(setStatus).catch(() => {})
        setDiagramsLoaded(false) // a deep link waiting for this model checks its diagrams against the new list
        api
          .diagrams()
          .then((ds) => {
            setDiagrams(ds)
            setDiagramsLoaded(true)
          })
          .catch(() => {})
        setResourcesVersion((v) => v + 1)
        setLog(`opened ${e.model.split('/').pop()}`)
        return
      }
      setLive({ ok: true, last: e })
      if (e.type === 'reset') {
        resourcesSoon()
        refreshDiagrams(true) // the model may have been reopened: diagrams made since its last save are gone
        setVersion((v) => v + 1)
        setPropsVersion((v) => v + 1)
        setTreeRefresh((r) => ({ ids: null, token: (r?.token ?? 0) + 1 }))
        return
      }
      // the diagram list: after the tool's list routes, and whenever an entry names a diagram the list does not have
      // (made by a script or someone else, brought back by an undo)
      if ((e.route && toolRef.current.diagramListRoutes.includes(e.route)) || e.diagrams.some((u) => !diagramsRef.current.some((x) => x.uid === u))) {
        refreshDiagrams(false)
      }
      const touched = Object.keys(e.objects)
      const d = diagramRef.current
      // Our own diagram-editor operations (ELK, moves, tools, undo, …) already re-render after their response; anything
      // else of ours (a rename in Properties, a tree menu or delete, …) must re-render from the feed like anyone's.
      const ownDiagramOp = e.client === clientId && !!e.route && EDITOR_ROUTES.has(e.route)
      if (d && !ownDiagramOp && (e.diagrams.includes(d) || touched.some((id) => diagramIds.current.has(id)))) {
        // at most one re-render per 120 ms, also while entries keep coming (a debounce would wait for a script to stop)
        if (rerender.current === undefined) {
          rerender.current = window.setTimeout(() => {
            rerender.current = undefined
            setVersion((v) => v + 1)
          }, 120)
        }
      }
      if (selectedRef.current && touched.includes(selectedRef.current)) setPropsVersion((v) => v + 1)
      if (e.treeParents.length) setTreeRefresh((r) => ({ ids: e.treeParents, token: (r?.token ?? 0) + 1 }))
      resourcesSoon()
    }
    connect()
    return () => {
      closed = true
      window.clearTimeout(timer)
      es?.close()
    }
  }, [resourcesSoon, refreshDiagrams])

  // presence: tell the others where we are (on every move) and that we are still here (heartbeat)
  useEffect(() => {
    if (!user) return
    // visible: shown to the others (the lobby never counts a heartbeat as activity: an idle tab must not keep the
    // instance running)
    const send = () => api.presence({ diagram, selection: selectedId, selectionName: obj?.id === selectedId ? (obj?.name ?? null) : null, visible: document.visibilityState === 'visible' }).catch(() => {})
    send()
    const t = window.setInterval(send, 10000)
    document.addEventListener('visibilitychange', send)
    return () => {
      window.clearInterval(t)
      document.removeEventListener('visibilitychange', send)
    }
  }, [user, diagram, selectedId, obj])

  // drop pointers that went quiet
  useEffect(() => {
    const t = window.setInterval(() => setCursors((c) => Object.fromEntries(Object.entries(c).filter(([, v]) => Date.now() - v.t < 8000))), 2000)
    return () => window.clearInterval(t)
  }, [])

  const sendCursor = useCallback(
    (x: number | null, y: number | null) => {
      if (!diagram || !user) return
      const now = Date.now()
      if (x !== null && now - lastCursor.current < 80) return // ~12 updates/s
      lastCursor.current = now
      api.cursor({ diagram, x, y }).catch(() => {})
    },
    [diagram, user],
  )

  const peersHere = peers.filter((p) => p.diagram === diagram)
  const peerCursors: PeerCursor[] = Object.entries(cursors)
    .filter(([c, v]) => v.diagram === diagram && peers.some((p) => p.client === c))
    .map(([c, v]) => ({ client: c, user: peers.find((p) => p.client === c)!.user, x: v.x, y: v.y }))
  const marks = new Map<string, string[]>()
  for (const p of peers) {
    for (const id of [p.selection, p.diagram]) {
      if (id) marks.set(id, [...new Set([...(marks.get(id) ?? []), p.user])])
    }
  }
  const follow = (p: Peer) => {
    if (p.diagram) openDiagram(p.diagram)
    if (p.selection) selectAndReveal(p.selection)
  }

  /**
   * Select an object and reveal it in the model tree (diagram click, reference chip, breadcrumb, "Show in tree").
   * If explorer filters hide it (or an ancestor), reveal the nearest visible ancestor and offer to lift those filters,
   * like Capella's "Show in Project Explorer".
   */
  const selectAndReveal = useCallback(async (id: string) => {
    setSelectedId(id)
    setTab('model')
    try {
      const o = await api.object(id, filtersCsvRef.current)
      const res = o.resource ? resourceMapRef.current.get(o.resource) : undefined
      if (res && (res.kind === 'import' || res.kind === 'profile' || res.kind === 'library')) {
        setExternal((x) => (x.includes(res.uri) ? x : [...x, res.uri]))
      }
      const steps = o.treePath.steps
      const firstHidden = steps.findIndex((s) => s.hiddenBy?.length)
      const visible = firstHidden < 0 ? steps : steps.slice(0, firstHidden)
      revealToken.current += 1
      setReveal({ ids: visible.map((s) => s.id), token: revealToken.current })
      if (firstHidden >= 0) {
        const by = [...new Set(steps.flatMap((s) => s.hiddenBy ?? []))]
        setHiddenNotice({
          name: o.name ?? o.type,
          filterIds: by.filter((f) => !f.startsWith('internal:')),
          internal: by.some((f) => f.startsWith('internal:')),
          ids: steps.map((s) => s.id),
        })
      } else {
        setHiddenNotice(o.treePath.complete ? null : { name: o.name ?? o.type, filterIds: [], internal: true, ids: [] })
      }
    } catch (e) {
      setLog(String(e))
    }
  }, [])

  /** Resources tab: a file's roots in the model tree (another file's roots are added as extra tree roots). */
  const revealResource = (r: ModelResource) => {
    if (r.kind === 'diagrams') {
      const d = r.roots.find((x) => diagrams.some((dd) => dd.uid === x.id))
      if (d) openDiagram(d.id)
      else setLog(`${r.name ?? r.uri}: no diagram of this model in it`)
      return
    }
    const first = r.roots[0]
    if (!first) {
      setLog(`${r.name ?? r.uri} has no model elements`)
      return
    }
    if (r.kind === 'import' || r.kind === 'profile' || r.kind === 'library') {
      setExternal((x) => (x.includes(r.uri) ? x : [...x, r.uri]))
    }
    void selectAndReveal(first.id)
  }

  const liftFilters = () => {
    if (!hiddenNotice) return
    const n = new Set(activeFilters)
    hiddenNotice.filterIds.forEach((f) => n.delete(f))
    setFilters(n)
    revealToken.current += 1
    setReveal({ ids: hiddenNotice.ids, token: revealToken.current })
    setHiddenNotice(null)
  }
  const filterName = (id: string) => filterDefs.find((f) => f.id === id)?.name ?? id

  // ---- deep links
  const diagramsRef = useRef(diagrams)
  diagramsRef.current = diagrams
  /** the route as the model handle goes into links: only when the backend serves several root models */
  const linkModel = hasResources && rootModels.length > 1 ? (status?.model ?? undefined) : undefined
  const applyRoute = useCallback(
    async (r: LinkRoute) => {
      setApplying(true)
      try {
        if (r.kind === 'import') return // opens the dialog instead (the effect below)
        if (r.kind === 'home') {
          setDiagram(null)
          setSelectedId(null)
          setPane('main')
          return
        }
        if (r.kind === 'diagram') {
          if (!diagramsRef.current.some((d) => d.uid === r.uid)) {
            showToast('That diagram no longer exists')
            setDiagram(null)
            setPane('main')
            writeRoute({ kind: 'home' }, false)
            return
          }
          setDiagram(r.uid)
          setPane('main')
          if (!r.sel) {
            setSelectedId(null)
            return
          }
          try {
            await api.object(r.sel)
          } catch {
            showToast('That element no longer exists')
            setSelectedId(null)
            writeRoute({ ...r, sel: undefined }, false)
            return
          }
          void selectAndReveal(r.sel)
          setFocus({ id: r.sel, nonce: Date.now() })
          return
        }
        try {
          await api.object(r.id)
        } catch {
          showToast('That element no longer exists')
          writeRoute({ kind: 'home' }, false)
          return
        }
        setDiagram(null)
        void selectAndReveal(r.id)
        setPane('right')
      } finally {
        setApplying(false)
      }
    },
    [selectAndReveal, showToast],
  )
  /** the model a link's "Open it" is switching to: its route waits for the switch */
  const linkSwitch = useRef<string | null>(null)
  // #/import/<importer>?…: "New model from…" open on it, once the session is ready (also an empty one: no diagrams)
  useEffect(() => {
    if (pendingRoute?.kind !== 'import' || !status?.ok) return
    const r = pendingRoute
    setPendingRoute(null)
    if (!status.importers) {
      showToast('This session offers no importer')
      return
    }
    setImportPreset({ importer: r.importer, values: r.params })
    setImportOpen(jobRunning(importJob) ? 'job' : 'form')
  }, [pendingRoute, status, importJob, showToast])
  useEffect(() => {
    if (!pendingRoute || pendingRoute.kind === 'import' || !status?.ok || !diagramsLoaded) return
    const r = pendingRoute
    if (r.model && hasResources && status.model !== r.model) {
      if (!rootModels.length || linkSwitch.current === r.model) return // not known yet, or switching to it now
      setPendingRoute(null)
      if (rootModels.some((m) => m.model === r.model)) setModelAsk(r)
      else showToast(`That link is for the model ${r.model}, which this workspace does not have`)
      return
    }
    linkSwitch.current = null
    setPendingRoute(null)
    void applyRoute(r)
  }, [pendingRoute, status, diagramsLoaded, rootModels, hasResources, applyRoute, showToast])
  // back / forward, or a hash typed into the address bar
  const lastHash = useRef(location.hash)
  useEffect(() => {
    const on = () => {
      if (location.hash === lastHash.current) return // popstate and hashchange for the same step
      lastHash.current = location.hash
      setModelAsk(null)
      setPendingRoute(parseHash(location.hash))
    }
    window.addEventListener('popstate', on)
    window.addEventListener('hashchange', on)
    return () => {
      window.removeEventListener('popstate', on)
      window.removeEventListener('hashchange', on)
    }
  }, [])
  // the URL follows what is shown: opening another diagram is a new history entry (Back returns), a selection replaces it
  useEffect(() => {
    if (pendingRoute || modelAsk || applying || !status?.ok) return
    const r: LinkRoute = diagram
      ? { kind: 'diagram', uid: diagram, sel: selectedId ?? undefined, model: linkModel }
      : selectedId
        ? { kind: 'object', id: selectedId, model: linkModel }
        : { kind: 'home', model: linkModel }
    const prev = parseHash(location.hash)
    const prevDiagram = prev.kind === 'diagram' ? prev.uid : null
    writeRoute(r, prevDiagram !== diagram)
    lastHash.current = location.hash
  }, [diagram, selectedId, linkModel, pendingRoute, modelAsk, applying, status?.ok])

  /** a link to an element: on the open diagram when it is shown there, else on its own */
  const elementRoute = (id: string): LinkRoute =>
    diagram && diagramIds.current.has(id) ? { kind: 'diagram', uid: diagram, sel: id, model: linkModel } : { kind: 'object', id, model: linkModel }
  const copyLink = async (r: LinkRoute, title: string) => {
    const url = linkFor(r)
    const res = await shareLink(url, title, mobile)
    if (res === 'failed') showToast(`Copy this link: ${url}`, 12000)
    else showToast(res === 'shared' ? 'Link shared' : 'Link copied')
  }
  const currentRoute = (): LinkRoute =>
    diagram ? { kind: 'diagram', uid: diagram, sel: selectedId ?? undefined, model: linkModel } : selectedId ? { kind: 'object', id: selectedId, model: linkModel } : { kind: 'home', model: linkModel }

  const onPick = useCallback(
    (el: MapElement | null) => {
      if (!el) {
        setSelectedId(null)
        return
      }
      if (el.semanticId) selectAndReveal(el.semanticId)
      else setSelectedId(null) // a note: no model element behind it
    },
    [selectAndReveal],
  )

  // ---- Capella's own context menu on the model tree (read from the real Project Explorer in the puppet)
  const [treeMenu, setTreeMenu] = useState<(MenuRequest & { item: TreeItem }) | null>(null)
  const [treeDeleting, setTreeDeleting] = useState<TreeItem | null>(null)
  const [treeRenaming, setTreeRenaming] = useState<{ item: TreeItem; target: MenuRequest['target']; path: string[]; name: string } | null>(null)
  const runRename = (r: NonNullable<typeof treeRenaming>) => {
    setTreeRenaming(null)
    const name = r.name.trim()
    if (!name || name === r.item.name) return
    setLog('Renaming…')
    api
      .menuRun(r.target, r.path, name)
      .then((res) => {
        setLog(res.changed ? `renamed “${r.item.name || r.item.type}” → “${name}”` : `${tool.name} did not rename it`)
        if (res.changed) setVersion((v) => v + 1)
      })
      .catch((e) => setLog(`rename failed: ${String(e).replace(/^Error: /, '')}`))
  }
  const createRepresentation = (id: string, kind: string) => {
    setLog(`creating “${kind}”…`)
    api
      .createDiagram(id, kind)
      .then((r) => {
        setLog(`created “${r.name}”`)
        api.diagrams().then(setDiagrams).catch(() => {})
        openDiagram(r.uid)
      })
      .catch((e) => setLog(`creating “${kind}” failed: ${String(e).replace(/^Error: /, '')}`))
  }
  const onTreeMenuPick = (path: string[], mi: ToolMenuItem) => {
    const m = treeMenu
    setTreeMenu(null)
    if (!m) return
    const it = m.item
    switch (mi.mode) {
      case 'delete':
        setTreeDeleting(it)
        return
      case 'rename':
        setTreeRenaming({ item: it, target: m.target, path, name: it.name ?? '' })
        return
      case 'select':
        void selectAndReveal(it.id)
        return
      case 'newDiagram':
        createRepresentation(it.id, path[path.length - 1])
        return
    }
    setLog(`${path[path.length - 1]}…`)
    api
      .menuRun(m.target, path)
      .then(async (r) => {
        if (mi.mode === 'copy') {
          if (!r.text) return setLog(`${path.join(' ▸ ')}: ${tool.name} copied nothing`)
          await navigator.clipboard.writeText(r.text).catch(() => {})
          return setLog(`copied “${r.text.length > 80 ? r.text.slice(0, 80) + '…' : r.text}”`)
        }
        if (r.created?.length) void selectAndReveal(r.created[0])
        else if (path[0].startsWith('Show Related') && r.selection.length) void selectAndReveal(r.selection[0])
        setLog(describeRun(path, r, tool.name))
        if (r.changed) setVersion((v) => v + 1)
      })
      .catch((e) => setLog(`${path.join(' ▸ ')} failed: ${String(e).replace(/^Error: /, '')}`))
  }

  const current = diagrams.find((d) => d.uid === diagram)
  // a representation we don't know yet (the list predates it, e.g. made elsewhere, or a table from before tables were
  // listed): re-read the list instead of guessing it is a diagram
  const [relisted, setRelisted] = useState<string | null>(null)
  const relisting = useRef<string | null>(null)
  useEffect(() => {
    if (diagram && !current && relisted !== diagram && relisting.current !== diagram && diagrams.length) {
      const asked = diagram
      relisting.current = asked
      api
        .diagrams()
        .then(setDiagrams)
        .catch(() => {})
        .finally(() => setRelisted(asked))
    }
  }, [diagram, current, relisted, diagrams.length])
  const unknownYet = !!diagram && !current && relisted !== diagram
  const isSequence = !!current && tool.isSequence(current.kind)
  const elkAllowed = !!current && !isSequence && tool.has('layout')

  const run = async (label: string, f: () => Promise<string>) => {
    setBusy(label)
    try {
      setLog(await f())
      setVersion((v) => v + 1)
    } catch (e) {
      setLog(`${label} failed: ${e}`)
    } finally {
      setBusy(null)
    }
  }

  /** a sidebar tab's classes: with too little room the others show their icon only (container query in index.css) */
  const sideTab = (t: typeof tab) => `side-tab ${hasResources ? 'n4' : 'n3'}${tab === t ? ' on' : ''}`
  /** phone: the bottom bar; a sidebar tab brings the sidebar to the front with that tab */
  const showSide = (t: typeof tab) => {
    setTab(t)
    setPane('left')
  }

  // diagram actions, shown in the diagram's own toolbar
  const layoutActions = (
    <>
      <button
        disabled={!elkAllowed || !!busy}
        aria-label="Auto layout"
        title={elkAllowed ? 'Lay out this diagram with ELK and write it back into the Sirius notation' : 'not for sequence diagrams'}
        onClick={() =>
          run('ELK layout', async () => {
            const r = await api.elk(diagram!)
            const t = r.timings
            const k = r.pinnedKept
            const kept = k ? ` · ${k.kept} boxes kept in place (pinned, or holding pinned ones), ${k.moved} moved, ${k.rerouted} edges routed around them` : ''
            return `ELK layout: ${r.nodes} nodes/ports, ${r.edges} edges, ${r.labelsMoved} labels${kept} · elk ${t.elkMs} ms, apply ${t.applyMs} ms`
          })
        }
      >
        <WandSparkles size={15} /> <span className="lbl">{busy === 'ELK layout' ? 'Laying out…' : 'Auto layout'}</span>
      </button>
      <button
        disabled={!elkAllowed || !!busy}
        aria-label="Route edges"
        title="Re-route every edge around the boxes as they are (libavoid); boxes do not move"
        onClick={() =>
          run('Route edges', async () => {
            const r = await api.route(diagram!)
            return `routed ${r.edges} edges in ${r.routerMs} ms (${r.ms} ms in all)`
          })
        }
      >
        <Route size={15} /> <span className="lbl">{busy === 'Route edges' ? 'Routing…' : 'Route edges'}</span>
      </button>
    </>
  )

  return (
    <ToolContext.Provider value={tool}>
    <div
      className={'app' + (mobile ? ` mobile pane-${pane}` : '')}
      style={mobile ? undefined : { gridTemplateColumns: `${leftOpen ? leftW : RAIL_W}px 1fr ${rightOpen ? rightW : RAIL_W}px` }}
    >
      <header>
        {modelId && (
          <a className="lobby-link" href={lobbyRoot} title="Back to the model selection">
            <ArrowLeft size={13} /> <span className="lbl">Lobby</span>
          </a>
        )}
        <div className="brand">
          BenchWrap{status?.tool && <span className="dim"> · {status.tool}</span>}
        </div>
        <button
          className={'home-btn' + (diagram ? '' : ' on')}
          onClick={() => openDiagram(null)}
          title={tool.has('home') ? "Home: Capella's activities per layer, and every diagram" : 'Home: every diagram'}
        >
          <House size={15} />
        </button>
        {hasResources && rootModels.length > 0 && (
          <select
            className="model-select"
            value={status?.model ?? ''}
            disabled={!!switching}
            title="The model this session works on (root models of the workspace; switching applies to everyone here)"
            onChange={(e) => void switchModel(e.target.value)}
          >
            {[...new Set(rootModels.map((m) => m.project))].map((p) => (
              <optgroup key={p} label={p}>
                {rootModels
                  .filter((m) => m.project === p)
                  .map((m) => (
                    <option key={m.model} value={m.model}>
                      {m.name}
                    </option>
                  ))}
              </optgroup>
            ))}
          </select>
        )}
        <div className="title">{current ? current.name : diagram ? '…' : 'Home'}</div>
        <button
          className="link-btn"
          title="Copy a link to what is shown here (the diagram and the selected element)"
          aria-label="Copy link"
          onClick={() => void copyLink(currentRoute(), current?.name ?? 'BenchWrap')}
        >
          <Link2 size={15} /> <span className="lbl">Copy link</span>
        </button>
        {status?.importers && (
          <button
            className="link-btn"
            title="Make a new model from a document or another source (an importer); it opens for everyone in this session"
            aria-label="New model from…"
            onClick={() => setImportOpen(jobRunning(importJob) || (importJob && importSeen.current.has(importJob.id) && importDismissed !== importJob.id) ? 'job' : 'form')}
          >
            <FilePlus2 size={15} /> <span className="lbl">New model from…</span>
          </button>
        )}
        {status?.download && (
          <a
            className="link-btn button-like"
            href={apiUrl('/api/model/download')}
            download
            title="Download the model's project (a zip) to open in your own modelling tool: File > Import > Existing Projects into Workspace > Select archive file"
            aria-label="Download model"
          >
            <Download size={15} /> <span className="lbl">Download model</span>
          </a>
        )}
        {modelId && <ShareButton share={share} onChange={setShare} />}
        <div className="actions">
          <button
            disabled={!!busy}
            onClick={() =>
              run('Undo', async () => {
                const r = await api.undo()
                // diagram-only changes from before a resume that undo from the history went past (or stopped at)
                const skipped = r.skipped?.length
                  ? ` · not undone: ${r.skipped.map((s) => s.subject).join('; ')} (diagram layout and notes from before the resume can't be undone)`
                  : ''
                if (r.undone && r.how === 'history') return `undid “${r.subject}” (from the history)${skipped}`
                if (r.undone) return `undid your change${r.seq != null ? ` #${r.seq}` : ''} (${r.how === 'stack' ? 'it was the latest' : 'exact inverse'})`
                // a resumed instance is a new puppet: what was done before it started is undone from the history
                const since = r.how === 'history' ? null : await resumedAt()
                return `can't undo: ${r.reason}${skipped}${since ? ` · ${resumedHint(since)}` : ''}`
              })
            }
            title={`Undo your own latest change (refused if someone has changed the same elements since)${resumed ? `. ${resumedHint(resumed)}` : ''}`}
            className="icon-btn"
          >
            <Undo2 size={15} /> <span className="lbl">Undo</span>
          </button>
        </div>
        <ReportIssue view={diagram ? 'diagram' : 'home'} />
        <PeersButton variant={mobile ? 'count' : 'avatars'} peers={peers} user={user} diagrams={diagrams} onFollow={follow} onRename={() => setUserState(null)} />
        <div className={`status ${status?.ok ? 'ok' : 'bad'}`} title={status?.error ?? status?.model ?? undefined}>
          ● <span className="lbl">{status ? `${status.tool ?? 'puppet'}${status.ok ? '' : ' down'}` : '…'}</span>
        </div>
      </header>

      <aside className={'left' + (leftOpen || mobile ? '' : ' collapsed')}>
        {!leftOpen && (
          <button className="rail" onClick={() => setLeftOpen(true)} title="Show the panel ([)">
            <PanelLeftOpen size={15} />
            <span>{tab === 'model' ? 'Model' : tab === 'diagrams' ? 'Diagrams' : tab === 'resources' ? 'Resources' : 'History'}</span>
          </button>
        )}
        {leftOpen && <Splitter edge="right" width={leftW} min={200} max={700} initial={LEFT_W} onChange={setLeftW} />}
        {mobile && hasResources && (tab === 'model' || tab === 'resources') && (
          <div className="mobile-seg" role="tablist" aria-label="Model or files">
            <button role="tab" aria-selected={tab === 'model'} className={tab === 'model' ? 'on' : ''} onClick={() => setTab('model')}>
              <ListTree size={15} /> Model
            </button>
            <button role="tab" aria-selected={tab === 'resources'} className={tab === 'resources' ? 'on' : ''} onClick={() => setTab('resources')}>
              <FolderTree size={15} /> Files
            </button>
          </div>
        )}
        <div className="tabs">
          <button className={sideTab('model')} onClick={() => setTab('model')} title="Model" aria-label="Model">
            <ListTree size={14} /> <span className="lbl">Model</span>
          </button>
          <button className={sideTab('diagrams')} onClick={() => setTab('diagrams')} title={`Diagrams (${diagrams.length})`} aria-label="Diagrams">
            <Workflow size={14} /> <span className="lbl">Diagrams <span className="count">{diagrams.length}</span></span>
          </button>
          {hasResources && (
            <button className={sideTab('resources')} onClick={() => setTab('resources')} title="Resources: the files the model is made of" aria-label="Resources">
              <FolderTree size={14} /> <span className="lbl">Resources</span>
            </button>
          )}
          <button className={sideTab('history')} onClick={() => setTab('history')} title="History" aria-label="History">
            <HistoryIcon size={14} /> <span className="lbl">History</span>
          </button>
          <span className="spacer" />
          {tab === 'model' && filterDefs.length > 0 && <FilterMenu filters={filterDefs} active={activeFilters} onChange={setFilters} />}
          <button className="collapse" onClick={() => setLeftOpen(false)} title="Hide this panel ([)">
            <PanelLeftClose size={15} />
          </button>
        </div>
        {tab === 'model' && hiddenNotice && (
          <div className="notice">
            <div>
              <b>{hiddenNotice.name}</b>{' '}
              {hiddenNotice.filterIds.length > 0 ? (
                <>is hidden in the tree by {hiddenNotice.filterIds.length > 1 ? 'filters' : 'the filter'} {hiddenNotice.filterIds.map(filterName).join(', ')}.</>
              ) : (
                <>is not shown in the Project Explorer tree.</>
              )}
            </div>
            <div className="notice-actions">
              {hiddenNotice.filterIds.length > 0 && <button onClick={liftFilters}><Eye size={13} /> Show it (disable {hiddenNotice.filterIds.length > 1 ? 'filters' : 'filter'})</button>}
              <button onClick={() => setHiddenNotice(null)}><X size={13} /> Dismiss</button>
            </div>
          </div>
        )}
        <div style={{ display: tab === 'model' ? 'contents' : 'none' }}>
          <ModelTree
            key={hasResources ? (status?.model ?? '') : ''} // another model: a fresh tree (nothing expanded)
            selectedId={selectedId}
            openDiagramUid={diagram}
            reveal={reveal}
            filters={filtersCsv}
            refresh={treeRefresh}
            marks={marks}
            external={hasResources ? external : undefined}
            resources={hasResources ? resourceMap : undefined}
            onSelect={(it) => {
              setSelectedId(it.id)
              setHiddenNotice(null)
            }}
            onOpenRepresentation={openDiagram}
            onContextMenu={
              tool.has('menus')
                ? (item, x, y) =>
                    setTreeMenu({ x, y, item, title: `${item.name || '(unnamed)'} · ${item.type ?? item.kind}`, target: { where: 'tree', target: item.id } })
                : undefined
            }
          />
        </div>
        {tab === 'history' && (
          <History
            version={historyVersion}
            diagramIds={new Set(diagrams.map((d) => d.uid))}
            onSelect={selectAndReveal}
            onOpenDiagram={openDiagram}
          />
        )}
        {tab === 'resources' && hasResources && (
          <ResourcesPanel data={resources} models={rootModels} error={resourcesError} onReveal={revealResource} onSwitch={(m) => void switchModel(m)} switching={switching} />
        )}
        {tab === 'diagrams' && <DiagramList diagrams={diagrams} openUid={diagram} onOpen={openDiagram} marks={marks} />}
      </aside>

      <main>
        {unknownYet ? (
          <div className="muted" style={{ padding: 16 }}>opening…</div>
        ) : diagram && current && current.diagram === false && tool.has('tables') ? (
          <TableView
            uid={diagram}
            onLoaded={(ids) => (diagramIds.current = ids)}
            version={version}
            selectedId={selectedId}
            editable
            onSelect={selectAndReveal}
            onChanged={(msg) => {
              setLog(msg)
              setVersion((v) => v + 1)
            }}
          />
        ) : diagram ? (
          <DiagramEditor
            uid={diagram}
            actions={elkAllowed ? layoutActions : undefined}
            editable={!!current}
            sequence={isSequence}
            onChanged={(msg) => {
              setLog(msg)
              setVersion((v) => v + 1)
            }}
            onSelect={selectAndReveal}
            onNewDiagram={createRepresentation}
            name={current?.name}
            version={version}
            selectedId={selectedId}
            onPick={onPick}
            focus={focus}
            onCopyLink={(id) => void copyLink(id ? { kind: 'diagram', uid: diagram, sel: id, model: linkModel } : { kind: 'diagram', uid: diagram, model: linkModel }, current?.name ?? 'diagram')}
            peers={peersHere.map((p) => ({ client: p.client, user: p.user, selection: p.selection }))}
            cursors={peerCursors}
            onCursor={sendCursor}
            onSeen={setSeen}
            onLoadError={() => refreshDiagrams(true)}
            onLoaded={({ ms, elements, ids }) => (diagramIds.current = ids) && setLog((l) => (l && !l.startsWith('rendered') ? l : `rendered in ${ms} ms · ${elements} elements`))}
          />
        ) : !status ? (
          <div className="muted" style={{ padding: 16 }}>connecting…</div>
        ) : status.ok && !status.model ? (
          <div className="start empty-model">
            <h3>No model open yet</h3>
            {status.importers ? (
              <>
                <p className="muted">Make one: it opens here for everyone in this session.</p>
                <button className="primary" onClick={() => setImportOpen(jobRunning(importJob) ? 'job' : 'form')}>
                  <FilePlus2 size={15} /> New model from…
                </button>
              </>
            ) : rootModels.length ? (
              <p className="muted">Choose a model in the list at the top.</p>
            ) : (
              <p className="muted">This session has no model.</p>
            )}
          </div>
        ) : !tool.has('home') ? (
          <div className="start">
            <h3>{tool.loaded ? `${tool.name} model` : 'BenchWrap'}</h3>
            <div className="muted small">{status?.model}</div>
            <DiagramList diagrams={diagrams} openUid={diagram} onOpen={openDiagram} marks={marks} />
          </div>
        ) : (
          <Home
            diagrams={diagrams}
            peers={peers.filter((p) => p.client !== clientId)}
            version={version}
            onOpen={openDiagram}
            onMessage={setLog}
            onCreated={(uid, name) => {
              setLog(`created diagram “${name}”`)
              api.diagrams().then(setDiagrams).catch(() => {})
              openDiagram(uid)
            }}
          />
        )}
      </main>
      {treeMenu && (
        <ContextMenu
          x={treeMenu.x}
          y={treeMenu.y}
          title={treeMenu.title}
          target={treeMenu.target}
          extra={
            treeMenu.item.kind === 'group'
              ? undefined
              : [
                  {
                    label: treeMenu.item.kind === 'representation' ? 'Copy link to this diagram' : 'Copy link to this element',
                    icon: <Link2 size={13} />,
                    onPick: () => {
                      const it = treeMenu.item
                      void copyLink(it.kind === 'representation' ? { kind: 'diagram', uid: it.id, model: linkModel } : { kind: 'object', id: it.id, model: linkModel }, it.name || it.type || 'element')
                    },
                  },
                ]
          }
          toolName={tool.name}
          onPick={onTreeMenuPick}
          onClose={() => setTreeMenu(null)}
        />
      )}
      {treeRenaming && (
        <div className="modal-back" onMouseDown={() => setTreeRenaming(null)}>
          <form
            className="modal"
            onMouseDown={(e) => e.stopPropagation()}
            onSubmit={(e) => {
              e.preventDefault()
              runRename(treeRenaming)
            }}
          >
            <h3>Rename “{treeRenaming.item.name || treeRenaming.item.type}”</h3>
            <input
              className="filter"
              autoFocus
              value={treeRenaming.name}
              onFocus={(e) => e.currentTarget.select()}
              onChange={(e) => setTreeRenaming({ ...treeRenaming, name: e.target.value })}
              onKeyDown={(e) => e.key === 'Escape' && setTreeRenaming(null)}
            />
            <div className="row-buttons">
              <button type="button" className="plain" onClick={() => setTreeRenaming(null)}>
                <X size={14} /> Cancel
              </button>
              <button type="submit" disabled={!treeRenaming.name.trim()}>
                <Check size={14} /> Rename
              </button>
            </div>
          </form>
        </div>
      )}
      {treeDeleting && (
        <div className="modal-back" onMouseDown={() => setTreeDeleting(null)}>
          <div className="modal" onMouseDown={(e) => e.stopPropagation()}>
            <h3>Delete “{treeDeleting.name || treeDeleting.type}”?</h3>
            <div className="muted small">
              {treeDeleting.kind === 'representation'
                ? `Deletes the diagram (not the elements it shows). “Undo” brings it back.`
                : `Deletes the ${treeDeleting.type} from the model, with ${tool.name}'s cleanup of what depends on it (its views on diagrams${tool.name === 'Capella' ? ', exchanges, traces' : ', its relationships'}). “Undo” brings it back.`}
            </div>
            <div className="row-buttons">
              <button className="plain" onClick={() => setTreeDeleting(null)} autoFocus>
                <X size={14} /> Cancel
              </button>
              <button
                className="danger"
                onClick={() => {
                  const it = treeDeleting
                  setTreeDeleting(null)
                  setLog('Deleting…')
                  api
                    .deleteElement(it.id)
                    .then((r) => {
                      setLog(r.executed ? `deleted “${it.name || it.type}” from the model` : `${tool.name} did not delete it`)
                      if (r.executed) {
                        if (selectedId === it.id) setSelectedId(null)
                        setVersion((v) => v + 1)
                      }
                    })
                    .catch((e) => setLog(`delete failed: ${String(e).replace(/^Error: /, '')}`))
                }}
              >
                <Trash2 size={14} /> Delete from model
              </button>
            </div>
          </div>
        </div>
      )}

      <aside className={'right' + (rightOpen || mobile ? '' : ' collapsed')}>
        {!rightOpen && (
          <button className="rail" onClick={() => setRightOpen(true)} title="Show the panel (])">
            <PanelRightOpen size={15} />
            <span>{assistantShown ? 'Assistant' : 'Properties'}</span>
          </button>
        )}
        {rightOpen && <Splitter edge="left" width={rightW} min={260} max={1100} initial={RIGHT_W} onChange={setRightW} />}
        <div className="tabs">
          <button className="collapse" onClick={() => setRightOpen(false)} title="Hide this panel (])">
            <PanelRightClose size={15} />
          </button>
          <button className={assistantShown ? '' : 'on'} onClick={() => setAssistantTab(false)}>
            <SlidersHorizontal size={14} /> Properties
          </button>
          {!assistantEnabled || !assistantUp ? (
            <button
              disabled
              title={
                !assistantEnabled
                  ? 'The modelling assistant (a language model) is off in the public sandbox'
                  : "The assistant's language model is offline right now; it comes back by itself when its machine is up"
              }
            >
              <Sparkles size={14} /> Assistant{assistantEnabled && <span className="muted small"> · offline</span>}
            </button>
          ) : (
            <button className={assistantTab ? 'on' : ''} onClick={() => setAssistantTab(true)}>
              <Sparkles size={14} /> Assistant
            </button>
          )}
        </div>
        {status && assistantEnabled && ( // not before /api/status says whether this deployment offers it
        <div className="assistant-wrap" style={{ display: assistantShown ? 'contents' : 'none' }}>
          <Assistant
            diagram={diagram}
            diagramName={current?.name ?? null}
            seen={diagram ? seen : null}
            selectedId={selectedId}
            selectedName={obj && obj.id === selectedId ? obj.name : null}
            onSelect={selectAndReveal}
            onOpenDiagram={openDiagram}
            onChanged={(msg) => {
              setLog(msg)
              setVersion((v) => v + 1)
              setPropsVersion((v) => v + 1)
            }}
          />
        </div>
        )}
        <div style={{ display: assistantShown ? 'none' : 'contents' }}>
        <Properties
          obj={obj}
          loading={objLoading}
          error={objError}
          browse={browse}
          onReveal={(id) => {
            void selectAndReveal(id)
            setPane('left') // phone: "Show in tree" brings the tree to the front (no-op on desktop)
          }}
          onCopyLink={(id, name) => void copyLink(elementRoute(id), name)}
          resource={obj?.resource ? resourceMap.get(obj.resource) : undefined}
          rootModels={rootModels}
          onOpenModel={(m) => void switchModel(m)}
          lock={locks.find((l) => l.id === selectedId)}
          alsoHere={peers.filter((p) => p.selection && p.selection === selectedId).map((p) => p.user)}
          onSelect={selectAndReveal}
          onOpenRepresentation={openDiagram}
          onCreatedDiagram={(uid, name, owner) => {
            setLog(`created diagram “${name}”`)
            api.diagrams().then(setDiagrams).catch(() => {})
            openDiagram(uid)
            setPropsVersion((v) => v + 1)
            setTreeRefresh((r) => ({ ids: [owner], token: (r?.token ?? 0) + 1 }))
          }}
        />
        </div>
      </aside>

      {instanceDown && <InstanceDown state={instanceDown} />}
      <InstanceNotice down={instanceDown} />
      {modelId && <CreationPanel id={modelId} />}
      {importOpen && <NewModel job={importJob} showJob={importOpen === 'job'} preset={importPreset} share={modelId ? share : null} onShare={setShare} onClose={() => {
        setImportOpen(false)
        setImportPreset(null)
        if (importJob && !jobRunning(importJob)) setImportDismissed(importJob.id)
      }} />}
      {!importOpen && importJob && importSeen.current.has(importJob.id) && importDismissed !== importJob.id && (
        <ImportCard job={importJob} onExpand={() => setImportOpen('job')} onClose={() => setImportDismissed(importJob.id)} />
      )}
      {modelAsk && (
        <div className="link-ask" role="alert">
          <span>
            This link is for the model <b>{rootModels.find((m) => m.model === modelAsk.model)?.name ?? modelAsk.model}</b>. Open it? (The model switches for everyone
            working here.)
          </span>
          <button
            className="primary"
            onClick={() => {
              const r = modelAsk
              setModelAsk(null)
              linkSwitch.current = r.model!
              setPendingRoute(r) // applied once the backend reports the other model
              void switchModel(r.model!).then(() =>
                api
                  .status()
                  .then((st) => {
                    setStatus(st)
                    if (st.model !== r.model) {
                      // the switch did not happen (the error is in the status line): drop the link
                      linkSwitch.current = null
                      setPendingRoute(null)
                    }
                  })
                  .catch(() => {}),
              )
            }}
          >
            Open it
          </button>
          <button onClick={() => setModelAsk(null)}>Stay here</button>
        </div>
      )}
      {toast && (
        <div className="toast" role="status" onClick={() => setToast(null)}>
          {toast}
        </div>
      )}
      {!user && lobbyUser !== undefined && <NameDialog onDone={(n) => {
        storeUser(n)
        setUserState(n)
      }} />}
      {mobile && selectedId && pane !== 'right' && (
        <div className="sel-chip">
          <button className="sel-chip-main" onClick={() => setPane('right')} title="Show its properties">
            {obj?.id === selectedId ? (
              <>
                <Icon k={obj.icon} type={obj.type} /> <b>{obj.name || obj.type}</b>
              </>
            ) : (
              <span className="muted">loading…</span>
            )}
            <span className="sel-chip-go">
              Properties <ChevronRight size={14} />
            </span>
          </button>
          <button className="sel-chip-x" onClick={() => setSelectedId(null)} title="Clear the selection" aria-label="Clear the selection">
            <X size={15} />
          </button>
        </div>
      )}
      {mobile && (
        <nav className="mobile-nav" aria-label="Panes">
          <button className={pane === 'left' && (tab === 'model' || tab === 'resources') ? 'on' : ''} onClick={() => showSide('model')}>
            <ListTree size={19} />
            <span>Model</span>
          </button>
          <button className={pane === 'left' && tab === 'diagrams' ? 'on' : ''} onClick={() => showSide('diagrams')}>
            <Workflow size={19} />
            <span>Diagrams</span>
          </button>
          <button className={pane === 'main' ? 'on' : ''} onClick={() => setPane('main')}>
            {diagram ? <Workflow size={19} /> : <House size={19} />}
            <span>{diagram ? 'Diagram' : 'Home'}</span>
          </button>
          <button
            className={pane === 'right' && !assistantShown ? 'on' : ''}
            onClick={() => {
              setPane('right')
              setAssistantTab(false)
            }}
          >
            <SlidersHorizontal size={19} />
            <span>Properties</span>
            {selectedId && <i className="nav-dot" />}
          </button>
          {assistantEnabled && (
            <button
              className={pane === 'right' && assistantShown ? 'on' : ''}
              disabled={!assistantUp}
              title={assistantUp ? 'The modelling assistant' : "The assistant's language model is offline right now"}
              onClick={() => {
                setPane('right')
                setAssistantTab(true)
              }}
            >
              <Sparkles size={19} />
              <span>Assistant</span>
            </button>
          )}
          <button className={pane === 'left' && tab === 'history' ? 'on' : ''} onClick={() => showSide('history')}>
            <HistoryIcon size={19} />
            <span>History</span>
          </button>
        </nav>
      )}
      <footer>
        {status?.feed === 'missing' ? (
          <span className="live off" title={`${tool.name} has no change feed yet: changes by others show after a reload`}>
            ● no live feed
          </span>
        ) : (
          <span className={`live ${live.ok ? 'on' : 'off'}`} title={live.ok ? 'live: connected to the change feed' : 'live: disconnected'}>
            ● live
          </span>
        )}
        {live.last?.type === 'change' && (
          <span className="last-change" title={JSON.stringify(live.last, null, 1)}>
            #{live.last.seq} {live.last.route?.replace('/', '')} by {live.last.user ?? (live.last.client === clientId ? 'this tab' : `tab ${live.last.client ?? '?'}`)} ·{' '}
            {Object.keys(live.last.objects).length} objects, {live.last.diagrams.length} diagrams
          </span>
        )}
        {lastCommit && <span className="last-commit" title="git history (Historian)"><GitCommitHorizontal size={13} /> {lastCommit}</span>}
        <span style={{ flex: 1 }}>{log}</span>
        <span className="dim">{status?.model}</span>
        <span className="dim foot-version" title="BenchWrap's version, and the modelling tool it wraps">
          BenchWrap {APP_VERSION}
          {status?.capabilities?.toolVersion ? ` · ${status.capabilities.toolName ?? tool.name} ${status.capabilities.toolVersion}` : ''}
        </span>
        <a className="foot-legal" href={legalHref} target="_blank" rel="noopener" title="Imprint, privacy, terms, AI and open-source notices">
          Legal
        </a>
      </footer>
    </div>
    </ToolContext.Provider>
  )
}

/** Who is here: on a phone one count, on a desktop the avatars (a few, then +n). Click for the list: where each one is
 * (diagram, selection); pick someone to follow, or yourself to rename. */
function PeersButton({ variant, peers, user, diagrams, onFollow, onRename }: { variant: 'count' | 'avatars'; peers: Peer[]; user: string | null; diagrams: DiagramInfo[]; onFollow: (p: Peer) => void; onRename: () => void }) {
  const [open, setOpen] = useState(false)
  const box = useRef<HTMLDivElement>(null)
  useEffect(() => {
    if (!open) return
    const close = (e: PointerEvent) => {
      if (box.current && !box.current.contains(e.target as Node)) setOpen(false)
    }
    const esc = (e: KeyboardEvent) => e.key === 'Escape' && setOpen(false)
    window.addEventListener('pointerdown', close)
    window.addEventListener('keydown', esc)
    return () => {
      window.removeEventListener('pointerdown', close)
      window.removeEventListener('keydown', esc)
    }
  }, [open])
  const total = peers.length + (user ? 1 : 0)
  if (!total) return null
  const SHOWN = 4
  const where = (p: Peer) => (p.diagram ? (diagrams.find((x) => x.uid === p.diagram)?.name ?? 'a diagram') : 'home')
  return (
    <div className="peers-menu" ref={box}>
      {variant === 'count' ? (
        <button className="peers-count" onClick={() => setOpen(!open)} title="Who is here" aria-label={`${total} here`} aria-expanded={open}>
          <Users size={16} /> {total}
        </button>
      ) : (
        <button className="peers-stack" onClick={() => setOpen(!open)} title="Who is here, and where" aria-label={`${total} here`} aria-expanded={open}>
          {peers.slice(0, SHOWN).map((p) => (
            <Avatar key={p.client} name={p.user} />
          ))}
          {peers.length > SHOWN && <span className="peers-more">+{peers.length - SHOWN}</span>}
          {user && <Avatar name={user} />}
        </button>
      )}
      {open && (
        <div className="peers-pop" role="menu">
          {user && (
            <button role="menuitem" onClick={() => (setOpen(false), onRename())}>
              <Avatar name={user} /> <span>{user}</span> <span className="muted small">you · rename</span>
            </button>
          )}
          {peers.map((p) => (
            <button role="menuitem" key={p.client} onClick={() => (setOpen(false), onFollow(p))} title={`follow ${p.user}`}>
              <Avatar name={p.user} /> <span>{p.user}</span>
              <span className="muted small" title={where(p)}>{where(p)}</span>
              {p.selectionName && <span className="muted small" title={p.selectionName}>◦ {p.selectionName}</span>}
            </button>
          ))}
          {!peers.length && <div className="muted small pad-l">nobody else here right now</div>}
        </div>
      )}
    </div>
  )
}

function NameDialog({ onDone }: { onDone: (name: string) => void }) {
  const [name, setName] = useState('')
  return (
    <div className="modal-back">
      <form
        className="modal"
        onSubmit={(e) => {
          e.preventDefault()
          if (name.trim()) onDone(name.trim())
        }}
      >
        <h3>Who are you?</h3>
        <p className="muted small">Shown to others working on this model, and used to attribute your changes.</p>
        <input autoFocus className="filter" placeholder="Your name" value={name} onChange={(e) => setName(e.target.value)} />
        <button type="submit" disabled={!name.trim()}>
          <LogIn size={14} /> Join
        </button>
      </form>
    </div>
  )
}

/** The lobby stopped this model's instance (idle, or the sandbox was paused): say so, offer the way back or a restart. */
function InstanceDown({ state }: { state: string }) {
  const [starting, setStarting] = useState<string | null>(null)
  const kept = useKept(state)
  const newer = useNewerBuild(state)
  const restart = async () => {
    setStarting('starting…')
    try {
      const r = await fetch(`${lobbyApi}/models/${encodeURIComponent(modelId!)}/join`, {
        method: 'POST',
        headers: getUser() ? { 'X-User': encodeURIComponent(getUser()!) } : {},
      })
      if (r.status === 429) return setStarting('too many requests: try again in a moment')
      if (!r.ok) {
        const d = await r.json().catch(() => ({}))
        return setStarting(d.error === 'capacity' ? 'all instances are in use right now' : d.error === 'disabled' ? 'the sandbox is paused' : `could not start it (${d.error ?? r.status})`)
      }
      // poll until the backend answers again: apiFetch clears the banner on the first good answer, the feed reconnects
      setInstanceState('starting') // not parked any more: the polls below go through
      for (let i = 0; i < 80; i++) {
        await new Promise((res) => window.setTimeout(res, 3000))
        const ok = await api.status().then((s) => s.ok).catch(() => false)
        if (ok) {
          setInstanceState(null)
          return
        }
      }
      setStarting('it is taking far longer than usual')
    } catch (e) {
      setStarting(String(e))
    }
  }
  const why =
    state === 'stopped' ? 'stopped (nobody used it for a while)' : state === 'starting' ? 'starting' : state === 'stopping' ? 'stopping' : state
  return (
    <div className="instance-down" role="alert">
      <CircleAlert size={16} />
      <span>
        This model's instance is {why}. {starting ?? (kept ? `Your work is kept${kept.until ? ` until ${keptTime(kept.until)}` : ''}: a new start resumes it.` : 'A new start begins from the original model.')}
      </span>
      {state !== 'starting' && !starting && (
        <button onClick={() => void restart()}>Start it again</button>
      )}
      {starting === 'starting…' && <Loader2 size={14} className="spin" />}
      {newer && <button onClick={() => location.reload()}>Reload (newer version)</button>}
      <a href={lobbyRoot}>Back to the lobby</a>
    </div>
  )
}

/**
 * Which view this page is: under the lobby `…/m/<id>/` the workbench; at the lobby's root the lobby (model selection);
 * without a lobby (development: Vite proxying /api to one backend) the workbench, as before. `#legal` on any of them:
 * the Legal section.
 */
export default function App() {
  const legal = useLegalHash() // <root>/#legal: the Legal section, with or without a lobby
  const [view, setView] = useState<'probe' | 'lobby' | 'workbench'>(modelId ? 'workbench' : 'probe')
  useEffect(() => {
    if (view !== 'probe' || legal) return
    fetch(`${lobbyApi}/models`, { headers: { Accept: 'application/json' } })
      .then(async (r) => ((r.ok || r.status === 429) && (r.headers.get('content-type') ?? '').includes('json') ? r.json() : null))
      .then((d) => setView(d && (Array.isArray(d.models) || d.error) ? 'lobby' : 'workbench'))
      .catch(() => setView('workbench'))
  }, [view, legal])
  if (legal) return <Legal />
  if (view === 'probe') return null
  return view === 'lobby' ? <Lobby /> : <Workbench />
}
