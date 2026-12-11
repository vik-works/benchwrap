// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

/**
 * Under the lobby: what the workbench says about its instance's lifecycle (core/lobby, GET /lobby/api/models/<id>).
 * - the idle warning: "stopping in N s unless someone is active" with "I'm still here" (POST .../keepalive);
 * - after a start: "resumed where you left off" or "started from a fresh copy" (the lobby keeps a stopped instance's
 *   work for a while and resumes it on the next join);
 * - for the stopped banner: whether a new start resumes the kept work;
 * - for the History panel and Undo: when a resume began (resumedAt), before which undo works from the history.
 */
import { useEffect, useRef, useState } from "react";
import { CircleAlert, Info, X } from "lucide-react";
import { clientId } from "./api";
import { lobbyApi, modelId } from "./base";

type Described = {
  state: string;
  startedAt?: string;
  copy?: "fresh" | "resumed" | null;
  idleStopIn?: number;
  kept?: { stoppedAt: string; until: string | null };
};

const POLL_MS = 15000;
const time = (iso: string) =>
  new Date(iso).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
const NOTICE_KEY = "benchwrap.copyNotice"; // set by the lobby's join: the copy the start it caused begins from

/** the latest description (any caller's), for resumedAt: the History panel and the Undo button read it */
let last: { d: Described; at: number } | null = null;
const listeners = new Set<() => void>();

const describe = (): Promise<Described | null> =>
  fetch(`${lobbyApi}/models/${encodeURIComponent(modelId!)}`)
    .then((r) => (r.ok ? (r.json() as Promise<Described>) : null))
    .then((d) => {
      if (d) {
        last = { d, at: Date.now() };
        listeners.forEach((f) => f());
      }
      return d;
    })
    .catch(() => null);

const resumedOf = (d: Described | null | undefined) =>
  d?.state === "running" && d.copy === "resumed" && d.startedAt
    ? d.startedAt
    : null;

/**
 * When this instance was resumed from kept work (ISO time), or null (a fresh copy, no lobby). The resumed instance
 * is a new puppet process, so its per-user undo (the change feed) starts empty: what was done before this time is
 * undone from the history instead (backend gitundo.py), model changes only.
 */
export async function resumedAt(): Promise<string | null> {
  if (!modelId) return null;
  if (last && Date.now() - last.at < POLL_MS) return resumedOf(last.d);
  return resumedOf(await describe());
}

/** resumedAt() as state: kept current by the notice's polling. */
export function useResumedAt(): string | null {
  const [v, setV] = useState<string | null>(() => resumedOf(last?.d));
  useEffect(() => {
    if (!modelId) return;
    const f = () => setV(resumedOf(last?.d));
    listeners.add(f);
    void resumedAt().then(setV);
    return () => {
      listeners.delete(f);
    };
  }, []);
  return v;
}

/** What undo can do with the changes from before a resume (the instance's earlier puppet process). */
export const resumedHint = (iso: string) =>
  `Your changes from before ${time(iso)} (the instance was resumed) are undone from this history: model changes only ` +
  `(names, properties, elements), not diagram layout or notes, and only while nobody has changed the same elements since.`;

/** Remember (for the page that opens next) how a start that a join caused begins: resumed or fresh. */
export function noteCopy(copy: unknown, id: string | null = modelId) {
  if (copy !== "resumed" && copy !== "fresh") return;
  try {
    sessionStorage.setItem(NOTICE_KEY, `${id ?? ""}:${copy}`);
  } catch {
    /* private mode: no notice */
  }
}

const copyText = (copy: string) =>
  copy === "resumed"
    ? "Resumed where you left off: your earlier changes are still here."
    : "Started from a fresh copy of the original model.";

