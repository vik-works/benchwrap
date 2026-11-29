<!--
SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)

SPDX-License-Identifier: Apache-2.0
-->

# Undo after a resume

The lobby keeps a stopped instance's work (model copy and git history) and resumes it in a new puppet process
(`core/lobby/benchwrap_lobby/instances.py`, `copy: "resumed"`). Per-user undo works from the puppet's in-memory
change feed (`/undoMine`, the inverse of each recorded operation), and the new process starts with an empty feed.
Changes from before the stop are therefore undone **from the git history** instead: model changes only, one
historian commit per click, refused whenever it would not apply cleanly.

## How it goes

`POST /api/undo` (backend `main.py`) asks the feed first, exactly as before (a scenario group, or the latest
operation). Only when the feed has nothing of the user's (`undone: false` without a `seq`) does
`undo_from_history` take over:

1. **Which commit** (`benchwrap/gitundo.py`, pure logic). The history along the first-parent line (last 400
   commits) with the journal lines each commit appended (`.puppet/journal.jsonl`: per operation who, route, the
   semantic objects and diagrams it touched, `undoes` for a feed undo, `reverts` for an undo from here), followed by
   the live feed's operations that are not in a commit yet (matched by seq *and* time: seqs start again with every
   puppet process). The user's newest commit (author, "(assistant)" dropped) is taken unless it has nothing left to
   undo: undone already (by the feed before the stop, or from here), an undo itself, only follow-ups, or no change to
   the semantic file. Undos are matched to what they undid by the nearest earlier operation with that seq (same
   process) or by commit hash.
2. **Is it safe** (also gitundo.py). Refused, with the reason as the answer and no older commit tried, when the
   commit
   - touched any semantic object that a later operation touched too, saved or not ("changed since by Bob (at
     14:05)", "… (not saved yet)"); a later change that was undone again, or the undo of part of this commit, does
     not count;
   - changed a diagram as well as the model (created in a diagram, deleted with its views): layout is not restored;
   - holds someone else's operation (a co-authored save), or also undid an earlier change in the same save;
   - changed other files than the semantic file, the `.aird` and the journal (fragments, images);
   - belongs to a group whose commits are not consecutive (see groups below).
3. **Apply the inverse through the live session** (puppet `POST /undoCommit`, `RevertOps.java`). The backend writes
   the semantic file before (`C^`) and after (`C`) the commit into the import directory, and the puppet runs a 3-way
   comparison with Capella's own diff/merge policies: target = the live model, reference = before, ancestor =
   after. The differences coming from the reference side are exactly the inverse of `C`; differences made since
   (by anyone) are never touched. The puppet refuses, leaving the model as it is, when
   - the feed moved since the backend's checks (`expectSeq`; the check and the merge run on the single UI thread);
   - any of the inverse's differences conflicts with the live model;
   - merging it requires or implies a difference outside the inverse (e.g. bringing back an element someone deleted
     since);
   - an element the inverse deletes (one the commit created) is still used from outside it: a diagram showing it,
     a diagram on it, any reference the inverse does not take away itself. All loaded resources are scanned,
     `.aird` included: a drag into a diagram records only the diagram in the feed, not the element;
   - the merge reports a difference outside the inverse after all (thrown inside the transaction: rolled back).

   Otherwise the merge is one operation through the queue: route `/undoCommit`, attributed to the user, feed entry
   with `reverts: [hashes]` and the original subject as its summary. The historian commits it ("Undo: <subject>",
   trailer `Reverts: <hash>`); the backend waits for that commit before it answers, so the next click reads it.
   Because the route starts with `/undo`, the feed never offers it for undo itself (no redo, as with feed undos).

**Diagram-only commits** (layout, notes, filters: no semantic object touched) are not undone and do not stop undo:
they are passed over, listed as `skipped` ("diagram layout and notes from before the resume can't be undone"), and
the next model change is undone. This is safe because the two are independent: the older model change is checked
against the later diagram change like against any other (a diagram showing an element it created refuses), and a
diagram commit is never taken back. A commit that changed the model *and* a diagram stops undo instead (latest
first: undo never jumps over a model change).

