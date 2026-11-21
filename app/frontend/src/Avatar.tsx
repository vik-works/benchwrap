// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

import { colorFor, initials } from './identity'

export function Avatar({ name, size = 22, title, onClick }: { name: string; size?: number; title?: string; onClick?: () => void }) {
  return (
    <span
      className={`avatar${onClick ? ' clickable' : ''}`}
      style={{ background: colorFor(name), width: size, height: size, fontSize: size * 0.42 }}
      title={title ?? name}
      onClick={onClick}
    >
      {initials(name)}
    </span>
  )
}

/** A few tiny dots for "who is here" markers on tree rows. */
export function PeerDots({ names }: { names: string[] }) {
  if (!names.length) return null
  return (
    <span className="peer-dots" title={names.join(', ')}>
      {names.slice(0, 4).map((n, i) => (
        <span key={i} className="peer-dot" style={{ background: colorFor(n) }} />
      ))}
    </span>
  )
}
