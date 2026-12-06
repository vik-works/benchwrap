// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

/**
 * Deep links in the URL's hash, so they work at any prefix (development at `/`, the lobby's `<root>/m/<id>/`) without
 * the lobby or the proxy knowing, and a reload never 404s:
 * - `#/diagram/<uid>` a diagram (or table) open; `?sel=<id>` with that element selected and centred;
 * - `#/object/<id>` an element selected (tree revealed, properties shown);
 * - `#/import/<importer>?<param>=<value>…` "New model from…" open on that importer, its parameters preset (the lobby
 *   card's import action lands here); the hash goes back to home once the dialog is open;
 * - no hash: home.
 * `model=<handle>` names the root model when the backend serves several (switching applies to everyone there, so the
 * app asks first). Ids are Capella uids or Papyrus xmi:ids: always URI-encoded.
 */
export type Route =
  | { kind: 'home'; model?: string }
  | { kind: 'diagram'; uid: string; sel?: string; model?: string }
  | { kind: 'object'; id: string; model?: string }
  | { kind: 'import'; importer: string; params: Record<string, string>; model?: undefined }

export function parseHash(hash: string): Route {
  const h = hash.replace(/^#\/?/, '')
  const q = h.indexOf('?')
  const path = q < 0 ? h : h.slice(0, q)
  const params = new URLSearchParams(q < 0 ? '' : h.slice(q + 1))
  const model = params.get('model') || undefined
  const m = path.match(/^(diagram|object|import)\/(.+)$/)
  const dec = (s: string) => {
    try {
      return decodeURIComponent(s)
    } catch {
      return s
    }
  }
  if (m?.[1] === 'diagram') return { kind: 'diagram', uid: dec(m[2]), sel: params.get('sel') || undefined, model }
  if (m?.[1] === 'object') return { kind: 'object', id: dec(m[2]), model }
  if (m?.[1] === 'import') return { kind: 'import', importer: dec(m[2]), params: Object.fromEntries(params) }
  return { kind: 'home', model }
}

export function formatHash(r: Route): string {
  const params = new URLSearchParams(r.kind === 'import' ? r.params : {})
  if (r.kind === 'diagram' && r.sel) params.set('sel', r.sel)
  if (r.model) params.set('model', r.model)
  const qs = params.toString() ? `?${params}` : ''
  if (r.kind === 'diagram') return `#/diagram/${encodeURIComponent(r.uid)}${qs}`
  if (r.kind === 'object') return `#/object/${encodeURIComponent(r.id)}${qs}`
  if (r.kind === 'import') return `#/import/${encodeURIComponent(r.importer)}${qs}`
  return qs ? `#/${qs}` : ''
}

/** the full URL of a route on this page (same prefix, same model instance) */
export const linkFor = (r: Route): string => location.origin + location.pathname + location.search + formatHash(r)

/** the URL for a route, without touching the page: pushState (Back returns here) or replaceState */
export function writeRoute(r: Route, push: boolean) {
  const url = location.pathname + location.search + formatHash(r)
  if (url === location.pathname + location.search + location.hash) return
  if (push) history.pushState(null, '', url)
  else history.replaceState(null, '', url)
}

/**
 * Hand a link to the person: the share sheet on a phone (when the browser has one), else the clipboard, else a
 * hidden textarea and execCommand (plain http without a secure context has no clipboard API).
 */
export async function shareLink(url: string, title: string, preferShare: boolean): Promise<'shared' | 'copied' | 'failed'> {
  if (preferShare && typeof navigator.share === 'function') {
    try {
      await navigator.share({ title, url })
      return 'shared'
    } catch (e) {
      if ((e as Error)?.name === 'AbortError') return 'failed'
    }
  }
  try {
    await navigator.clipboard.writeText(url)
    return 'copied'
  } catch {
    /* fall through */
  }
  try {
    const ta = document.createElement('textarea')
    ta.value = url
    ta.setAttribute('readonly', '')
    ta.style.position = 'fixed'
    ta.style.opacity = '0'
    document.body.appendChild(ta)
    ta.select()
    const ok = document.execCommand('copy')
    ta.remove()
    return ok ? 'copied' : 'failed'
  } catch {
    return 'failed'
  }
}
