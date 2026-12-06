// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

import { useEffect, useRef, useState } from 'react'
import { Check, FileText, Link2, Lock as LockIcon, LocateFixed, Pencil, Replace } from 'lucide-react'
import { api, clientId, type BrowseResult, type Conflict, type Lock, type ModelResource, type ObjectProps, type Ref, type RootModel } from './api'
import { Icon } from './Icon'
import { Avatar } from './Avatar'
import { RichText } from './RichText'
import { RichEditor } from './RichEditor'
import { Section } from './Section'
import { SemanticBrowser } from './SemanticBrowser'
import { NewDiagram } from './NewDiagram'
import { stereotypeNames, useTool } from './tool'
import { STM_METACLASSES, StmTexts } from './StmTexts'

type Props = {
  obj: ObjectProps | null
  loading: boolean
  error: string | null
  browse: { data: BrowseResult | null; loading: boolean; error: string | null }
  onReveal: (id: string) => void
  /** copy (or share) a link to this element */
  onCopyLink?: (id: string, name: string) => void
  /** other people who have this element selected */
  alsoHere?: string[]
  /** the edit lease on this element, whoever holds it */
  lock?: Lock
  onSelect: (id: string) => void
  onOpenRepresentation: (uid: string) => void
  onCreatedDiagram?: (uid: string, name: string, owner: string) => void
  /** model federation: the file the element lives in, the workspace's root models (to open the one that owns it) */
  resource?: ModelResource
  rootModels?: RootModel[]
  onOpenModel?: (model: string) => void
}

export function Properties(props: Props) {
  const { obj, loading, error } = props
  if (error) return <div className="props"><div className="error pad">{error}</div></div>
  if (!obj) return <div className="props"><div className="muted pad">{loading ? 'loading…' : 'Select an element in the tree or on the diagram.'}</div></div>
  // keyed by element: editing state never leaks from one selection to the next
  return <ObjectView key={obj.id} {...props} obj={obj} />
}

type Attr = ObjectProps['attributes'][number]

