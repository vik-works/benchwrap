// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

import { Boxes, FileText, FolderOpen, Library, Lock, Shapes, Split } from 'lucide-react'
import type { ReactNode } from 'react'
import type { ModelResource, Resources as ResourcesData, RootModel } from './api'

type Props = {
  data: ResourcesData | null
  models: RootModel[]
  error: string | null
  /** a model file, fragment, import, profile or library: show its roots in the model tree */
  onReveal: (r: ModelResource) => void
  /** another root model of the project: switch the session to it */
  onSwitch: (model: string) => void
  switching: string | null
}

const KIND_LABEL: Record<string, string> = {
  model: 'model',
  fragment: 'controlled',
  import: 'imported',
  profile: 'profile',
  library: 'library',
  diagrams: 'diagrams',
}

const kindIcon = (r: ModelResource) =>
  r.kind === 'fragment' ? <Split size={13} /> : r.kind === 'profile' ? <Shapes size={13} /> : r.kind === 'library' ? <Library size={13} /> : r.kind === 'import' ? <Boxes size={13} /> : <FileText size={13} />

/**
 * The model as a federation of files (feature "resources"): project → root models → the open model's file and its
 * controlled fragments (each with its diagram files), then what it pulls in: imported models, profiles, libraries
 * (read-only ones locked). Clicking a file reveals its roots in the model tree; clicking another root model opens it.
 */
export function ResourcesPanel({ data, models, error, onReveal, onSwitch, switching }: Props) {
  if (error) return <div className="tree"><div className="row error">{error}</div></div>
  if (!data) return <div className="tree"><div className="row muted">loading…</div></div>
  const all = data.resources
  const childrenOf = (uri: string) => all.filter((r) => r.parent === uri)
  const roots = (r: ModelResource) => r.roots.map((x) => x.name || x.type).join(', ')

  const row = (r: ModelResource, depth: number): ReactNode => {
    const sub = childrenOf(r.uri)
    const where = r.path ?? r.uri
    return (
      <div key={r.uri}>
        <div
          className={`row res-row ${r.kind}`}
          style={{ paddingLeft: 8 + depth * 14 }}
          onClick={() => onReveal(r)}
          title={`${where}\n${KIND_LABEL[r.kind] ?? r.kind}${r.readOnly ? ', read-only' : ''}${r.dirty ? ', unsaved changes' : ''}${r.roots.length ? `\nroots: ${roots(r)}${(r.rootCount ?? 0) > r.roots.length ? ' …' : ''}` : ''}`}
        >
          <span className="res-ico">{kindIcon(r)}</span>
          <span className="label">
            {r.name ?? where.split('/').pop()}
            {r.kind !== 'diagrams' && r.roots.length > 0 && <span className="muted small"> {roots(r)}</span>}
          </span>
          {r.dirty && <span className="dirty-dot" title="unsaved changes">●</span>}
          {r.kind !== 'model' && r.kind !== 'diagrams' && <span className="tag">{KIND_LABEL[r.kind]}</span>}
          {r.readOnly && <Lock size={11} className="ro-lock" aria-label="read-only" />}
        </div>
        {sub
          .sort((a, b) => Number(a.kind === 'diagrams') - Number(b.kind === 'diagrams') || a.uri.localeCompare(b.uri))
          .map((c) => row(c, depth + 1))}
      </div>
    )
  }

  const own = all.filter((r) => r.kind === 'model')
  const known = new Set<string>()
  const mark = (r: ModelResource) => {
    known.add(r.uri)
    childrenOf(r.uri).forEach(mark)
  }
  own.forEach(mark)
  const external = (kind: string) => all.filter((r) => r.kind === kind && !(r.parent && all.some((p) => p.uri === r.parent && p.kind === kind)))
  external('import').forEach(mark)
  const projects = [...new Set(models.map((m) => m.project))]
  const section = (title: string, list: ModelResource[]) =>
    list.length > 0 && (
      <>
        <div className="group">
          {title} <span className="count">{list.length}</span>
        </div>
        {list.map((r) => row(r, 0))}
      </>
    )

  return (
    <div className="tree resources">
      {projects.map((p) => (
        <div key={p}>
          <div className="group">
            <FolderOpen size={12} /> {p}
          </div>
          {models
            .filter((m) => m.project === p)
            .map((m) =>
              m.current ? (
                <div key={m.model}>
                  <div className="row res-model current" style={{ paddingLeft: 8 }} title={`${m.model} (open)`}>
                    <span className="res-ico">
                      <Boxes size={13} />
                    </span>
                    <span className="label">
                      <b>{m.name}</b> <span className="muted small">open</span>
                    </span>
                  </div>
                  {own.map((r) => row(r, 1))}
                </div>
              ) : (
                <div
                  key={m.model}
                  className="row res-model"
                  style={{ paddingLeft: 8 }}
                  onClick={() => onSwitch(m.model)}
                  title={`${m.model}\nopen this model (for everyone on this server)`}
                >
                  <span className="res-ico">
                    <Boxes size={13} />
                  </span>
                  <span className="label">{m.name}</span>
                  <span className="muted small">{switching === m.model ? 'opening…' : 'open'}</span>
                </div>
              ),
            )}
        </div>
      ))}
      {section('Imported models', external('import'))}
      {section('Profiles', all.filter((r) => r.kind === 'profile'))}
      {section('Libraries', all.filter((r) => r.kind === 'library'))}
      {section('Other files', all.filter((r) => r.kind === 'diagrams' && !known.has(r.uri) && !(r.parent && all.some((p) => p.uri === r.parent))))}
    </div>
  )
}
