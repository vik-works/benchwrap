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
from typing import Callable

QUIET_S = float(os.environ.get("HISTORY_QUIET_S", "1.5"))
COMMITTER = {"GIT_COMMITTER_NAME": "BenchWrap", "GIT_COMMITTER_EMAIL": "benchwrap@benchwrap.local"}


def slug(name: str) -> str:
    ascii_ = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()  # Müller -> Muller
    return re.sub(r"[^a-z0-9]+", ".", ascii_.lower()).strip(".") or "anonymous"


def ident(name: str) -> str:
    return f"{name} <{slug(name)}@puppet.local>"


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
                 broadcast: Callable[[dict], None]):
        self.dir = Path(model_dir)
        self.save = save
        self.diagram_name = diagram_name
        self.broadcast = broadcast
        self.inbox: asyncio.Queue = asyncio.Queue()
        self.seen: dict[int, dict] = {}  # seq -> entry, not yet committed
        self.committed_seq = 0  # claimed by a commit in progress (skip these entries)
        self.written_seq = 0  # actually in a git commit (what callers may wait for)
        self.enabled = (self.dir / ".git").is_dir()
        self.push_state: dict = {"remote": None}

    # ------------------------------------------------------------------ feed side

    def offer(self, entry: dict) -> None:
        if self.enabled and entry.get("type") == "change":
            self.seen[entry["seq"]] = entry
            self.inbox.put_nowait(entry)

    def reset(self) -> None:  # puppet restarted: its seq starts over
        self.seen.clear()
        self.committed_seq = 0
        self.written_seq = 0

    async def run(self) -> None:
        if not self.enabled:
            print(f"historian: {self.dir} is not a git working tree, history disabled")
            return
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

    async def commit(self, group: list[dict]) -> None:
        if not group:
            return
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
        if not self.enabled or not self._git("remote", "get-url", "origin").stdout.strip():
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
        for e in entries:
            details = sorted(e.get("details") or [], key=lambda d: d.get("id") != e.get("target"))  # edited element first
            facts = [describe(d) + f" [{d['id']}]" for d in details]
            if e.get("summary"):  # the puppet's own one-liner for gestures (drop, reconnect): what the person did
                facts.insert(0, e["summary"] + (f" [{e['target']}]" if e.get("target") else ""))
            if not facts:
                if e.get("route") == "/layout" and e.get("diagrams"):
                    facts = [f"Lay out diagram “{self.diagram_name(d) or d}” [{d}]" for d in e["diagrams"]]
                elif e.get("route") == "/createDiagram" and e.get("diagrams"):
                    facts = [f"Create diagram “{self.diagram_name(d) or d}” [{d}]" for d in e["diagrams"]]
                elif e.get("route") in ("/route", "/autoRoute") and e.get("diagrams"):
                    facts = [f"Route edges in diagram “{self.diagram_name(d) or d}” [{d}]" for d in e["diagrams"]]
                elif e.get("route") == "/pin" and e.get("diagrams"):
                    facts = [f"Pin / unpin elements in diagram “{self.diagram_name(d) or d}” [{d}]" for d in e["diagrams"]]
                elif e.get("route") == "/move" and e.get("diagrams"):
                    facts = [f"Move elements in diagram “{self.diagram_name(d) or d}” [{d}]" for d in e["diagrams"]]
                elif e.get("diagrams"):
                    facts = [f"Change diagram “{self.diagram_name(d) or d}” [{d}]" for d in e["diagrams"]]
                else:
                    facts = [f"{e.get('route')}: {len(e.get('objects') or {})} elements"]
            if (e.get("route") or "").startswith("/undo"):
                facts = ["Undo: " + f for f in facts]
            if (e.get("route") or "").startswith("/import"):
                facts = [f"Import from {e.get('branch') or 'branch'}: " + f for f in facts]
            who = "" if (e.get("user") or "anonymous") == author else f" ({e.get('user') or 'anonymous'})"
            lines.append(f"#{e['seq']} {e.get('route')}{who}")
            lines += [f"  - {f}" for f in facts]
            if e.get("route") == "/autoRoute" and len(entries) > 1:
                continue  # follows a gesture in the same commit: listed above, not worth the subject line
            if (e.get("route") or "").startswith("/import"):
                firsts.append(f"Import {len(facts)} changes from {e.get('branch') or 'a branch'}")
            else:
                firsts.append(facts[0].rsplit(" [", 1)[0])
        subject = firsts[0] if len(firsts) == 1 else f"{firsts[0]} (+{len(firsts) - 1} more)"
        others = sorted({e.get("user") or "anonymous" for e in entries} - {author})
        trailers = [f"Puppet-Seq: {entries[0]['seq']}..{entries[-1]['seq']}"]
        trailers += [f"Co-authored-by: {ident(o)}" for o in others]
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
        return commits