function ObjectView({ obj, loading, browse, onReveal, onCopyLink, alsoHere = [], lock, onSelect, onOpenRepresentation, onCreatedDiagram, resource, rootModels, onOpenModel }: Props & { obj: ObjectProps }) {
  const tool = useTool()
  const [editing, setEditing] = useState<string | null>(null)
  const [draft, setDraft] = useState('')
  const [conflict, setConflict] = useState<{ feature: string; mine: unknown; c: Conflict } | null>(null)
  const [msg, setMsg] = useState<string | null>(null)
  const [showEmpty, setShowEmpty] = useState(false)
  const version = useRef(obj.version)
  if (obj.version > version.current) version.current = obj.version
  /** the version an open editor started from: live updates while typing must not move it (or we'd overwrite them) */
  const editBase = useRef(obj.version)
  const editingRef = useRef(editing)
  editingRef.current = editing
  const lockedByOther = !!lock && lock.client !== clientId

  // keep the lease alive while editing; release it when leaving the element
  useEffect(() => {
    if (!editing) return
    const t = window.setInterval(() => api.lock(obj.id, editing).catch(() => {}), 10000)
    return () => window.clearInterval(t)
  }, [editing, obj.id])
  useEffect(() => () => void (editingRef.current && api.unlock(obj.id).catch(() => {})), [obj.id])

  const start = async (feature: string, initial: string | null) => {
    if (lockedByOther) return
    setMsg(null)
    const r = await api.lock(obj.id, feature)
    if (!r.locked) {
      setMsg(`${r.holder?.user ?? 'Someone'} is editing ${r.holder?.feature ?? 'this element'}`)
      return
    }
    setDraft(initial ?? '')
    editBase.current = version.current
    setEditing(feature)
  }
  const finish = () => {
    if (editingRef.current) api.unlock(obj.id).catch(() => {})
    setEditing(null)
  }
  const busy = useRef(false)
  const commit = async (feature: string, value: unknown, explicitBase?: number) => {
    const base = explicitBase ?? (editingRef.current === feature ? editBase.current : version.current)
    if (busy.current) return // Enter + blur must not send the same edit twice
    if (conflict?.feature === feature && explicitBase === undefined) return // pending conflict: only its buttons decide
    const current = obj.attributes.find((a) => a.name === feature)?.value ?? (feature === 'name' ? obj.name : null)
    if (!conflict && String(value ?? '') === String(current ?? '')) {
      if (editingRef.current === feature) finish() // nothing changed: no edit, no history entry
      return
    }
    busy.current = true
    setMsg(null)
    const r = await api.set({ id: obj.id, feature, value, baseVersion: base }).finally(() => (busy.current = false))
    if (r.ok) {
      version.current = r.version
      setConflict(null)
      if (editingRef.current === feature) finish()
    } else if (r.conflict) {
      setConflict({ feature, mine: value, c: r.conflict })
    } else if (r.holder) {
      setMsg(`${r.holder.user} is editing ${r.holder.feature ?? 'this element'}`)
    } else {
      setMsg(r.error ?? 'edit failed')
    }
  }

  const attr = (n: string) => obj.attributes.find((a) => a.name === n)
  const nameAttr = attr('name')
  const descAttr = attr('description')
  const summary = attr('summary')?.value
  const description = descAttr?.value ?? ''
  const readOnly = !!obj.readOnly
  const canEdit = (a?: Attr) => !!a?.editable && !lockedByOther && !readOnly
  // the root model whose own file this is (an imported model): edit it there
  const owner = readOnly && resource?.path ? rootModels?.find((m) => m.model.replace(/\.di$/, '.uml') === resource.path) : undefined
  const tableAttrs = obj.attributes.filter((a) => a.name !== 'description')
  const shown = tableAttrs.filter((a) => showEmpty || (a.value !== null && a.value !== '' && a.value !== '[]'))
  const hiddenCount = tableAttrs.length - shown.length

  return (
    <div className={`props${loading ? ' stale' : ''}`}>
      <div className="props-head">
        <Icon k={obj.icon} type={stereotypeNames(obj.stereotypes)[0] ?? obj.type} big />
        <div style={{ flex: 1, minWidth: 0 }}>
          {editing === 'name' ? (
            <input
              className="name-input"
              autoFocus
              value={draft}
              onChange={(e) => setDraft(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter') commit('name', draft)
                if (e.key === 'Escape') finish()
              }}
              onBlur={() => document.hasFocus() && editingRef.current === 'name' && commit('name', draft)} // not on window switch
            />
          ) : (
            <div className="props-name">
              {obj.name || <i className="muted">unnamed</i>}
              {canEdit(nameAttr) && (
                <button className="pencil" title="Rename" onClick={() => start('name', obj.name)}>
                  <Pencil size={13} />
                </button>
              )}
            </div>
          )}
          <div className="muted small">
            {obj.stereotypes?.length ? <span title={obj.stereotypes.join(', ')}>«{stereotypeNames(obj.stereotypes).join(', ')}» </span> : null}
            {obj.type} <span className="dim">· {obj.package}</span>
          </div>
        </div>
        <div className="props-head-btns">
          <button className="reveal-btn" title="Show in the model tree" onClick={() => onReveal(obj.id)}>
            <LocateFixed size={13} /> Show in tree
          </button>
          {onCopyLink && (
            <button className="reveal-btn" title="Copy a link that opens this element (on its diagram when one is open)" onClick={() => onCopyLink(obj.id, obj.name || obj.type)}>
              <Link2 size={13} /> Copy link
            </button>
          )}
        </div>
      </div>

      {readOnly && (
        <div className="lock-banner ro-banner">
          <LockIcon size={13} />
          <span>
            Read-only here: it lives in <b title={resource?.uri ?? obj.resource ?? ''}>{resource?.path ?? resource?.name ?? obj.resource}</b>
            {resource ? ` (${resource.kind === 'import' ? 'an imported model' : resource.kind})` : ''}.
          </span>
          {owner && onOpenModel && (
            <button onClick={() => onOpenModel(owner.model)} title={`open ${owner.model} to edit it`}>
              Open {owner.name}
            </button>
          )}
        </div>
      )}
      {!readOnly && resource && resource.kind === 'fragment' && (
        <div className="file-line small muted">
          <FileText size={11} /> in {resource.path ?? resource.name} (controlled)
        </div>
      )}
      {lockedByOther && (
        <div className="lock-banner">
          <Avatar name={lock!.user} size={18} /> <b>{lock!.user}</b> is editing {lock!.feature ?? 'this element'}
        </div>
      )}
      {conflict && (
        <div className="conflict-banner">
          <div>
            <b>{conflict.feature}</b> was changed{conflict.c.by ? ` by ${conflict.c.by}` : ''} while you were editing
            {conflict.feature !== 'description' && conflict.c.value !== null ? (
              <>
                {' '}
                to “<i>{conflict.c.value}</i>”
              </>
            ) : null}
            .
          </div>
          <div className="notice-actions">
            <button onClick={() => commit(conflict.feature, conflict.mine, conflict.c.version)}><Replace size={13} /> Overwrite with mine</button>
            <button
              onClick={() => {
                setConflict(null)
                finish()
              }}
            >
              <Check size={13} /> Keep theirs
            </button>
          </div>
        </div>
      )}
      {msg && <div className="lock-banner error-banner">{msg}</div>}
      {alsoHere.length > 0 && (
        <div className="also-here">
          {alsoHere.map((n) => (
            <Avatar key={n} name={n} size={18} />
          ))}
          <span className="small muted">also {alsoHere.length > 1 ? 'have' : 'has'} this selected</span>
        </div>
      )}
      <div className="crumbs">
        {obj.path.slice(0, -1).map((p) => (
          <span key={p.id}>
            <a onClick={() => onSelect(p.id)} title={p.type}>
              {p.name || p.type}
            </a>
            <span className="dim"> › </span>
          </span>
        ))}
      </div>

      {tool.has('stmTexts') && STM_METACLASSES.has(obj.metaclass ?? obj.type) && (
        <StmTexts id={obj.id} version={obj.version} readOnly={readOnly || lockedByOther} onSelect={onSelect} />
      )}

      {summary && editing !== 'summary' && <div className="summary">{summary}</div>}
      {(description || descAttr?.editable) && (
        <Section id="description" title="Description">
          {editing === 'description' ? (
            <RichEditor html={description} onSave={(h) => commit('description', h)} onCancel={finish} />
          ) : (
            <>
              {description ? (
                <RichText html={description} links={obj.links ?? {}} onSelect={onSelect} onOpenRepresentation={onOpenRepresentation} />
              ) : (
                <div className="dim small pad-l">No description.</div>
              )}
              {canEdit(descAttr) && (
                <button className="edit-btn" onClick={() => start('description', description)}>
                  <Pencil size={13} /> Edit description
                </button>
              )}
            </>
          )}
        </Section>
      )}

      <Section id="attributes" title="Attributes" count={shown.length}>
        <table className="kv">
          <tbody>
            {shown.map((a) => (
              <tr key={a.name}>
                <th title={`${a.type}${a.editable ? '' : ' (read-only)'}`}>{a.name}</th>
                <td className={a.name === 'id' ? 'mono small' : ''}>
                  <Value
                    a={a}
                    editing={editing === a.name && a.name !== 'name'} // the name is edited in the header
                    draft={draft}
                    canEdit={canEdit(a)}
                    onDraft={setDraft}
                    onStart={() => start(a.name, a.value)}
                    onCommit={(v) => commit(a.name, v)}
                    onCancel={finish}
                  />
                </td>
              </tr>
            ))}
          </tbody>
        </table>
        {hiddenCount > 0 && (
          <div className="dim small pad-l link" onClick={() => setShowEmpty(true)}>
            {hiddenCount} empty attributes hidden — show
          </div>
        )}
        {showEmpty && (
          <div className="dim small pad-l link" onClick={() => setShowEmpty(false)}>
            hide empty attributes
          </div>
        )}
      </Section>

      {obj.partial && <div className="dim small pad-l">{tool.name} lists only the name for now (the puppet has no /object yet).</div>}

      {tool.has('browse') && (
        <Section id="semantic" title="Semantic browser">
          <SemanticBrowser {...browse} onSelect={onSelect} onOpenRepresentation={onOpenRepresentation} />
        </Section>
      )}

      {obj.references.length > 0 && (
        <Section id="emfrefs" title="EMF references" count={obj.references.length} defaultOpen={false}>
          {obj.references.map((r) => (
            <div key={r.name} className="ref">
              <div className="ref-name">
                {r.name}
                {r.derived && <span className="tag">derived</span>}
                {r.many && <span className="dim small"> {r.count}</span>}
              </div>
              <div className="chips">
                {r.targets.map((t) => (
                  <Chip key={r.name + t.id} r={t} onClick={() => onSelect(t.id)} />
                ))}
                {r.count > r.targets.length && <span className="dim small">+{r.count - r.targets.length} more</span>}
              </div>
            </div>
          ))}
        </Section>
      )}

      {(obj.representations.length > 0 || (onCreatedDiagram && tool.has('createDiagram') && !readOnly)) && (
        <Section id="ownedreps" title="Diagrams of this element" count={obj.representations.length}>
          {onCreatedDiagram && tool.has('createDiagram') && !readOnly && <NewDiagram id={obj.id} onCreated={(uid, name) => onCreatedDiagram(uid, name, obj.id)} />}
          {obj.representations.map((d) => (
            <div key={d.id} className="row rep" style={{ paddingLeft: 14 }} onClick={() => onOpenRepresentation(d.id)}>
              <Icon k={d.icon} rep />
              <span className="label">{d.name}</span>
            </div>
          ))}
        </Section>
      )}
    </div>
  )
}

