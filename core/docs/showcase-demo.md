<!--
SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)

SPDX-License-Identifier: Apache-2.0
-->

# Showcase demo: "Stream Video from a Cloud Provider", step by step with the assistant

A live demo of the modelling assistant as a guided workflow on the In-Flight Entertainment (IFE) sample. The story:
an airline retrofits its aircraft with a Starlink satellite link, and passengers stream films and series from a
cloud provider (Prime / Netflix style). The assistant builds the System Analysis for it in eight steps, and the
presenter (the human in the loop) approves each one:

| # | Step         | What the assistant proposes                                                                     |
|---|--------------|-------------------------------------------------------------------------------------------------|
| 1 | Capability   | the capability "Stream Video from a Cloud Provider" in the System Analysis capabilities package |
| 2 | Actors       | Passenger (existing) and two new actors, Cloud Streaming Provider and Satellite Link Provider, involved in it |
| 3 | Functions    | six system functions, each allocated to an actor or to IFE System, involved in the capability    |
| 4 | Exchanges    | six named functional exchanges between them (title selection, content request, video stream, ...) |
| 5 | Modes        | a state machine Connected / Degraded / Offline with triggers; the capability available while connected or degraded |
| 6 | Sunny day    | a scenario (as scenario text, built with Capella's own sequence tools): select a title, stream, watch |
| 7 | Rainy day    | a scenario with an ALT fragment: the satellite link is lost, the passenger falls back to onboard content |
| 8 | Architecture | a System Architecture Blank diagram with the actors, the system and the functions, laid out by ELK |

Every step is an ordinary plan: nothing changes until you approve it, every change is attributed to you (marked as
the assistant's), checked against the model after applying, and undoable (a scenario in one undo). The **dossier**
(what was decided so far: capability, actors, functions with their allocation, exchanges, modes, scenarios,
diagrams, the questions asked and your answers) travels with every later step, so the assistant does not search for
what it made before.

## Before the demo

- A stack on a **fresh copy** of the IFE sample, never a live one (the demo changes the model):
  `IMAGE=capella-puppet:<tag> tools/capella/scripts/fresh.sh <name> <port> workbench`, a backend on its own port with
  the assistant enabled (see `core/app/backend/benchwrap.env.example`; thinking in the plan phase is the recommended
  setting), and the web UI pointing at that backend.
- Dry run: `tools/capella/scripts/showcase_agentic.py http://localhost:<backend port>` plays the whole workflow with
  scripted answers and writes the diagrams as SVG; then start a fresh copy again for the audience.
- Each step takes about 10-60 s (the capability with its revision and the sunny-day scenario are the longest; applying
  a scenario takes another 10-15 s). Have something to say while it thinks (see the talking points).

A scripted dry run on a fresh copy (2026-11-23, thinking in the plan phase) went through all eight steps in 3 min 46 s,
each one applied and verified:

| Step         | Time  | Rounds | What the human did                                   | Result                                  |
|--------------|-------|--------|------------------------------------------------------|-----------------------------------------|
| Capability   | 58 s  | 2      | rejected the first plan: "also give it a description" | 2 steps (create, description)           |
| Actors       | 14 s  | 1      | approved                                             | 5 steps (2 actors created, 3 involved)  |
| Functions    | 28 s  | 1      | approved                                             | 18 steps                                |
| Exchanges    | 14 s  | 1      | approved                                             | 6 exchanges                             |
| Modes        | 15 s  | 1      | approved                                             | 12 steps (machine, initial, 3 modes, 5 transitions, 2 available-in) |
| Sunny day    | 53 s  | 1      | approved                                             | scenario, 17 changes, round trip identical |
| Rainy day    | 30 s  | 1      | approved                                             | scenario with ALT, 22 changes, identical |
| Architecture | 13 s  | 1      | approved                                             | SAB with 3 actors, the system, 6 functions, 6 exchanges, ELK layout |

The assistant asked no questions in that run (the briefs are complete); with a vaguer change it asks, and the answer
goes into the dossier.

## The demo, click by click

1. Open the **Assistant** (desktop: the side panel's "Assistant" tab; phone: "Assistant" in the bottom bar).
2. Click **showcase** in the assistant's header. The workflow panel appears: the eight steps as chips, the dossier
   (empty), and the first step's brief.
3. Click **Start "Capability"**. The assistant reads the model and proposes a plan (one create step).
   - Show the **change X** loop once: click **Reject…** and type *"Also give the capability a description: passengers
     stream on-demand films and series from a cloud provider over the satellite link."* The revised plan has a second
     step that sets the description.
   - Click **Approve and apply**. The steps get check marks, then "Verified".
4. The **checkpoint** appears: *Go on: Actors*, *Change…*, *Stop*. Open the dossier: the capability with its id.
   Click **Go on**, then **Start "Actors"**.
5. Actors: the plan involves the existing Passenger and creates and involves the two providers. If the assistant asks
   where to put the new actors, answer in the input box: *"In the System Analysis Structure package."* (Your answer is
   recorded in the dossier as a decision.) Approve.
6. Functions: about 18 steps (six creates, six allocations, six involvements). Point out the `$ref`s: steps refer to
   elements earlier steps create. Approve; click a function in the dossier to select it in the tree.
7. Exchanges: six connect steps; each exchange gets its ports through Capella's own helper. Approve.
8. Modes: a state machine with an initial state, three modes, five transitions with triggers, and two
   "available in" links. Approve.
9. Sunny day: the plan card shows the **scenario text** and its resolution table (every name found in the model,
   nothing to create). Approve: Capella's sequence tools build the diagram, which is then exported again and compared
   with the text ("Verified"). Click **Open the scenario diagram**.
10. Rainy day: the same, with an ALT fragment (link lost → onboard content) and the modes as state fragments. If the
    text needs something the model does not have yet, the resolution table lists it under "to create".
11. Architecture: one diagram step; the backend creates the SAB, drops the actors and the functions on their owners,
    and lays it out with ELK. Approve and open it. Click **Finish**.
12. Optional: show **Undo** (header): the latest step goes back, and the dossier drops what is no longer in the model
    when the next step starts.

At any checkpoint you can type a change instead of going on (*"Rename Monitor Satellite Link to Supervise Satellite
Link"*): it is a request within the same step, with the dossier, and gets its own plan. **Skip** goes on without the
step; **Stop** ends the workflow (what was applied stays, undoable as usual).

## Talking points

- The human decides at every step; the assistant only proposes. A plan's steps are checked before you see them
  (types Capella allows under that parent, relation ends, dry runs in the tool itself), and again after applying.
- Everything runs through stock Capella's own commands (menus, diagram tools, sequence tools) in a headless
  instance: the result is an ordinary Capella model, diagrams included, with a change history in git.
- The dossier is built from what was applied (ids read back from the model), not from what the language model says.
- In the public sandbox the same limits hold for every step (plan size, deletions, diagram elements, scenario size).

## If something goes wrong

- The assistant asks a question you did not expect: answer it in the input box; "Follow the brief" is a fine answer.
- A plan is refused by the checks several times: reject it with a hint (*"the modes go under the state machine"*) or
  skip the step.
- Applying fails half-way: the card shows the failing step; the steps before it are applied and undoable. Reject with
  the error, or undo and start the step again.
- The language model is busy (shared GPU): the timer in the conversation keeps counting; wait or try again.
