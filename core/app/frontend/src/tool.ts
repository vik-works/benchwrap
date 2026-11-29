// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

import { createContext, useContext } from 'react'
import type { Capabilities } from './api'

/**
 * What the puppet behind the backend is and offers (its /capabilities, relayed in /api/status). Panels that need an
 * optional part of the puppet contract (Home, tables, scenario outline, menus, filters, palette, …) ask has(feature).
 */
export type Tool = {
  /** display name: "Capella", "Papyrus SysML" */
  name: string
  tool: string | null
  has: (feature: string) => boolean
  /** a diagram kind that is a sequence diagram (vertical position = event order) */
  isSequence: (kind: string | null | undefined) => boolean
  /** feed routes after which the representation list must be re-read */
  diagramListRoutes: string[]
  loaded: boolean
  /** a public sandbox (BENCHWRAP_PUBLIC on the backend): the assistant, imports and the like are off */
  public: boolean
}

export function makeTool(name: string | undefined, caps: Capabilities | undefined, isPublic = false): Tool {
  const features = new Set(caps?.features ?? [])
  const seq = (caps?.diagramKinds?.sequence ?? []).map((s) => s.toLowerCase())
  return {
    name: name ?? caps?.toolName ?? 'the tool',
    tool: caps?.tool ?? null,
    has: (f) => features.has(f),
    isSequence: (kind) => !!kind && seq.some((s) => kind.toLowerCase().includes(s)),
    diagramListRoutes: caps?.diagramListRoutes ?? ['/createDiagram', '/delete'],
    loaded: !!caps,
    public: isPublic,
  }
}

/** Before /api/status answers: nothing optional (no request for a feature the puppet may not have). */
export const ToolContext = createContext<Tool>(makeTool(undefined, undefined))

export const useTool = () => useContext(ToolContext)

/** Short stereotype names, for display: "SysML::Blocks::Block" -> "Block". */
export const stereotypeNames = (s: string[] | null | undefined) => (s ?? []).map((x) => x.split('::').pop() ?? x)
