// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

import { useCallback, useEffect, useRef, useState } from 'react'

/** A width that survives reloads (per browser; storage may be unavailable, then it just isn't remembered). */
export function useStoredWidth(key: string, initial: number): [number, (w: number) => void] {
  const [w, setW] = useState(() => {
    try {
      const v = Number(localStorage.getItem(key))
      return Number.isFinite(v) && v > 0 ? v : initial
    } catch {
      return initial
    }
  })
  const set = useCallback(
    (v: number) => {
      setW(v)
      try {
        localStorage.setItem(key, String(Math.round(v)))
      } catch {
        /* ignore */
      }
    },
    [key],
  )
  return [w, set]
}

/** An on/off setting that survives reloads (per browser), with a functional setter like useState's. */
export function useStoredFlag(key: string, initial: boolean): [boolean, (v: boolean | ((cur: boolean) => boolean)) => void] {
  const [v, setV] = useState(() => {
    try {
      const s = localStorage.getItem(key)
      return s === null ? initial : s === '1'
    } catch {
      return initial
    }
  })
  const set = useCallback(
    (n: boolean | ((cur: boolean) => boolean)) =>
      setV((cur) => {
        const next = typeof n === 'function' ? n(cur) : n
        try {
          localStorage.setItem(key, next ? '1' : '0')
        } catch {
          /* ignore */
        }
        return next
      }),
    [key],
  )
  return [v, set]
}

type Props = {
  /** which side of its panel the handle sits on: the left panel's handle is on its right edge and vice versa */
  edge: 'left' | 'right'
  width: number
  min: number
  max: number
  initial: number
  onChange: (w: number) => void
}

/** Drag handle on a sidebar edge. Drag to resize, double-click to reset. */
export function Splitter({ edge, width, min, max, initial, onChange }: Props) {
  const start = useRef<{ x: number; w: number } | null>(null)
  const [dragging, setDragging] = useState(false)

  useEffect(() => {
    if (!dragging) return
    const move = (e: MouseEvent) => {
      const s = start.current
      if (!s) return
      const dx = e.clientX - s.x
      const w = edge === 'right' ? s.w + dx : s.w - dx
      onChange(Math.max(min, Math.min(max, w, window.innerWidth - 360)))
    }
    const up = () => {
      start.current = null
      setDragging(false)
    }
    window.addEventListener('mousemove', move)
    window.addEventListener('mouseup', up)
    document.body.classList.add('resizing')
    return () => {
      window.removeEventListener('mousemove', move)
      window.removeEventListener('mouseup', up)
      document.body.classList.remove('resizing')
    }
  }, [dragging, edge, min, max, onChange])

  return (
    <div
      className={`splitter ${edge}${dragging ? ' active' : ''}`}
      title="Drag to resize · double-click to reset"
      onMouseDown={(e) => {
        e.preventDefault()
        start.current = { x: e.clientX, w: width }
        setDragging(true)
      }}
      onDoubleClick={() => onChange(initial)}
    />
  )
}
