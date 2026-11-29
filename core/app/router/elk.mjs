// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

// ELK layout (elkjs), line protocol: one ELK JSON graph per stdin line, one response per stdout line.
//   response: the laid-out graph, or {"error": "..."} when ELK rejects the graph (the process keeps running)
import ELK from 'elkjs/lib/elk.bundled.js'
import readline from 'node:readline'

const elk = new ELK()
const rl = readline.createInterface({ input: process.stdin })
// one request at a time, in order: the backend waits for each answer before sending the next
let queue = Promise.resolve()
rl.on('line', (line) => {
  queue = queue.then(async () => {
    let out
    try {
      out = await elk.layout(JSON.parse(line))
    } catch (e) {
      out = { error: String(e?.message ?? e) }
    }
    process.stdout.write(JSON.stringify(out) + '\n')
  })
})