/** One attribute value: text-like kinds edit inline under a lease; booleans and enums apply immediately. */
function Value({
  a,
  editing,
  draft,
  canEdit,
  onDraft,
  onStart,
  onCommit,
  onCancel,
}: {
  a: Attr
  editing: boolean
  draft: string
  canEdit: boolean
  onDraft: (v: string) => void
  onStart: () => void
  onCommit: (v: unknown) => void
  onCancel: () => void
}) {
  if (canEdit && a.kind === 'boolean') {
    return <input type="checkbox" checked={a.value === 'true'} onChange={(e) => onCommit(e.target.checked)} />
  }
  if (canEdit && a.kind === 'enum' && a.literals) {
    return (
      <select className="enum" value={a.value ?? ''} onChange={(e) => onCommit(e.target.value)}>
        {a.literals.map((l) => (
          <option key={l}>{l}</option>
        ))}
      </select>
    )
  }
  const textual = a.kind === 'string' || a.kind === 'integer' || a.kind === 'number'
  if (editing && textual) {
    return (
      <input
        className="cell-input"
        autoFocus
        type={a.kind === 'string' ? 'text' : 'number'}
        value={draft}
        onChange={(e) => onDraft(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === 'Enter') onCommit(draft)
          if (e.key === 'Escape') onCancel()
        }}
        onBlur={() => document.hasFocus() && onCommit(draft)} // a window switch must not save a half-typed value
      />
    )
  }
  if (canEdit && textual) {
    return (
      <span className="editable" title="Click to edit" onClick={onStart}>
        {a.value ?? <i className="dim">empty</i>}
      </span>
    )
  }
  return <>{a.value}</>
}

function Chip({ r, onClick }: { r: Ref; onClick: () => void }) {
  return (
    <span className="chip" onClick={onClick} title={`${r.type} ${r.id}`}>
      <Icon k={r.icon} type={r.type} />
      {r.name || <i>{r.type}</i>}
    </span>
  )
}
