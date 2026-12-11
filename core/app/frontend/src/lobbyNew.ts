// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

/** Helpers of the lobby's "New model" (NewModelLobby.tsx): the lobby's headers, the template a file goes to. */
import { lobbyClientId } from './identity'
import type { NewInfo, NewTemplate } from './NewModelLobby'

/** the lobby's own routes: this browser's client id (who made a model), and the display name */
export const lobbyHeaders = (name?: string | null): Record<string, string> => ({
  'X-Client-Id': lobbyClientId(),
  ...(name ? { 'X-User': encodeURIComponent(name) } : {}),
})

const ext = (name: string) => (name.toLowerCase().match(/\.[a-z0-9]+$/) ?? [''])[0]

/** the template a file goes to, by its name (the server checks its content) */
export function templateFor(info: NewInfo | undefined, f: File): NewTemplate | null {
  const e = ext(f.name)
  return info?.templates.find((t) => t.accept.includes(e)) ?? null
}
