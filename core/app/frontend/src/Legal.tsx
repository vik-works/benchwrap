// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

import { useEffect, useState, type ReactNode } from 'react'
import { ArrowLeft, ExternalLink } from 'lucide-react'
import { lobbyApi, lobbyRoot } from './base'

/**
 * The Legal section (`<root>/#legal`): who runs this deployment and its notices (the lobby catalog's [legal], served
 * at lobby/api/legal; whatever is not configured is left out), a plain-language summary of what happens with a
 * visitor's data, the assistant's AI notice, and the open-source notices (the web UI's third-party packages come from
 * third-party-licenses.json, written by the build).
 */
export type LegalInfo = {
  operator?: string
  contact?: string
  imprint?: string
  privacy?: string
  terms?: string
  source?: string
  log_retention?: string
  assistant_host?: string
  idle_minutes?: number | null
  retain_hours?: number | null
  tools?: string[]
  assistant?: { offered: boolean; label: string }
}
type Pkg = { name: string; version: string; license: string; url: string; notices: string[] }

export const LEGAL_HASH = '#legal'
/** where the Legal section is, from any page (the lobby's root, or the dev server's) */
export const legalHref = `${lobbyRoot}${LEGAL_HASH}`

/** true while the page's hash asks for the Legal section (#legal, or #legal-<part> for a part of it) */
export function useLegalHash(): boolean {
  const is = () => location.hash === LEGAL_HASH || location.hash.startsWith(`${LEGAL_HASH}-`)
  const [on, setOn] = useState(is)
  useEffect(() => {
    const f = () => setOn(is())
    window.addEventListener('hashchange', f)
    return () => window.removeEventListener('hashchange', f)
  }, [])
  return on
}

async function json<T>(url: string): Promise<T | null> {
  try {
    const r = await fetch(url, { headers: { Accept: 'application/json' } })
    if (!r.ok || !(r.headers.get('content-type') ?? '').includes('json')) return null
    return (await r.json()) as T
  } catch {
    return null
  }
}

const Ext = ({ href, children }: { href: string; children: ReactNode }) => (
  <a href={href} target="_blank" rel="noopener noreferrer">
    {children}
    <ExternalLink size={11} className="ext" />
  </a>
)

const mail = (addr: string) => <a href={`mailto:${addr}`}>{addr}</a>

const TOOLS: Record<string, { name: string; site: string; source: string; extra: string }> = {
  capella: {
    name: 'Eclipse Capella',
    site: 'https://eclipse.dev/capella/',
    source: 'https://github.com/eclipse-capella/capella',
    extra: 'with the Eclipse platform, EMF, GMF and Sirius components it includes',
  },
  papyrus: {
    name: 'Eclipse Papyrus (SysML)',
    site: 'https://eclipse.dev/papyrus/',
    source: 'https://gitlab.eclipse.org/eclipse/papyrus/org.eclipse.papyrus',
    extra: 'with the Eclipse platform, EMF and GMF components it includes',
  },
}

