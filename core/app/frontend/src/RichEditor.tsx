// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

import DOMPurify from 'dompurify'
import { Bold, Check, Italic, List, ListOrdered, Underline, X } from 'lucide-react'
import { useEffect, useRef } from 'react'
import { apiUrl } from './base'

const URI_OK = /^(?:(?:https?|mailto|hlink):|[^a-z]|[a-z+.-]+(?:[^a-z+.\-:]|$))/i

/**
 * Minimal rich-text editor for Capella descriptions (contentEditable + a few commands). Round-trips Capella's markup:
 * hlink:// element links are kept as they are, workspace-relative images are shown through /api/file but saved with
 * their original path.
 */
export function RichEditor({ html, onSave, onCancel }: { html: string; onSave: (html: string) => void; onCancel: () => void }) {
  const ref = useRef<HTMLDivElement>(null)

  useEffect(() => {
    const clean = DOMPurify.sanitize(html || '<p></p>', { ALLOWED_URI_REGEXP: URI_OK, RETURN_DOM_FRAGMENT: true }) as DocumentFragment
    clean.querySelectorAll('img[src]').forEach((img) => {
      const src = img.getAttribute('src') ?? ''
      if (!/^(https?:|data:)/i.test(src)) {
        img.setAttribute('data-orig-src', src)
        img.setAttribute('src', apiUrl(`/api/file?${new URLSearchParams({ path: decodeURIComponent(src) })}`))
      }
    })
    clean.querySelectorAll('a[href^="hlink:"]').forEach((a) => a.classList.add('hlink'))
    ref.current!.replaceChildren(clean)
    ref.current!.focus()
  }, [html])

  const save = () => {
    const copy = ref.current!.cloneNode(true) as HTMLElement
    copy.querySelectorAll('img[data-orig-src]').forEach((img) => {
      img.setAttribute('src', img.getAttribute('data-orig-src')!)
      img.removeAttribute('data-orig-src')
    })
    copy.querySelectorAll('a.hlink').forEach((a) => {
      a.classList.remove('hlink')
      if (!a.getAttribute('class')) a.removeAttribute('class')
    })
    onSave(DOMPurify.sanitize(copy.innerHTML, { ALLOWED_URI_REGEXP: URI_OK }))
  }

  const cmd = (c: string) => (e: React.MouseEvent) => {
    e.preventDefault() // keep the selection in the editor
    document.execCommand(c)
  }

  return (
    <div className="rich-editor">
      <div className="rte-bar">
        <button onMouseDown={cmd('bold')} title="Bold"><Bold size={14} /></button>
        <button onMouseDown={cmd('italic')} title="Italic"><Italic size={14} /></button>
        <button onMouseDown={cmd('underline')} title="Underline"><Underline size={14} /></button>
        <button onMouseDown={cmd('insertUnorderedList')} title="Bullet list"><List size={14} /></button>
        <button onMouseDown={cmd('insertOrderedList')} title="Numbered list"><ListOrdered size={14} /></button>
        <span style={{ flex: 1 }} />
        <button onClick={onCancel}><X size={13} /> Cancel</button>
        <button className="primary" onClick={save}><Check size={13} /> Save</button>
      </div>
      <div
        ref={ref}
        className="richtext rte-body"
        contentEditable
        suppressContentEditableWarning
        onKeyDown={(e) => {
          if (e.key === 'Escape') onCancel()
          if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) save()
        }}
        onClick={(e) => (e.target as HTMLElement).closest('a') && e.preventDefault()}
      />
    </div>
  )
}
