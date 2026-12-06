# SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
#
# SPDX-License-Identifier: Apache-2.0

"""Multiplayer M4: git as the historian.

The puppet's change feed delivers one entry per operation (who, what, old -> new). The historian groups consecutive
operations of the same person (a quiet period, or someone else's operation, closes a group), asks the puppet to save,
and commits the model's git working tree with that person as author and a readable message. Every operation is also
appended to `.puppet/journal.jsonl` in the repo, so git holds the coarse, readable history and the exact record.

Attribution is exact: the puppet's /save returns the feed seq at the moment of saving (read on its single UI thread),
so a commit knows precisely which operations its files contain. If another person's operation slipped in between,
it is listed in the same commit and that person becomes a co-author: nothing is misattributed.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import subprocess
import time
import unicodedata
from pathlib import Path
from typing import Any, Callable

QUIET_S = float(os.environ.get("HISTORY_QUIET_S", "1.5"))
COMMITTER = {"GIT_COMMITTER_NAME": "BenchWrap", "GIT_COMMITTER_EMAIL": "benchwrap@benchwrap.local"}


def slug(name: str) -> str:
    ascii_ = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()  # Müller -> Muller
    return re.sub(r"[^a-z0-9]+", ".", ascii_.lower()).strip(".") or "anonymous"


def ident(name: str) -> str:
    return f"{name} <{slug(name)}@puppet.local>"


def _owner(user: str | None) -> str:
    """Whose an operation is for undo: the user, the assistant's marker dropped (as the puppet decides it)."""
    u = user or ""
    return u[: -len(" (assistant)")] if u.endswith(" (assistant)") else u


def describe(d: dict) -> str:
    q = lambda v: "∅" if v in (None, "") else f"“{v}”"  # noqa: E731
    if d["op"] == "set":
        if d["feature"] == "name":
            return f"Rename {d['type']} {q(d['old'])} → {q(d['new'])}"
        return f"Set {d['feature']} of {d['type']} {q(d['name'])}: {q(d['old'])} → {q(d['new'])}"
    if d["op"] == "add":
        return f"Add {d['type']} {q(d['name'])} to {q(d['parentName'])}"
    if d["op"] == "remove":
        return f"Remove {d['type']} {q(d['name'])} from {q(d['parentName'])}"
    return d["op"]


