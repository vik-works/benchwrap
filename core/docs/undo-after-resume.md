<!--
SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)

SPDX-License-Identifier: Apache-2.0
-->

# Undo after a resume

## Now

The lobby keeps a stopped instance's work (model copy and git history) and resumes it in a new puppet process
(`core/lobby/benchwrap_lobby/instances.py`, `copy: "resumed"`). Per-user undo works from the puppet's in-memory
change feed (`/undoMine`, the inverse of each recorded operation), and the new process starts with an empty feed. So
after a resume, Undo answers "nothing of yours to undo" for changes made before the stop.

What the app does about it: the lobby's model description (`GET /lobby/api/models/<id>`) says `copy: "resumed"` with
`startedAt`. `InstanceNotice.tsx` keeps the latest description (`resumedAt()`, `useResumedAt()`), and:

- the Undo button's tooltip and its refusal end with "History before HH:MM (the instance was resumed) can't be undone
  here.";
- the History panel shows the same line above the first commit older than the resume.

## A real fix: undo from git (assessed, not built)

The historian commits every operation group to the copy's git repository with the user as author, so the history
survives the resume. An `/api/undo` fallback could take back the user's latest historian commit when the feed has
nothing of theirs. Here is how that would go, and why it is not built yet.

**Which commit.** The newest commit whose author is the user, and only if it is HEAD, or if every commit after it
touches different elements. The commit body lists the element ids of its operations (`[id]` per line), and
`.puppet/journal.jsonl` holds each operation's exact record. Undo must never take back someone else's work. A commit
with a co-author (someone else's operation slipped into the same save) is refused.

**How to apply the reverse.** Do not `git revert` under the running session. The puppet holds the model in a Sirius
session, and changing its files on disk either gets overwritten by the next `/save` or needs a close and reopen of
the session. A reopen drops every user's feed and locks, and breaks the open diagrams of everyone connected. The
better way is the import route that is already there (`/api/import/preview` and `/merge`, multiplayer M5): a 3-way
compare in the puppet with *live* = the session, *incoming* = the semantic file at `C^`, and *ancestor* = the
semantic file at `C`. EMF Diff/Merge then shows exactly the inverse of `C` against the live model, with conflicts
where later changes touched the same features. Merging it is one operation through the queue, attributed to the
user, and the historian commits it ("Undo <subject of C>"). Only differences between ancestor and incoming are merged,
never the live-only ones.

**What is missing for that.**

1. The import compare works on the semantic file only. Layout (`.aird`: positions, notes, diagram filters) would not
   be undone, and diagram-only commits (layout, notes) could not be undone at all. Those would have to be refused.
2. A guard against merging live-only differences: `importMerge` with exactly the indices of the ancestor→incoming
   differences, and a refusal if any of them is a conflict.
3. The resumed undo is per commit, not per operation, so it is coarser than the feed's (a commit groups operations
   within the historian's quiet period).
4. An end-to-end test on a resumed instance (lobby + puppet + backend): change, stop, resume, undo from git, check
   the model, the next feed undo, and the history.

Until those are done, the hint above says honestly where undo stops.
