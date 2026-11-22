// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

/**
 * A Vite build plugin: the third-party packages whose code ends up in the production bundle, with their licence
 * notices. Serving the built web UI hands that code to every visitor, so it ships with:
 *
 *   dist/third-party-licenses.json   [{name, version, license, url, notices: [file names]}], for the Legal section
 *   dist/third-party-licenses.txt    the same list with each package's licence and notice files in full
 *
 * Only modules Rollup actually included count (a tree-shaken import of one icon still counts its package); Vite's
 * own runtime helpers count as the package "vite".
 */

import { existsSync, readFileSync, readdirSync } from 'node:fs'
import { join } from 'node:path'

const NOTICE = /^(licen[cs]e|copying|notice)([.-].*)?$/i

/** "<root>/node_modules/<name>" (the last node_modules segment; scoped names keep their scope) */
function packageRoot(id) {
  const at = id.lastIndexOf('/node_modules/')
  if (at < 0) return null
  const rest = id.slice(at + '/node_modules/'.length).split('/')
  const name = rest[0].startsWith('@') ? `${rest[0]}/${rest[1]}` : rest[0]
  return { name, dir: id.slice(0, at) + '/node_modules/' + name }
}

function repoUrl(pkg) {
  let r = typeof pkg.repository === 'string' ? pkg.repository : pkg.repository?.url
  if (r) {
    r = r.replace(/^git\+/, '').replace(/\.git$/, '').replace(/^git:\/\//, 'https://')
    if (/^github:/.test(r)) r = 'https://github.com/' + r.slice(7)
    else if (/^[\w.-]+\/[\w.-]+$/.test(r)) r = 'https://github.com/' + r
    if (/^https?:\/\//.test(r)) return r
  }
  return typeof pkg.homepage === 'string' ? pkg.homepage : `https://www.npmjs.com/package/${pkg.name}`
}

export default function thirdPartyLicenses() {
  let root = '.'
  return {
    name: 'benchwrap-third-party-licenses',
    apply: 'build',
    configResolved(config) {
      root = config.root
    },
    generateBundle() {
      const dirs = new Map()
      for (const id of this.getModuleIds()) {
        const info = this.getModuleInfo(id)
        if (info && info.isIncluded === false) continue
        const clean = id.replace(/^\0/, '').split('?')[0]
        const p = packageRoot(clean)
        if (p) dirs.set(p.name, p.dir)
        else if (/^vite\//.test(clean)) dirs.set('vite', join(root, 'node_modules/vite'))
      }
      const out = []
      for (const [name, dir] of [...dirs].sort(([a], [b]) => a.localeCompare(b))) {
        const pj = join(dir, 'package.json')
        if (!existsSync(pj)) {
          this.warn(`third-party licences: no package.json for ${name} (${dir})`)
          continue
        }
        const pkg = JSON.parse(readFileSync(pj, 'utf8'))
        const license = typeof pkg.license === 'string' ? pkg.license : pkg.license?.type ?? 'UNKNOWN'
        const files = readdirSync(dir).filter((f) => NOTICE.test(f)).sort()
        if (!files.length) this.warn(`third-party licences: ${name} has no licence file`)
        out.push({
          name,
          version: pkg.version ?? '',
          license,
          url: repoUrl({ ...pkg, name }),
          notices: files,
          // Vite's own LICENSE.md goes on with the licences of what Vite bundles into itself (build tooling, not ours)
          texts: files.map((f) => readFileSync(join(dir, f), 'utf8').split(/\n# Licenses of bundled dependencies/)[0].trim()),
        })
      }
      this.emitFile({
        type: 'asset',
        fileName: 'third-party-licenses.json',
        source: JSON.stringify(out.map(({ texts: _texts, ...p }) => p), null, 1) + '\n',
      })
      const rule = '='.repeat(78)
      const txt = [
        'Third-party software in this web UI (its production bundle), with the licence and notice files each',
        'package ships. Generated at build time.',
        '',
        ...out.flatMap((p) => [
          rule,
          `${p.name} ${p.version}  (${p.license})  ${p.url}`,
          rule,
          ...(p.texts.length ? p.texts.flatMap((t, i) => [`--- ${p.notices[i]}`, t, '']) : ['(no licence file in the package)', '']),
        ]),
      ].join('\n')
      this.emitFile({ type: 'asset', fileName: 'third-party-licenses.txt', source: txt })
    },
  }
}
