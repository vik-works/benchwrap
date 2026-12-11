// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

/** Display identity (until real auth arrives from the deployment's identity provider): a name chosen once per browser. */
export function getUser(): string | null {
  try {
    return localStorage.getItem('puppet.user')
  } catch {
    return null
  }
}

export function setUser(name: string) {
  try {
    localStorage.setItem('puppet.user', name)
  } catch {
    /* ignore */
  }
}

/** Stable colour per name, so a person has the same colour in every tab and every browser. */
export function colorFor(name: string): string {
  let h = 0
  for (let i = 0; i < name.length; i++) h = (h * 31 + name.charCodeAt(i)) >>> 0
  return `hsl(${h % 360}, 70%, 45%)`
}

export function initials(name: string): string {
  const parts = name.trim().split(/\s+/)
  return ((parts[0]?.[0] ?? '?') + (parts.length > 1 ? parts[parts.length - 1][0] : '')).toUpperCase()
}

/**
 * The lobby's client id (X-Client-Id on the lobby's own routes): random, kept in this browser's local storage. There
 * are no accounts: a model made with "New model" belongs to the browser that made it (its "Delete"), shown with the
 * display name. Another browser, a private window or cleared site data is someone else.
 */
export function lobbyClientId(): string {
  try {
    let id = localStorage.getItem('benchwrap.lobbyClient')
    if (!id || !/^[A-Za-z0-9_-]{8,128}$/.test(id)) {
      const bytes = new Uint8Array(18)
      crypto.getRandomValues(bytes)
      id = Array.from(bytes, (b) => b.toString(16).padStart(2, '0')).join('')
      localStorage.setItem('benchwrap.lobbyClient', id)
    }
    return id
  } catch {
    return 'no-storage-' + Math.random().toString(36).slice(2, 12)
  }
}