export function InstanceNotice({ down }: { down: string | null }) {
  const [d, setD] = useState<Described | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [left, setLeft] = useState<number | null>(null);
  const started = useRef<string | null | undefined>(undefined);
  useEffect(() => {
    if (!modelId) return;
    try {
      const n = sessionStorage.getItem(NOTICE_KEY);
      sessionStorage.removeItem(NOTICE_KEY);
      const [id, copy] = (n ?? "").split(":");
      if (copy && id === modelId) setNotice(copyText(copy));
    } catch {
      /* no storage */
    }
    let alive = true;
    const load = () =>
      !document.hidden && describe().then((x) => alive && x && setD(x));
    load();
    const t = window.setInterval(load, POLL_MS);
    document.addEventListener("visibilitychange", load);
    return () => {
      alive = false;
      window.clearInterval(t);
      document.removeEventListener("visibilitychange", load);
    };
  }, []);
  // a (re)start seen by this tab: say how it began
  useEffect(() => {
    if (!d) return;
    if (d.state !== "running") {
      if (started.current === undefined) started.current = null;
      return;
    }
    const s = d.startedAt ?? null;
    if (started.current !== undefined && started.current !== s && d.copy)
      setNotice(copyText(d.copy));
    started.current = s;
  }, [d]);
  // the warning counts down between polls
  useEffect(() => {
    if (d?.idleStopIn === undefined || d.state !== "running")
      return setLeft(null);
    const end = Date.now() + d.idleStopIn * 1000;
    setLeft(d.idleStopIn);
    const t = window.setInterval(
      () => setLeft(Math.max(0, Math.round((end - Date.now()) / 1000))),
      1000,
    );
    return () => window.clearInterval(t);
  }, [d]);
  const stillHere = () =>
    fetch(`${lobbyApi}/models/${encodeURIComponent(modelId!)}/keepalive`, {
      method: "POST",
      headers: { "X-Client-Id": clientId },
    })
      .then((r) => (r.ok ? r.json() : null))
      .then((x: Described | null) => x && setD(x))
      .catch(() => {});
  if (!modelId || down) return null;
  if (left !== null)
    return (
      <div className="instance-down" role="alert">
        <CircleAlert size={16} />
        <span>
          Nobody has been active here for a while: this model's instance stops
          in {left} s unless someone is. Your work is kept for a few hours.
        </span>
        <button className="primary" onClick={() => void stillHere()}>
          I'm still here
        </button>
      </div>
    );
  if (notice)
    return (
      <div className="instance-down" role="status">
        <Info size={16} />
        <span>{notice}</span>
        <button
          className="icon"
          title="Dismiss"
          onClick={() => setNotice(null)}
        >
          <X size={14} />
        </button>
      </div>
    );
  return null;
}

/** For the stopped banner: what a new start begins from. */
export function useKept(down: string | null): Described["kept"] | null {
  const [kept, setKept] = useState<Described["kept"] | null>(null);
  useEffect(() => {
    if (!down || !modelId) return;
    describe().then((x) => setKept(x?.kept ?? null));
  }, [down]);
  return kept;
}

export { time as keptTime };

const BUILD_CHECK_MS = 5 * 60000;
/** the bundle this page runs (Vite names it by its content: index-<hash>.js) */
const bundleOf = (html: string) => html.match(/assets\/index-[\w-]+\.js/)?.[0] ?? null;
const ownBundle = () =>
  bundleOf(document.querySelector<HTMLScriptElement>('script[type="module"][src*="assets/index-"]')?.src ?? "");

/**
 * While the instance is stopped: whether the lobby serves a newer build than this page runs (checked every 5 min).
 * A tab left open for days otherwise keeps old code, polls included (one opened before polls were parked sent 1,500
 * requests over five days). A hidden tab reloads by itself, since a stopped instance has nothing to lose; a visible one is told.
 */
export function useNewerBuild(down: string | null): boolean {
  const [newer, setNewer] = useState(false);
  useEffect(() => {
    const own = ownBundle();
    if (!down || !modelId || !own) return;
    const check = () =>
      fetch(location.pathname, { cache: "no-store" })
        .then((r) => (r.ok ? r.text() : ""))
        .then((html) => {
          const served = bundleOf(html);
          if (!served || served === own) return;
          if (document.hidden) location.reload();
          else setNewer(true);
        })
        .catch(() => {});
    const t = window.setInterval(check, BUILD_CHECK_MS);
    return () => window.clearInterval(t);
  }, [down]);
  return newer;
}
