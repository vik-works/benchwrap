// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

import { useEffect, useRef, useState } from 'react'

/** Phone layout: one pane at a time with a bottom tab bar (keep in sync with the media block in index.css). */
export const MOBILE_QUERY = '(max-width: 760px)'
/** a finger (or anything else imprecise) is the main pointer: editing gestures become explicit */
export const COARSE_QUERY = '(pointer: coarse)'

const matches = (q: string) => {
  try {
    return window.matchMedia(q).matches
  } catch {
    return false
  }
}

export const isMobile = () => matches(MOBILE_QUERY)
export const isCoarse = () => matches(COARSE_QUERY)

export function useMediaQuery(q: string): boolean {
  const [m, setM] = useState(() => matches(q))
  useEffect(() => {
    const mq = window.matchMedia(q)
    const on = () => setM(mq.matches)
    on()
    mq.addEventListener('change', on)
    return () => mq.removeEventListener('change', on)
  }, [q])
  return m
}

export const LONG_PRESS_MS = 500
/** how far a finger may wander and still count as a tap or a long press (px) */
export const TAP_SLOP = 10

/**
 * Long press for touch (iOS Safari has no contextmenu event): returns pointer handlers that call `fire` with the
 * screen position after LONG_PRESS_MS without moving. Mouse and pen are left alone (right-click stays as it is).
 * The click that may follow a long press is swallowed.
 */
export function useLongPress<T>(fire: (arg: T, x: number, y: number) => void) {
  const st = useRef<{ timer: number; x: number; y: number; fired: boolean } | null>(null)
  const swallow = useRef(0)
  const cancel = () => {
    if (st.current) window.clearTimeout(st.current.timer)
    st.current = null
  }
  return (arg: T) => ({
    onPointerDown: (e: React.PointerEvent) => {
      if (e.pointerType !== 'touch') return
      cancel()
      const x = e.clientX
      const y = e.clientY
      const s = { x, y, fired: false, timer: 0 }
      s.timer = window.setTimeout(() => {
        s.fired = true
        swallow.current = Date.now()
        navigator.vibrate?.(15)
        fire(arg, x, y)
      }, LONG_PRESS_MS)
      st.current = s
    },
    onPointerMove: (e: React.PointerEvent) => {
      const s = st.current
      if (s && Math.hypot(e.clientX - s.x, e.clientY - s.y) > TAP_SLOP) cancel()
    },
    onPointerUp: cancel,
    onPointerCancel: cancel,
    /** true when this click is the tail of a long press (then the caller ignores it) */
    swallowClick: () => Date.now() - swallow.current < 900,
  })
}
