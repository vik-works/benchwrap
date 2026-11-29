// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

import { apiUrl } from './base'
import { badge } from './ModelTree'

/** Capella's own icon (served by the puppet via /api/icon/<content hash>, cached forever); letter badge as fallback. */
export function Icon({ k, type, rep, big }: { k?: string | null; type?: string | null; rep?: boolean; big?: boolean }) {
  if (k) {
    return <img className={`ico${big ? ' big' : ''}`} src={apiUrl(`/api/icon/${k}`)} alt="" width={big ? 24 : 16} height={big ? 24 : 16} />
  }
  return <span className={`icon ${rep ? 'icon-rep' : 'icon-obj'}${big ? ' big' : ''}`}>{rep ? '◫' : badge(type)}</span>
}