**Groups.** A scenario built in one go (`build_scenario`, also when the assistant builds it) is one undo group in
the feed. The historian now tags its operations with a group id (`historian.open_group` / `close_group`, the
journal's `group`, trailer `Undo-Group: <id>`), and undo from the history treats all commits of a group as one unit
(before = first commit's parent, after = last commit), provided they are consecutive. Today every scenario build also
creates its sequence diagram, so a group from before a resume is refused for its diagram; the marker is in place
for when new diagrams can be taken back (below). An assistant plan is not grouped: its commits are undone one by one.

**One click = one commit, not always one operation.** The historian commits a person's operations together while
they come within its quiet period (1.5 s): a commit can hold several quick operations of the same user, and undo
from the history takes them back together. A commit with an operation of someone else in it is refused.

## What the app says

- Undo answers `how: "history"` with `subject` and `skipped`; the toast says "undid “<subject>” (from the history)",
  and names skipped diagram commits.
- A refusal names the commit and the reason: "Rename LogicalComponent “Seat TV” → “Seat TV (Ann)”: changed since by
  Bob (not saved yet)"; when only diagram commits are left: "none of your earlier changes can be undone from the
  history", with the skipped list.
- The Undo tooltip and the History panel's divider above the first commit older than the resume say: "Your changes
  from before HH:MM (the instance was resumed) are undone from this history: model changes only (names, properties,
  elements), not diagram layout or notes, and only while nobody has changed the same elements since."

## Checked end to end

On a throwaway stack (fresh IFE copy, `capella-puppet:undo-resume`, backend in public mode), each resume a new
container and a new backend on the same copy:

- Ann renamed a component, created a Logical Component in the tree, added a note, ran the ELK layout; resume; undo
  ×3: the creation was undone (layout and note reported as skipped), then the rename, then "none of your earlier
  changes can be undone from the history". The semantic file was identical to the start (`git diff`), and the
  `.aird` differed from the start by exactly the note and the layout.
- A rename from the session before that one (an older image) was undone too: the journal of any historian works.
- Ann renamed "Seat TV" and created a component; resume; Bob dragged the new component into a diagram: Ann's undo
  was refused ("“LC 5” is in diagram “[LAB] IFE System - All Components, CEs”"). Bob undid his drop (feed): Ann's
  undo removed the component. Bob renamed "Seat TV": refused "changed since by Bob (not saved yet)", then "(at
  22:17)"; Bob undid his rename: Ann's undo went through. The semantic file was identical to before Ann's changes.
- `/undoCommit` called directly with the live model changed in the same place: refused as a conflict; with a stale
  `expectSeq`: "the model changed meanwhile". The model was unchanged both times.
- In the same session the feed's undo still comes first (`how: stack`); the history only after it.

Diagram labels (the name shown on a node, kept in the `.aird`) follow the model when the diagram is next refreshed
(opening or rendering it), as with the feed's undo; the `.aird` then differs only by Sirius' `changeId`.

## Not covered

- **Diagram layout and diagram content** from before a resume: positions, notes, filters, views created or deleted
  with an element. These would need a 3-way merge of the `.aird` (GMF notation and Sirius diagram elements); the
  import compare is semantic only. Next step with the most value: **diagrams created within the undone commit(s)**
  (e.g. a scenario build, "create diagram"): delete those representations in the same transaction before the
  semantic merge (they did not exist at `C^`, which the backend can check in `git show C^:<aird>`); this would make
  scenario groups undoable after a resume.
- A commit that mixes an undo of an earlier change with new changes (an undo and a new change within 1.5 s).
- Commits beyond the last 400, fragments (`.capellafragment`), and imported branches (off the first-parent line).
- The touched-elements check is per element, not per feature: Bob renaming an element refuses undoing Ann's change
  of its description, and adding a sibling to a package refuses undoing a creation in that package.
