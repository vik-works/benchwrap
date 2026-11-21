// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

// Orthogonal edge routing around fixed boxes with libavoid (the router ELK uses for "keep the nodes, route the edges").
// Line protocol: one JSON request per stdin line, one JSON response per stdout line.
//   request:  {nodes: [{id, box: [x, y, w, h], border: bool, parent}], edges: [{id, source, target}], only?: [edgeId]}
//   response: {edges: {id: {points: [[x, y], ...]}}, ms, routers}
// Hierarchy: libavoid knows no nesting, so a box that contains an edge's end is not an obstacle for that edge. Edges
// with the same set of such boxes share one router (so their parallel segments are nudged apart).
import { AvoidLib } from 'libavoid-js'
import readline from 'node:readline'

await AvoidLib.load()
const A = AvoidLib.getInstance()
const PORT_PIN = 1
const CENTRE_PIN = 2

const contains = (b, p) => p[0] > b[0] && p[0] < b[0] + b[2] && p[1] > b[1] && p[1] < b[1] + b[3]

const FLIP = { L: 'R', R: 'L', T: 'B', B: 'T' }
const isInside = (n, ancestorId, byId) => {
  for (let p = n; p; p = p.parent ? byId.get(p.parent) : null) if (p.parent === ancestorId) return true
  return false
}

/**
 * Where an end attaches: a port on the side facing away from its component (towards the inside when the other end
 * is within that same component, e.g. Capella's internal physical path links), any other box from its centre.
 */
function attach(n, byId, other) {
  const [x, y, w, h] = n.box
  const parent = n.border && n.parent ? byId.get(n.parent) : null
  if (!parent) return { point: [x + w / 2, y + h / 2], pin: [0.5, 0.5], dir: A.ConnDirAll, cls: CENTRE_PIN }
  const [px, py, pw, ph] = parent.box
  const cx = x + w / 2, cy = y + h / 2
  const d = [
    [Math.abs(cx - px), 'L'],
    [Math.abs(px + pw - cx), 'R'],
    [Math.abs(cy - py), 'T'],
    [Math.abs(py + ph - cy), 'B'],
  ].sort((a, b) => a[0] - b[0])[0][1]
  const inward = other && isInside(other, n.parent, byId)
  const side = inward ? FLIP[d] : d
  if (inward) {
    // inward pins sit on the inner face of the port
    if (side === 'R') return { point: [x + w, cy], pin: [1, 0.5], dir: A.ConnDirRight, cls: PORT_PIN + 2 }
    if (side === 'L') return { point: [x, cy], pin: [0, 0.5], dir: A.ConnDirLeft, cls: PORT_PIN + 2 }
    if (side === 'B') return { point: [cx, y + h], pin: [0.5, 1], dir: A.ConnDirDown, cls: PORT_PIN + 2 }
    return { point: [cx, y], pin: [0.5, 0], dir: A.ConnDirUp, cls: PORT_PIN + 2 }
  }
  if (d === 'L') return { point: [x, cy], pin: [0, 0.5], dir: A.ConnDirLeft, cls: PORT_PIN }
  if (d === 'R') return { point: [x + w, cy], pin: [1, 0.5], dir: A.ConnDirRight, cls: PORT_PIN }
  if (d === 'T') return { point: [cx, y], pin: [0.5, 0], dir: A.ConnDirUp, cls: PORT_PIN }
  return { point: [cx, y + h], pin: [0.5, 1], dir: A.ConnDirDown, cls: PORT_PIN }
}

function route(req) {
  const t0 = performance.now()
  const byId = new Map(req.nodes.map((n) => [n.id, n]))
  const boxes = req.nodes.filter((n) => !n.border)
  const only = req.only ? new Set(req.only) : null
  const groups = new Map()
  for (const e of req.edges) {
    if (only && !only.has(e.id)) continue
    const s = byId.get(e.source), t = byId.get(e.target)
    if (!s || !t || s === t) continue
    const as = attach(s, byId, t), at = attach(t, byId, s)
    // boxes around either end are not obstacles for this edge (it has to get out of them)
    const open = boxes.filter((b) => contains(b.box, as.point) || contains(b.box, at.point)).map((b) => b.id).sort()
    const key = open.join(',')
    if (!groups.has(key)) groups.set(key, { open: new Set(open), edges: [] })
    groups.get(key).edges.push({ e, s, t, as, at })
  }
  const out = {}
  for (const g of groups.values()) {
    const r = new A.Router(A.OrthogonalRouting)
    r.setRoutingParameter(A.shapeBufferDistance, 6)
    r.setRoutingParameter(A.idealNudgingDistance, 6)
    r.setRoutingParameter(A.segmentPenalty, 10)
    r.setRoutingParameter(A.crossingPenalty, 50)
    r.setRoutingOption(A.nudgeOrthogonalSegmentsConnectedToShapes, true)
    r.setRoutingOption(A.nudgeSharedPathsWithCommonEndPoint, true)
    r.setRoutingOption(A.performUnifyingNudgingPreprocessingStep, true)
    const shapes = new Map()
    const shape = (n) => {
      if (!shapes.has(n.id)) {
        const [x, y, w, h] = n.box
        shapes.set(n.id, new A.ShapeRef(r, new A.Rectangle(new A.Point(x, y), new A.Point(x + w, y + h))))
      }
      return shapes.get(n.id)
    }
    for (const b of boxes) if (!g.open.has(b.id)) shape(b)
    for (const n of req.nodes) if (n.border) shape(n) // ports are obstacles too: lines should not run over them
    const pinned = new Set()
    const end = (n, a) => {
      const sh = shape(n)
      const k = n.id + ':' + a.cls
      if (!pinned.has(k)) {
        pinned.add(k)
        const pin = new A.ShapeConnectionPin(sh, a.cls, a.pin[0], a.pin[1], true, 0, a.dir)
        pin.setExclusive(false) // pins are exclusive by default: a second edge on the same port would find none
      }
      return new A.ConnEnd(sh, a.cls)
    }
    const conns = g.edges.map(({ e, s, t, as, at }) => [e.id, new A.ConnRef(r, end(s, as), end(t, at))])
    r.processTransaction()
    for (const [id, c] of conns) {
      const pl = c.displayRoute()
      const pts = []
      for (let i = 0; i < pl.size(); i++) {
        const p = pl.get_ps(i)
        pts.push([Math.round(p.x), Math.round(p.y)])
      }
      out[id] = { points: pts }
    }
    A.destroy(r)
  }
  return { edges: out, ms: Math.round(performance.now() - t0), routers: groups.size }
}

const rl = readline.createInterface({ input: process.stdin })
rl.on('line', (line) => {
  let res
  try {
    res = route(JSON.parse(line))
  } catch (err) {
    res = { error: String(err && err.stack ? err.stack : err) }
  }
  process.stdout.write(JSON.stringify(res) + '\n')
})
