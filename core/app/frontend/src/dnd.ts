// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

/**
 * A model element being dragged from the tree. HTML5 drag-and-drop hides the payload until the drop, but the diagram
 * wants to show valid drop targets while hovering: so the tree also leaves it here.
 */
export type TreeDrag = { id: string; name: string | null; type: string | null }

export const dnd: { current: TreeDrag | null } = { current: null }

export const TREE_MIME = 'application/x-benchwrap-element'