export function Legal() {
  const [info, setInfo] = useState<LegalInfo | null | undefined>(undefined)
  const [me, setMe] = useState<string | null>(null)
  const [pkgs, setPkgs] = useState<Pkg[] | null | undefined>(undefined)
  const [forgotten, setForgotten] = useState(false)

  /** what BenchWrap keeps in this browser (its keys all start with "puppet."), gone */
  const forget = () => {
    for (const store of [localStorage, sessionStorage]) {
      try {
        for (const k of Object.keys(store)) if (k.startsWith('puppet.')) store.removeItem(k)
      } catch {
        /* storage blocked: nothing kept either */
      }
    }
    setForgotten(true)
  }

  useEffect(() => {
    document.title = 'BenchWrap · Legal'
    void json<LegalInfo>(`${lobbyApi}/legal`).then(setInfo)
    void json<{ user: string | null }>(`${lobbyApi}/me`).then((d) => setMe(d?.user ?? null))
    void json<Pkg[]>(`${lobbyRoot}third-party-licenses.json`).then((d) => setPkgs(Array.isArray(d) ? d : null))
  }, [])

  // a deep link to a part (#legal-data, #legal-ai, #legal-open-source) scrolls there once it is rendered
  useEffect(() => {
    if (info === undefined) return
    const part = location.hash.slice(LEGAL_HASH.length + 1)
    if (part) document.getElementById(`legal-${part}`)?.scrollIntoView()
  }, [info])

  const lobby = !!info
  const links = info ? ([['Imprint', info.imprint], ['Privacy notice', info.privacy], ['Terms of use', info.terms]] as const) : []
  const configured = links.filter(([, u]) => u)
  const assistant = info?.assistant?.offered
  const known = (info?.tools ?? []).filter((t) => TOOLS[t])
  const tools = known.length ? known : Object.keys(TOOLS)
  const op = info?.operator || 'the operator'

  return (
    <div className="lobby legal">
      <header className="lobby-head">
        <a className="lobby-link" href={lobbyRoot} title={lobby ? 'Back to the model selection' : 'Back'}>
          <ArrowLeft size={13} /> {lobby ? 'Lobby' : 'Back'}
        </a>
        <div className="brand">
          BenchWrap<span className="dim"> · Legal</span>
        </div>
      </header>

      <div className="lobby-body legal-body">
        <section>
          <h1>Legal</h1>
          {info?.operator && (
            <p className="legal-lead">
              This sandbox is run by <b>{info.operator}</b>
              {info.contact && <>; questions and data protection requests to {mail(info.contact)}</>}.
            </p>
          )}
          {info === null && (
            <p className="legal-lead muted">
              No lobby answers here (a development setup): this page shows the open-source notices only. A deployment sets
              its operator, imprint, privacy notice and terms in the lobby catalog's <code>[legal]</code> table.
            </p>
          )}
          {lobby &&
            (configured.length ? (
              <ul className="legal-links">
                {configured.map(([label, url]) => (
                  <li key={label}>
                    <Ext href={url!}>{label}</Ext>
                  </li>
                ))}
              </ul>
            ) : (
              <p className="muted">This deployment has not configured an imprint, privacy notice or terms of use.</p>
            ))}
        </section>

        {lobby && (
          <section id="legal-data" className="legal-card">
            <h2>What happens with your data here</h2>
            <p className="muted small">
              A short summary{info.privacy ? <>; the <Ext href={info.privacy}>privacy notice</Ext> is what counts</> : ''}.
            </p>
            <ul>
              <li>
                <b>Your name.</b>{' '}
                {me ? (
                  <>
                    You are signed in with Google: your email address (<b>{me}</b>) is your name here.
                  </>
                ) : (
                  <>The name you enter in the lobby is kept in your browser, so you need not type it again.</>
                )}{' '}
                It is sent with your requests and shown to everyone in the same model: next to your cursor, your selection
                and your changes, and as the author of your changes in the model's change history.{me ? '' : ' A nickname is fine.'}
              </li>
              <li>
                <b>Your edits are public and temporary.</b> Everyone in the same model sees your changes live. Each model is
                a shared copy. The instance stops
                {info.idle_minutes ? <> {info.idle_minutes} minutes after it was last used</> : ' after a while without visitors'}
                {info.retain_hours ? (
                  <>
                    ; the copy and its change history are kept {info.retain_hours} hours more, so that you can resume where you
                    left off, and are deleted after that
                  </>
                ) : (
                  <>, and the copy is deleted together with its change history</>
                )}
                . The next visitor after that starts from the original model.
              </li>
              <li>
                <b>Server logs.</b> For each request the web server records the time, your IP address, the address
                requested and the result{me ? ', and your Google email address' : ''}. These logs serve to run the sandbox
                and to fend off abuse, and are deleted after{' '}
                {info.log_retention ? <b>{info.log_retention}</b> : 'a limited time (see the privacy notice)'}. The
                per-visitor rate limits keep IP addresses in memory only, for a few minutes.
              </li>
              {assistant && (
                <li>
                  <b>The assistant.</b> If you use it, your messages and the parts of the model it reads are processed by a
                  language model {info.assistant_host || `run by ${op}`}. Its server records that a request ran, not what
                  it contained; the conversation is not stored on the server and ends with your browser tab.
                </li>
              )}
              <li>
                <b>Your browser.</b> BenchWrap keeps only your name and interface preferences (panel sizes, filters, view
                options) in your browser's local storage, and a random id per tab in its session storage. It sets no
                cookies and uses no analytics, tracking or advertising.
                {me && ' The Google sign-in keeps you signed in with a cookie of its own.'}{' '}
                <button className="legal-forget" onClick={forget} disabled={forgotten}>
                  {forgotten ? 'Forgotten' : 'Forget my name and preferences'}
                </button>
              </li>
              <li>
                <b>Please enter nothing personal or confidential</b>: the models are public demo content, and so is
                everything you type into them.
              </li>
            </ul>
            {(info.privacy || info.contact) && (
              <p className="small muted">
                Your rights (access, erasure, objection, complaint to a supervisory authority) and the legal bases are in
                the {info.privacy ? <Ext href={info.privacy}>privacy notice</Ext> : 'privacy notice'}
                {info.contact && <>; contact: {mail(info.contact)}</>}.
              </p>
            )}
          </section>
        )}

        {assistant && (
          <section id="legal-ai" className="legal-card">
            <h2>The assistant is an AI system</h2>
            <p>
              The assistant's answers and proposed changes are generated by a language model, not by a person. They can be
              wrong, incomplete or misleading: check them against the model before you rely on them.
            </p>
            <p>
              It does not change the model by itself. It proposes a plan; only the steps you approve are applied, in your
              name and marked “(assistant)”, visible to everyone in the model and undoable like any other change. It
              answers questions about the model in this sandbox only, and it is offered only while its server is up.
            </p>
            {info.assistant?.label && <p className="small muted">{info.assistant.label}.</p>}
          </section>
        )}

        <section id="legal-open-source" className="legal-card">
          <h2>Open source</h2>
          <ul>
            <li>
              <b>BenchWrap</b>, the web interface and the server parts that drive the modelling tools: © 2026 vikworks UG
              (haftungsbeschränkt), <Ext href="https://www.apache.org/licenses/LICENSE-2.0">Apache-2.0</Ext>.{' '}
              {info?.source ? (
                <>
                  Source: <Ext href={info.source}>{info.source.replace(/^https?:\/\//, '')}</Ext>.
                </>
              ) : (
                <>Source code available on request{info?.contact ? <> from {mail(info.contact)}</> : ''}.</>
              )}
            </li>
            {tools.map((t) => (
              <li key={t}>
                <b>{TOOLS[t].name}</b> runs unmodified on the server, {TOOLS[t].extra}:{' '}
                <Ext href="https://www.eclipse.org/legal/epl-2.0/">EPL-2.0</Ext> (some components under their own
                licences, listed in the tool's distribution). Source:{' '}
                <Ext href={TOOLS[t].source}>{TOOLS[t].source.replace(/^https:\/\//, '')}</Ext>, project:{' '}
                <Ext href={TOOLS[t].site}>{TOOLS[t].site.replace(/^https:\/\/|\/$/g, '')}</Ext>.
              </li>
            ))}
          </ul>
          <h3>Packages in this web interface</h3>
          {pkgs?.length ? (
            <>
              <div className="legal-pkgs">
                <table>
                  <thead>
                    <tr>
                      <th>Package</th>
                      <th>Version</th>
                      <th>Licence</th>
                    </tr>
                  </thead>
                  <tbody>
                    {pkgs.map((p) => (
                      <tr key={p.name}>
                        <td>
                          <Ext href={p.url}>{p.name}</Ext>
                        </td>
                        <td className="muted">{p.version}</td>
                        <td>{p.license}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <p className="small muted">
                Their licence and notice texts in full: <a href={`${lobbyRoot}third-party-licenses.txt`}>third-party-licenses.txt</a>.
                Server-side components run on the operator's machines and are not handed to visitors.
              </p>
            </>
          ) : (
            <p className="small muted">
              {pkgs === undefined
                ? 'loading…'
                : 'The list is written when the web interface is built (npm run build); this copy has none.'}
            </p>
          )}
        </section>
      </div>
    </div>
  )
}