class Historian:
    def __init__(self, model_dir: str, save: Callable[[], dict], diagram_name: Callable[[str], str | None],
                 broadcast: Callable[[dict], None], vocabulary: Callable[[], Any]):
        """vocabulary() -> the tool adapter: route_fact(route), is_undo / is_import / is_auxiliary(route)."""
        self.dir = Path(model_dir)
        self.vocabulary = vocabulary
        self.save = save
        self.diagram_name = diagram_name
        self.broadcast = broadcast
        self.inbox: asyncio.Queue = asyncio.Queue()
        self.seen: dict[int, dict] = {}  # seq -> entry, not yet committed
        self.committed_seq = 0  # claimed by a commit in progress (skip these entries)
        self.written_seq = 0  # actually in a git commit (what callers may wait for)
        self.enabled = (self.dir / ".git").is_dir()
        self.push_state: dict = {"remote": None}
        self.push_enabled = True  # off in a public sandbox (BENCHWRAP_PUBLIC): visitors' edits stay local
        # operations that belong together (a scenario built in one go): [owner, first seq, last seq or None, group id];
        # their entries carry "group" in the journal and the commit an Undo-Group trailer, so undo from the history
        # (gitundo.py) takes them back together even when they were committed in several commits
        self.groups: list[list] = []
        self._commit_lock = asyncio.Lock()

    # ------------------------------------------------------------------ groups

    def open_group(self, owner: str, first_seq: int) -> str:
        gid = f"g{int(time.time() * 1000):x}"
        self.groups.append([owner, first_seq, None, gid])
        del self.groups[:-20]
        return gid

    def close_group(self, gid: str, last_seq: int) -> None:
        for g in self.groups:
            if g[3] == gid:
                g[2] = last_seq

    def _group_of(self, entry: dict) -> str | None:
        owner = _owner(entry.get("user"))
        for o, lo, hi, gid in self.groups:
            if o == owner and entry["seq"] >= lo and (hi is None or entry["seq"] <= hi):
                return gid
        return None

    # ------------------------------------------------------------------ feed side

    def offer(self, entry: dict) -> None:
        if self.enabled and entry.get("type") == "change":
            gid = self._group_of(entry)
            if gid:
                entry = {**entry, "group": gid}
            self.seen[entry["seq"]] = entry
            self.inbox.put_nowait(entry)

    def reset(self) -> None:  # puppet restarted: its seq starts over
        self.seen.clear()
        self.groups.clear()
        self.committed_seq = 0
        self.written_seq = 0

    def retarget(self, model_dir: str | Path | None) -> None:
        """The session now works on a model in another working tree (an imported project), or in none (None):
        history follows it. Operations seen but not committed yet belonged to the previous model (it was saved
        before the switch); they are dropped, not committed into the new tree."""
        self.dir = Path(model_dir) if model_dir else Path(os.devnull)
        self.enabled = model_dir is not None and (self.dir / ".git").is_dir()
        self.seen.clear()
        self.groups.clear()
        if not self.enabled:
            print(f"historian: {self.dir} is not a git working tree, history disabled")

    async def run(self) -> None:
        if not self.enabled:  # until a switch to a model with a working tree (retarget): offer() queues nothing
            print(f"historian: {self.dir} is not a git working tree, history disabled")
        pending: list[dict] = []
        while True:
            try:
                e = await asyncio.wait_for(self.inbox.get(), timeout=QUIET_S if pending else None)
            except asyncio.TimeoutError:
                await self.commit(pending)
                pending = []
                continue
            if e["seq"] <= self.committed_seq:
                continue  # already in an earlier commit (it slipped into that save)
            if pending and e.get("user") != pending[-1].get("user"):
                await self.commit(pending)  # someone else's turn: close this person's group
                pending = [x for x in pending if x["seq"] > self.committed_seq]
                if e["seq"] <= self.committed_seq:
                    continue  # it slipped into that save: already committed (as co-author)
            pending.append(e)

    # ------------------------------------------------------------------ commit side

    async def exclusive(self, work: Callable[[], Any]) -> Any:
        """Commit every change seen so far, then run work() (in a thread) while no commit can start: a restore must
        not leave anyone's last edits uncommitted, and nothing may save while it has the model closed."""
        async with self._commit_lock:
            if self.enabled and self.seen:
                await self._commit([self.seen[k] for k in sorted(self.seen)])
            return await asyncio.to_thread(work)

    async def commit(self, group: list[dict]) -> None:
        if not group:
            return
        async with self._commit_lock:
            await self._commit(group)

    async def _commit(self, group: list[dict]) -> None:
        try:
            t0 = time.perf_counter()
            saved = await asyncio.to_thread(self.save)
            contains = saved["seq"]
            included = [self.seen.pop(s) for s in sorted(self.seen) if s <= contains]
            if not included:
                return
            self.committed_seq = max(self.committed_seq, contains)
            # the author is whoever did the first operation the files actually contain (not who opened the group)
            author = included[0].get("user") or "anonymous"
            result = await asyncio.to_thread(self._git_commit, author, included)
            self.written_seq = max(self.written_seq, contains)
            if result:
                self.broadcast({"type": "commit", **result, "ms": round((time.perf_counter() - t0) * 1000),
                                "saveMs": saved.get("ms")})
                await self.push()
        except Exception as ex:  # never let history break the live session
            print("historian: commit failed:", ex)
            self.broadcast({"type": "commit-error", "error": str(ex)})

    async def push(self) -> None:
        """Push to `origin` after each commit (if there is one). Failures are reported, never fatal: the next commit
        retries, and the live session never waits for the remote."""
        if not self.enabled or not self.push_enabled or not self._git("remote", "get-url", "origin").stdout.strip():
            return
        t0 = time.perf_counter()
        r = await asyncio.to_thread(self._git, "push", "-q", "origin", "HEAD")
        self.push_state = {**self.remote_status(), "ok": r.returncode == 0, "error": r.stderr.strip() or None,
                           "ms": round((time.perf_counter() - t0) * 1000)}
        self.broadcast({"type": "push", **self.push_state})

    def remote_status(self) -> dict:
        url = self._git("remote", "get-url", "origin").stdout.strip() or None
        branch = self._git("rev-parse", "--abbrev-ref", "HEAD").stdout.strip()
        if not url:
            return {"remote": None, "branch": branch}
        counts = self._git("rev-list", "--left-right", "--count", f"origin/{branch}...HEAD").stdout.split()
        behind, ahead = (int(counts[0]), int(counts[1])) if len(counts) == 2 else (None, None)
        return {"remote": url, "branch": branch, "ahead": ahead, "behind": behind}

    def _git(self, *args: str, env: dict | None = None) -> subprocess.CompletedProcess:
        return subprocess.run(["git", "-C", str(self.dir), *args], capture_output=True, text=True,
                              env={**os.environ, **(env or {})})

    def _message(self, author: str, entries: list[dict]) -> tuple[str, str]:
        lines: list[str] = []
        firsts: list[str] = []
        v = self.vocabulary()
        for e in entries:
            details = sorted(e.get("details") or [], key=lambda d: d.get("id") != e.get("target"))  # edited element first
            facts = [describe(d) + f" [{d['id']}]" for d in details]
            if e.get("summary"):  # the puppet's own one-liner for gestures (drop, reconnect): what the person did
                facts.insert(0, e["summary"] + (f" [{e['target']}]" if e.get("target") else ""))
            if not facts:
                # notation-only changes: worded per route by the tool's adapter ("Lay out diagram", "Move elements …")
                what = v.route_fact(e.get("route")) or "Change diagram"
                if e.get("diagrams"):
                    facts = [f"{what} “{self.diagram_name(d) or d}” [{d}]" for d in e["diagrams"]]
                else:
                    facts = [f"{e.get('route')}: {len(e.get('objects') or {})} elements"]
            if v.is_undo(e.get("route")):
                facts = ["Undo: " + f for f in facts]
            if v.is_import(e.get("route")):
                facts = [f"Import from {e.get('branch') or 'branch'}: " + f for f in facts]
            who = "" if (e.get("user") or "anonymous") == author else f" ({e.get('user') or 'anonymous'})"
            lines.append(f"#{e['seq']} {e.get('route')}{who}")
            lines += [f"  - {f}" for f in facts]
            if v.is_auxiliary(e.get("route")) and len(entries) > 1:
                continue  # follows a gesture in the same commit: listed above, not worth the subject line
            if v.is_import(e.get("route")):
                firsts.append(f"Import {len(facts)} changes from {e.get('branch') or 'a branch'}")
            else:
                firsts.append(facts[0].rsplit(" [", 1)[0])
        subject = firsts[0] if len(firsts) == 1 else f"{firsts[0]} (+{len(firsts) - 1} more)"
        others = sorted({e.get("user") or "anonymous" for e in entries} - {author})
        trailers = [f"Puppet-Seq: {entries[0]['seq']}..{entries[-1]['seq']}"]
        trailers += [f"Co-authored-by: {ident(o)}" for o in others]
        trailers += [f"Reverts: {h}" for e in entries for h in e.get("reverts") or []]  # undo from the history
        trailers += [f"Undo-Group: {g}" for g in dict.fromkeys(e["group"] for e in entries if e.get("group"))]
        return subject, "\n".join(lines) + "\n\n" + "\n".join(trailers)

    def _git_commit(self, author: str, entries: list[dict]) -> dict | None:
        journal = self.dir / ".puppet" / "journal.jsonl"
        journal.parent.mkdir(exist_ok=True)
        with journal.open("a", encoding="utf-8") as f:
            for e in entries:
                f.write(json.dumps({k: v for k, v in e.items() if k not in ("type", "treeParents")},
                                   ensure_ascii=False) + "\n")
        self._git("add", "-A")
        if self._git("diff", "--cached", "--quiet").returncode == 0:
            return None
        subject, body = self._message(author, entries)
        r = self._git("commit", "-q", "--author", ident(author), "-m", subject, "-m", body, env=COMMITTER)
        if r.returncode != 0:
            raise RuntimeError(r.stderr.strip())
        h = self._git("rev-parse", "HEAD").stdout.strip()
        stat = self._git("show", "--stat", "--format=", "HEAD").stdout.strip().splitlines()
        return {"hash": h, "author": author, "subject": subject, "seqs": [e["seq"] for e in entries],
                "stat": stat[-1].strip() if stat else ""}

    # ------------------------------------------------------------------ versions: tags and restore

    def tags(self) -> dict[str, list[dict]]:
        """commit hash -> its tags [{name, by, time}] (annotated tags point at a tag object: *objectname is the commit)"""
        out = self._git("for-each-ref", "refs/tags", "--sort=creatordate",
                        "--format=%(refname:short)%1f%(objectname)%1f%(*objectname)%1f%(taggername)%1f%(creatordate:unix)")
        tags: dict[str, list[dict]] = {}
        for line in out.stdout.splitlines():
            parts = line.split("\x1f")
            if len(parts) != 5:
                continue
            name, obj, target, by, at = parts
            tags.setdefault(target or obj, []).append({"name": name, "by": by or None, "time": int(at or 0)})
        return tags

    def versions(self) -> list[dict]:
        """The named versions on this line of history, newest first: [{name, hash, subject, time, by}]."""
        out = []
        for h, ts in self.tags().items():
            if self._git("merge-base", "--is-ancestor", h, "HEAD").returncode != 0:
                continue
            subj, _, at = self._git("log", "-1", "--format=%s%x1f%at", h).stdout.strip().partition("\x1f")
            # current: the model's files are this version's (also right after restoring it, a commit later)
            same = self._git("diff", "--quiet", h, "HEAD", "--", ".", ":(exclude).puppet").returncode == 0
            out += [{"name": t["name"], "hash": h, "subject": subj, "time": int(at or 0), "by": t["by"], "current": same}
                    for t in ts]
        return sorted(out, key=lambda v: -v["time"])

    def resolve(self, rev: str) -> str | None:
        """A commit of this history (hash, abbreviation or tag) -> its full hash; None if it is none of ours."""
        if not rev or rev.startswith("-") or not re.fullmatch(r"[\w./-]{1,80}", rev):
            return None
        r = self._git("rev-parse", "--verify", "--quiet", f"{rev}^{{commit}}")
        h = r.stdout.strip()
        if r.returncode != 0 or not h:
            return None
        # on the current line of history only (not some branch the remote brought along)
        return h if self._git("merge-base", "--is-ancestor", h, "HEAD").returncode == 0 else None

    def tag(self, name: str, rev: str, user: str) -> dict:
        h = self.resolve(rev)
        if not h:
            raise ValueError("no such version in this history")
        if self._git("rev-parse", "--verify", "--quiet", f"refs/tags/{name}").returncode == 0:
            raise ValueError(f"there is already a version named {name!r}")
        who = ident(user)
        env = {"GIT_COMMITTER_NAME": who.split(" <")[0], "GIT_COMMITTER_EMAIL": who.split("<")[1].rstrip(">")}
        r = self._git("tag", "-a", name, h, "-m", f"{name} (named by {user})", env=env)
        if r.returncode != 0:
            raise ValueError(r.stderr.strip() or "git tag failed")
        return {"name": name, "hash": h, "by": user}

    def restore_files(self, h: str, user: str) -> dict | None:
        """The model files as they were at commit h, committed by `user` as a new commit (history is kept: a restore is
        undone by restoring the version before it). The journal (.puppet) stays: it is the record, not the model.
        Call with the model closed in the puppet."""
        subj = self._git("log", "-1", "--format=%s", h).stdout.strip()
        tags = [t["name"] for t in self.tags().get(h, [])]
        label = tags[0] if tags else h[:7]
        r = self._git("restore", f"--source={h}", "--staged", "--worktree", "--", ".", ":(exclude).puppet")
        if r.returncode != 0:
            raise RuntimeError(r.stderr.strip() or "git restore failed")
        self._git("add", "-A")
        if self._git("diff", "--cached", "--quiet").returncode == 0:
            return None  # already that version
        if subj.startswith("Restore the version"):
            subj = ""  # a restore of a restore: its subject says nothing about the content
        short = subj if len(subj) <= 60 else subj[:59] + "…"
        subject = f"Restore the version {label}" + (f" ({short})" if short else "")
        body = f"The model files as of {h}.\n\nRestores: {h}"
        r = self._git("commit", "-q", "--author", ident(user), "-m", subject, "-m", body, env=COMMITTER)
        if r.returncode != 0:
            raise RuntimeError(r.stderr.strip())
        new = self._git("rev-parse", "HEAD").stdout.strip()
        stat = self._git("show", "--stat", "--format=", "HEAD").stdout.strip().splitlines()
        return {"hash": new, "author": user, "subject": subject, "version": h, "label": label,
                "stat": stat[-1].strip() if stat else ""}

    def log(self, limit: int = 100) -> list[dict]:
        if not self.enabled:
            return []
        fmt = "%H%x1f%an%x1f%at%x1f%s%x1f%b%x1e"
        out = self._git("log", f"-n{limit}", f"--format={fmt}", "--shortstat").stdout
        commits = []
        for chunk in out.split("\x1e"):
            chunk = chunk.strip("\n")
            if not chunk.strip():
                continue
            # --shortstat of the previous record precedes the next one's fields
            m = re.match(r"^(?:\s*(\d+ files? changed[^\n]*)\n+)?(.*)$", chunk, re.S)
            stat, rec = (m.group(1), m.group(2)) if m else (None, chunk)
            if commits and stat:
                commits[-1]["stat"] = stat.strip()
            parts = rec.split("\x1f")
            if len(parts) < 5:
                continue
            h, an, at, subj, body = parts
            commits.append({"hash": h, "author": an, "time": int(at), "subject": subj, "body": body.strip()})
        last = out.rsplit("\x1e", 1)[-1].strip()
        if commits and last:
            commits[-1]["stat"] = last
        tags = self.tags()
        for c in commits:
            if c["hash"] in tags:
                c["tags"] = tags[c["hash"]]
        return commits
