# SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
#
# SPDX-License-Identifier: Apache-2.0

"""Undo from the history: a user's own changes that the puppet's change feed no longer knows (made before the
puppet process started, e.g. on an instance the lobby resumed), taken back one historian commit at a time.

This module decides *which* commit and *whether* it is safe; the inverse is applied by the puppet (`/undoCommit`, a
3-way merge through the live session, refused on any conflict), never by git. Inputs are the git history (each
historian commit with the journal lines it appended, `.puppet/journal.jsonl`) and the live change feed (operations of
this session, saved or not). Per operation: who, route, the semantic objects and the diagrams it touched, and
whether it was an undo (`undoes`: a feed seq of the same session; `reverts`: commit hashes, an undo from here).

The newest commit of the user is taken, latest first, unless it is

- nothing to undo any more: undone already (by the feed's undo before the stop, or from here), an undo itself, or no
  change to the model file: skipped;
- diagram-only (layout, notes, filters: no semantic object touched): skipped, and reported as not undoable (diagram
  state is not restored from the history; the semantic changes before it are independent of it);

and it is refused (the reason is the answer; older commits are not tried) when

- it changed a diagram as well as the model (created in a diagram, deleted with its views): layout is not restored;
- it holds someone else's operation (a co-authored save), or mixes an undo of an earlier change with new changes;
- it changed files other than the semantic model, the diagrams' file and the journal;
- anything it touched was changed afterwards by anyone (a later commit or a live, not yet saved change), except
  changes that were undone again;
- it belongs to a group (a scenario built in one go: `group` in the journal) whose commits are not consecutive.
"""

from __future__ import annotations

import json
import time
import urllib.parse
from dataclasses import dataclass, field
from typing import Any, Callable

JOURNAL = ".puppet/journal.jsonl"
LIMIT = 400  # commits looked at: older ones are out of reach


def owner(user: str | None) -> str:
    """Whose an operation is for undo: the user, the assistant's marker dropped (as the puppet decides it)."""
    u = urllib.parse.unquote(user or "")
    return u[: -len(" (assistant)")] if u.endswith(" (assistant)") else u


@dataclass
class Op:
    seq: int
    time: Any
    user: str
    route: str
    objects: set[str]
    diagrams: set[str]
    undoes: int | None = None
    reverts: list[str] = field(default_factory=list)
    group: str | None = None
    commit: str | None = None  # None: live, not saved yet
    undone: bool = False
    target: int | None = None  # for an undo: index of the operation it undid

    @property
    def is_undo(self) -> bool:
        return self.undoes is not None or bool(self.reverts) or self.route.startswith("/undo")


@dataclass
class Commit:
    hash: str
    author: str
    time: int
    subject: str
    files: list[str]
    ops: list[int] = field(default_factory=list)  # indices into the op list


def _op(e: dict, commit: str | None) -> Op:
    undoes = e.get("undoes")
    return Op(seq=int(e.get("seq") or 0), time=e.get("time"), user=owner(e.get("user")), route=e.get("route") or "",
              objects=set(e.get("objects") or {}), diagrams=set(e.get("diagrams") or []),
              undoes=int(undoes) if isinstance(undoes, (int, float)) else None,
              reverts=[str(h) for h in e.get("reverts") or []], group=e.get("group"), commit=commit)


# ---------------------------------------------------------------------------------------------- reading the history

def read_history(git: Callable[..., str], limit: int = LIMIT) -> list[tuple[Commit, list[dict]]]:
    """(commit, its journal entries) oldest first, along the first-parent line (an import's branch is not ours), back
    to the latest restore of a version (main.py /api/restore): what came before it is not the model any more, so undo
    from the history never reaches past it."""
    out = git("-c", "core.quotePath=false", "log", "--first-parent", f"-n{limit}",
              "--format=%x1e%H%x1f%an%x1f%at%x1f%s%x1f%(trailers:key=Restores,valueonly,separator=%x2c)", "--name-only")
    commits: dict[str, Commit] = {}
    order: list[str] = []
    for chunk in out.split("\x1e"):
        if not chunk.strip():
            continue
        head, _, rest = chunk.partition("\n")
        parts = head.split("\x1f")
        if len(parts) < 4:
            continue
        if len(parts) > 4 and parts[4].strip():
            break  # a restore (newest first): it and everything older are out of reach
        c = Commit(parts[0], parts[1], int(parts[2] or 0), parts[3], [f for f in rest.splitlines() if f.strip()])
        commits[c.hash] = c
        order.append(c.hash)
    journal: dict[str, list[dict]] = {h: [] for h in order}
    patch = git("log", "--first-parent", f"-n{limit}", "--format=%x1e%H", "-p", "--unified=0", "--no-color",
                "--", JOURNAL)
    for chunk in patch.split("\x1e"):
        if not chunk.strip():
            continue
        h, _, rest = chunk.partition("\n")
        h = h.strip()
        if h not in journal:
            continue
        for line in rest.splitlines():
            if line.startswith("+") and not line.startswith("+++"):
                try:
                    e = json.loads(line[1:])
                except ValueError:
                    continue
                if isinstance(e, dict) and "seq" in e:
                    journal[h].append(e)
    return [(commits[h], journal[h]) for h in reversed(order)]


# ---------------------------------------------------------------------------------------------- deciding

@dataclass
class Plan:
    commits: list[Commit]  # oldest first: the inverse is before = commits[0]^, after = commits[-1]
    subject: str
    skipped: list[dict]

    @property
    def before(self) -> str:
        return self.commits[0].hash + "^"

    @property
    def after(self) -> str:
        return self.commits[-1].hash


