// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

import DOMPurify from 'dompurify'
import { useMemo } from 'react'
import type { Link } from './api'
import { apiUrl } from './base'

type Props = {
  html: string
  links: Record<string, Link>
  onSelect: (id: string) => void
  onOpenRepresentation: (uid: string) => void
}

// keep Capella's hlink:// scheme (DOMPurify drops unknown URI schemes by default)
const URI_OK = /^(?:(?:https?|mailto|hlink):|[^a-z]|[a-z+.-]+(?:[^a-z+.\-:]|$))/i

/**
 * Capella rich text (the HTML its description editor writes), sanitized, with
 * - hlink://<id> links turned into in-app navigation (select the element / open the diagram), resolved by the puppet,
 * - workspace-relative images ("<project>/images/x.png") served through /api/file,
 * - external links opened in a new tab.
 */
export function RichText({ html, links, onSelect, onOpenRepresentation }: Props) {
  const clean = useMemo(() => render(html, links), [html, links])
  return (
    <div
      className="richtext"
      dangerouslySetInnerHTML={{ __html: clean }}
      onClick={(e) => {
        const a = (e.target as HTMLElement).closest('a[data-kind]') as HTMLAnchorElement | null
        if (!a) return
        e.preventDefault()
        if (a.dataset.kind === 'representation') onOpenRepresentation(a.dataset.target!)
        else if (a.dataset.kind === 'object') onSelect(a.dataset.target!)
      }}
    />
  )
}

function render(html: string, links: Record<string, Link>): string {
  const frag = DOMPurify.sanitize(html, {
    ALLOWED_URI_REGEXP: URI_OK,
    FORBID_TAGS: ['style', 'form', 'input', 'button', 'textarea', 'select'],
    RETURN_DOM_FRAGMENT: true,
  }) as DocumentFragment
  frag.querySelectorAll('a[href]').forEach((a) => {
    const href = a.getAttribute('href') ?? ''
    const m = /^hlink:\/\/([^/]+)\/?$/.exec(href)
    if (m) {
      const l = links[m[1]]
      a.setAttribute('href', '#')
      if (!l || l.kind === 'missing') {
        a.className = 'hlink missing'
        a.setAttribute('title', `broken link: ${m[1]}`)
        a.setAttribute('data-kind', 'missing')
        return
      }
      a.className = `hlink ${l.kind}`
      a.setAttribute('data-kind', l.kind)
      a.setAttribute('data-target', l.id)
      a.setAttribute('title', `${l.type ?? ''} ${l.name ?? ''}`.trim())
      if (l.icon) {
        const img = document.createElement('img')
        img.src = apiUrl(`/api/icon/${l.icon}`)
        img.className = 'ico inline'
        img.alt = ''
        a.prepend(img)
      }
    } else if (/^https?:/i.test(href)) {
      a.setAttribute('target', '_blank')
      a.setAttribute('rel', 'noopener noreferrer')
    }
  })
  frag.querySelectorAll('img[src]').forEach((img) => {
    const src = img.getAttribute('src') ?? ''
    if (img.classList.contains('ico')) return
    if (!/^(https?:|data:)/i.test(src)) {
      img.setAttribute('src', apiUrl(`/api/file?${new URLSearchParams({ path: decodeURIComponent(src) })}`))
    }
    img.setAttribute('loading', 'lazy')
  })
  const div = document.createElement('div')
  div.appendChild(frag)
  return div.innerHTML
}
