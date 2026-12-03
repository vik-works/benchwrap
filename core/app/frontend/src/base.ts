// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

/**
 * Where the backend is, worked out from the page's own URL (the build uses Vite's `base: './'`, so the same dist works
 * at any prefix):
 * - `<root>/m/<id>/` (behind the lobby, e.g. /benchwrap/m/ife/): the workbench for model <id>, its API at
 *   `<root>/m/<id>/api`, the lobby at `<root>`;
 * - anything else: the lobby if one answers at `<page dir>/lobby/api`, else plain development (Vite proxying `/api`).
 */
const m = location.pathname.match(/^(.*\/)m\/([^/]+)\//)

/** the model id when the page is a lobby-launched workbench (`…/m/<id>/`), else null */
export const modelId: string | null = m ? decodeURIComponent(m[2]) : null

/** the lobby's root (with trailing slash): what "← Lobby" links to, and where its API lives */
export const lobbyRoot: string = m ? m[1] : location.pathname.replace(/[^/]*$/, '')

export const lobbyApi = `${lobbyRoot}lobby/api`

const API = m ? `${m[1]}m/${m[2]}/api` : '/api'

/** A backend URL: `apiUrl('/api/icon/x')` -> `/benchwrap/m/ife/api/icon/x` under the lobby, unchanged in development. */
export const apiUrl = (path: string): string => (path.startsWith('/api') ? API + path.slice(4) : path)

/** The instance behind this workbench is not running (the lobby's proxy answered 503 with its state). */
type DownListener = (state: string | null) => void
const listeners = new Set<DownListener>()
let downState: string | null = null

export function onInstanceState(f: DownListener): () => void {
  listeners.add(f)
  f(downState)
  return () => listeners.delete(f)
}

export function setInstanceState(state: string | null) {
  if (state === downState) return
  downState = state
  listeners.forEach((f) => f(state))
}

/** the lobby's background routes (polls, heartbeats, the change feed, the pointer for others): what a tab sends on its own */
const BACKGROUND = ['/api/presence', '/api/lock', '/api/agent', '/api/status', '/api/events', '/api/cursor']
let lastProbe = 0

/**
 * The instance is stopped (or stopping): a tab's own polls would only collect 503s (one idle tab left open sent a
 * request every few seconds for 17 hours). Hidden, it sends none; visible, one a minute, to notice a restart by someone
 * else. True = skip this background request.
 */
export function parked(): boolean {
  if (downState !== 'stopped' && downState !== 'stopping') return false
  if (document.hidden || Date.now() - lastProbe < 60000) return true
  lastProbe = Date.now()
  return false
}

/** fetch for backend routes: prefixes the base, and notices a stopped instance (503 {"state"} from the lobby) */
export async function apiFetch(path: string, init?: RequestInit): Promise<Response> {
  if (BACKGROUND.some((b) => path.startsWith(b)) && parked()) {
    return new Response(JSON.stringify({ state: downState }), { status: 503, headers: { 'Content-Type': 'application/json' } })
  }
  const r = await fetch(apiUrl(path), init)
  if (r.status === 503 && modelId) {
    r.clone()
      .json()
      .then((d) => typeof d?.state === 'string' && setInstanceState(d.state))
      .catch(() => {})
  } else if (r.status < 500 && downState) setInstanceState(null)
  return r
}