@dataclass
class Refusal:
    reason: str
    commit: Commit | None
    skipped: list[dict]


def _when(t: Any) -> str:
    try:
        return time.strftime("%H:%M", time.localtime(float(t) / (1000 if float(t) > 1e11 else 1)))
    except (TypeError, ValueError):
        return ""


def build_ops(history: list[tuple[Commit, list[dict]]], live: list[dict]) -> tuple[list[Op], list[Commit]]:
    """All operations in order: the saved ones commit by commit, then the live ones not in any commit yet. Undos are
    resolved (`undone`, `target`)."""
    ops: list[Op] = []
    commits: list[Commit] = []
    saved: set[tuple] = set()
    for c, entries in history:
        for e in sorted(entries, key=lambda e: int(e.get("seq") or 0)):
            c.ops.append(len(ops))
            ops.append(_op(e, c.hash))
            saved.add((int(e.get("seq") or 0), e.get("time")))
        commits.append(c)
    for e in sorted(live, key=lambda e: int(e.get("seq") or 0)):
        if (int(e.get("seq") or 0), e.get("time")) not in saved:
            ops.append(_op(e, None))
    by_commit = {c.hash: c for c in commits}
    for i, o in enumerate(ops):
        if o.undoes is not None:
            # seqs start again with each puppet process: the nearest earlier operation with that seq is the one
            for j in range(i - 1, -1, -1):
                if ops[j].seq == o.undoes:
                    ops[j].undone = True
                    o.target = j
                    break
        for h in o.reverts:
            for j in by_commit[h].ops if h in by_commit else []:
                ops[j].undone = True
                if o.target is None or j < o.target:
                    o.target = j
    return ops, commits


def plan(me: str, history: list[tuple[Commit, list[dict]]], live: list[dict], semantic: str,
         is_auxiliary: Callable[[str], bool] = lambda r: r == "/autoRoute",
         diagram_name: Callable[[str], str | None] = lambda uid: None) -> Plan | Refusal | None:
    """The commit(s) to undo for `me` (an owner name), a refusal, or None (nothing of theirs in the history)."""
    me = owner(me)
    ops, commits = build_ops(history, live)
    reverted = {h for o in ops for h in o.reverts}
    skipped: list[dict] = []
    pos = {c.hash: i for i, c in enumerate(commits)}

    def active(c: Commit) -> list[int]:
        return [j for j in c.ops if not ops[j].is_undo and not ops[j].undone and not is_auxiliary(ops[j].route)]

    def check(c: Commit) -> str | None:
        """Why this one commit cannot be undone from the history (None: it can, as far as it alone goes)."""
        mine = active(c)
        names = sorted({ops[j].user or "anonymous" for j in mine if ops[j].user != me})
        if names:
            return f"the same save holds a change by {', '.join(names)}"
        if any(ops[j].is_undo and (ops[j].target is None or ops[j].commit != ops[ops[j].target].commit)
               for j in c.ops):
            return "the same save also undid an earlier change: it can't be taken back from the history"
        drawn = sorted({d for j in mine for d in ops[j].diagrams})
        if drawn:
            what = ", ".join(f"“{diagram_name(d) or d}”" for d in drawn[:3])
            return (f"it also changed diagram {what}: diagram layout is not restored after a resume, so only "
                    "changes to the model alone can be undone")
        other = [f for f in c.files if f not in (semantic, JOURNAL) and not f.endswith(".aird")]
        if other:
            return f"it changed {', '.join(other[:3])}, which undo can't restore"
        return None

    for c in reversed(commits):
        if owner(c.author) != me or not c.ops or c.hash in reverted:
            continue
        mine = active(c)
        if not mine:
            continue  # undone already, an undo itself, or only follow-ups
        if all(not ops[j].objects for j in mine):  # diagram only: layout, notes, filters
            skipped.append({"commit": c.hash, "subject": c.subject,
                            "reason": "diagram layout and notes from before the resume can't be undone"})
            continue
        if semantic not in c.files:
            skipped.append({"commit": c.hash, "subject": c.subject, "reason": "it changed nothing in the model file"})
            continue
        unit = [c]
        gids = {ops[j].group for j in c.ops if ops[j].group}
        if gids:
            members = [k for k in commits if any(ops[j].group in gids for j in k.ops)]
            idx = sorted(pos[k.hash] for k in members)
            if idx != list(range(idx[0], idx[-1] + 1)):
                return Refusal("others saved changes in the middle of this group of changes, so it can't be taken "
                               "back as one from the history", c, skipped)
            unit = [commits[i] for i in idx]
        for k in unit:
            why = check(k)
            if why:
                return Refusal(why, c, skipped)
        in_unit = {j for k in unit for j in k.ops}
        last = max(in_unit)
        touched = {x for j in in_unit for x in ops[j].objects}
        for j in range(last + 1, len(ops)):
            o = ops[j]
            if o.undone:
                continue  # undone again later: it and its undo cancel out
            if o.is_undo and o.target is not None and (o.target > last or o.target in in_unit):
                continue  # the undo of a later change, or of part of this one
            hit = touched & o.objects
            if hit:
                who = o.user or "someone"
                saved = "not saved yet" if o.commit is None else f"at {_when(o.time)}"
                return Refusal(f"changed since by {who} ({saved})", c, skipped)
        subject = unit[-1].subject if len(unit) == 1 else f"{unit[0].subject} (+{len(unit) - 1} more saves)"
        return Plan(unit, subject, skipped)
    if skipped:
        return Refusal("none of your earlier changes can be undone from the history", None, skipped)
    return None
