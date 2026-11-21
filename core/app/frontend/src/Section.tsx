// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

import { useState, type ReactNode } from 'react'
import { ChevronDown, ChevronRight } from 'lucide-react'

function load(id: string, dflt: boolean): boolean {
  try {
    const v = localStorage.getItem(`puppet.section.${id}`)
    return v === null ? dflt : v === '1'
  } catch {
    return dflt
  }
}

/** Collapsible properties section; open/closed is remembered per browser. */
export function Section({
  id,
  title,
  count,
  defaultOpen = true,
  children,
}: {
  id: string
  title: string
  count?: number | string
  defaultOpen?: boolean
  children: ReactNode
}) {
  const [open, setOpen] = useState(() => load(id, defaultOpen))
  const toggle = () => {
    setOpen(!open)
    try {
      localStorage.setItem(`puppet.section.${id}`, open ? '0' : '1')
    } catch {
      /* ignore */
    }
  }
  return (
    <section className="psec">
      <h4 onClick={toggle}>
        <span className="twisty">{open ? <ChevronDown size={14} /> : <ChevronRight size={14} />}</span>
        {title}
        {count !== undefined && <span className="count"> {count}</span>}
      </h4>
      {open && children}
    </section>
  )
}
