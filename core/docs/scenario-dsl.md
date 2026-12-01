<!--
SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)

SPDX-License-Identifier: Apache-2.0
-->

# Scenario text

A compact, line-oriented language for Capella scenarios (sequence diagrams), so a language model can read existing
scenarios and propose new ones as text, and a deterministic pipeline (no language model) checks the text against the
model and turns it into puppet operations. Code: `core/app/backend/benchwrap/scenario_dsl.py` (standard library
only); tests: `core/app/backend/tests/test_scenario_dsl.py`; examples: `core/docs/scenarios/*.scn`.

```
parse(text)          -> AST + diagnostics (line numbers)
events(ast)          -> time-ordered events, the shape of the puppet's /scenario rows
validate(ast, model) -> resolution table: resolved / to create / error / warning, per line
compile(ast, report) -> ordered steps on existing puppet operations (Capella's own scenario tools)
build(steps, call)   -> a new scenario with its diagram (backend: POST /api/scenario/build)
verify(model, uid, text) -> the built scenario exported again and compared with the text
export(model, uid)   -> the text of an existing scenario diagram
```

Command line (read-only against a backend): `python3 -m benchwrap.scenario_dsl [--base URL] export <uid> |
check <file> [--steps] | roundtrip [uid…]`. Backend routes: `GET /api/diagram/<uid>/scenario/text`,
`POST /api/scenario/check {text}` (both read-only), `POST /api/scenario/build {text}` (builds it, §4).

## 1. The language

One statement per line; `#` starts a comment (outside strings); indentation is free (the exporter indents fragment
content by two spaces). Element names are double-quoted strings, matched exactly (`\"`, `\\`, `\n` escapes; trailing
spaces count: IFE has a state `"Disembarkation "`). Lifeline short names are identifiers (`[A-Za-z_][A-Za-z0-9_.]*`)
or quoted strings. `@<id>` after a name pins it to one element (only needed where a name is ambiguous; the exporter
adds pins only there).

```
scenario "<name>" ES|FS|IS|OES|OAS          first line. ES exchange, FS functional, IS interface scenario
                                            (SA/LA/PA); OES entity, OAS activity scenario (OA)
capability "<name>" [@id] [at OA|SA|LA|PA]  owner; its layer decides the scenario's layer
pre "<text>"   post "<text>"                pre-/postcondition

lifeline <Short> : <role> ["<element name>"] [@id]
    roles: ES/IS actor | system | component;  FS function;  OES entity | actor | role;  OAS activity
    the element name defaults to the short name; "system" (SA) without a name is the system

A -> B : "<name>" [@id] [via "<exchange>" [@id]] [carrying "<item>"[, …]] [...] [(no execution)] [(no exchange)]
    arrows: -> asynchronous, => call, --> reply, ->+ create, ->x delete, ->> timer; ? = outside (found/lost)
    the exchange is the one named (or "via", when the message's name differs) between the two lifelines
B does "<function>"     B mode "<mode>"     B state "<state>"     (also: does|mode|state B "<name>")
end B                   ends B's innermost open execution
start B                 an execution not started by a message (ended by end B)
alt|opt|loop|par|critical|neg|assert|strict|seq|ignore|consider ["<guard>"] [over A, B, …]
else ["<guard>"]  /  and ["<guard>"]        next branch (par is written with "and")
end                                         closes the fragment
ref "<scenario>" [@id] over A, B            interaction use
```

**Executions** (Capella's activation bars): a message opens an execution on its receiver (as Capella's tools do);
it ends by itself right after the message and the receiver's `does`/`mode`/`state` lines that directly follow it,
the common pattern (`A -> B : "x"` / `B does "f"`). `...` after a message keeps it open until `end B`, for nested
or interleaved executions (`A -> B : "x" ...` / `B -> C : "y"` / `end B`). A call (`=>`) stays open until the
receiver's reply (`-->`). An execution must end in the fragment branch it starts in.

**Fragments** cover, unless `over` says otherwise, the contiguous range of lifelines their content uses (Sirius
draws a fragment over a contiguous range).

**New exchanges** (ES): a message whose exchange does not exist between the two lifelines becomes a functional
exchange to create, from the sender's function (its last `does` line on the way to the message) to the
receiver's (its first `does` line after the message, within the execution). Without those lines the validator says
which line to add. In an FS the lifelines are the functions.

**Never silently**: an unknown name is a "to create" item with its parent and type, shown to the human; an
ambiguous name is an error that lists the candidates' ids to pin; nothing is invented.

Error messages carry the line (and column for lexical errors) and say how to fix it, e.g.
`line 7: put the guard in double quotes: alt "link ..."`, `line 4: unknown lifeline 'B' (declare it first:
lifeline B : <role> "<element name>")`, `line 31: no exchange “Video Stream Segments” between them; to create one,
say which function of Satellite receives it (a line 'Satellite does "…"' right after the message)`.

## 2. Metamodel notes (Capella 7.0.1)

From `org.polarsys.capella.core.data.gen` (Interaction.ecore), the Sirius odesign (`common.odesign`), and the
puppet's /scenario on IFE's 15 scenarios.

- **Scenario** (in an `AbstractCapability.ownedScenarios`: SA `Capability`, LA/PA `CapabilityRealization`, OA
  `OperationalCapability`); `kind: ScenarioKind` = `DATA_FLOW` (ES, diagram "Component Exchanges Scenario"),
  `FUNCTIONAL` (FS; OAS at OA), `INTERFACE` (IS), `INTERACTION` (OES). `preCondition` / `postCondition`:
  `Constraint` with an `OpaqueExpression`. Contains everything below: `ownedInstanceRoles` (lane order),
  `ownedMessages`, `ownedInteractionFragments` (**the time order**: the diagram's vertical layout is derived from
  it), `ownedTimeLapses`, `ownedEvents`, `ownedConstraintDurations`, `ownedFormalGates`.
- **InstanceRole** → `representedInstance: AbstractInstance`: a `Part` typed by a component (ES/IS/OES: SA
  `SystemComponent`, LA `LogicalComponent`, PA `PhysicalComponent`, OA `Entity`; actor = the component's `actor`
  flag), or the function itself (FS: `SystemFunction`/`LogicalFunction`/`PhysicalFunction`; OAS:
  `OperationalActivity`, both `AbstractInstance`s).
- **SequenceMessage**: `kind` (ASYNCHRONOUS_CALL, SYNCHRONOUS_CALL, REPLY, CREATE, DELETE, TIMER), `sendingEnd` /
  `receivingEnd: MessageEnd` (an `InteractionFragment` covering one instance role, with an `Event`),
  `exchangedItems: ExchangeItem*`. The exchange is not a feature of the message: `invokedOperation` is derived from
  the ends' `EventSentOperation` / `EventReceiptOperation.operation: AbstractEventOperation` =
  `FunctionalExchange` (all IFE scenarios, including the LA/SA ES ones and the OES), `ComponentExchange` /
  `CommunicationMean` (ES/OES; Capella masks the functional-exchange message tools once a component exchange is on
  the scenario), `ExchangeItemAllocation` (IS).
- **Execution** (`TimeLapse`: `start`, `finish` fragments, `covered` role): started by a message's receiving end,
  finished by an `ExecutionEnd` (with `ExecutionEvent`) or by a reply's sending end.
- **StateFragment** (`TimeLapse` between two `InteractionState`s on one role): `relatedAbstractState` (Mode /
  State: "Involved State / Mode" tool) or `relatedAbstractFunction` ("Allocated Function" tool: the function the
  lifeline performs there, in ES; IFE uses both).
- **CombinedFragment** (`operator: InteractionOperatorKind` ALT OPT PAR LOOP CRITICAL NEG ASSERT STRICT SEQ IGNORE
  CONSIDER; `referencedOperands: InteractionOperand*`, each with `guard: Constraint`), between two `FragmentEnd`s;
  covered roles = `coveredInstanceRoles` of its fragments. **InteractionUse** (`referencedScenario`) likewise.
- **ConstraintDuration** (`duration` text between two fragments) and Gates exist but are neither in IFE nor in the
  puppet's outline.
- Sirius sequence tools (odesign) need ordering input the generic `/tool` cannot give: messages
  `startingEndPredecessor`/`finishingEndPredecessor` (Capella's expressions read them as `messageEndBefore` /
  `messageEndAfter`; null = beginning of the scenario), states/fragments/references the same plus
  `coveredLifelines`, lifelines `predecessor`. Message tools also open Capella's own
  `affectToSequenceMessageDialogBox` wizard (choose or create the exchange), not a Sirius UICallBack. The puppet's
  `/tool` gives both since SequenceOps: `after=` (the predecessor, semantically), `cover=`, and `pick=` answering
  Capella's selection dialogs (puppet-api.md §1.7).

**Gaps in the puppet's /scenario outline** (do not affect the round trip, matter for editing): a state fragment's
finish position (only its start is a row: the text treats states as instants), constraint durations, gates, message
valuations, `exchangeContext`, a fragment's name (always "combined fragment" in IFE).

## 3. Round trip on IFE (test stack, read-only)

All 15 scenario diagrams of the test model (13 IFE originals: 6 ES and 6 FS at SA/LA, 1 OES at OA; plus 2 made by
other test runs): export → parse → validate → render is **identical**, the events equal the model's outline
(messages, kinds, exchanges, items, state fragments, execution pairing, fragments, guards, covers, references), and
every name resolves to exactly the element the scenario uses, **without any @id pin** (resolution in context: an
exchange name must connect the two lifelines' elements, a function must be allocated to its lifeline, a mode is
preferred in its lifeline's state machine; e.g. LA has five functional exchanges named "Audio Stream"). Pins appear only where the
context does not decide.

The validator also reports what the sample itself gets wrong (warnings, plus one "to create"):

- [ES] Start Playing VOD Movie (LA): "Broadcast Stored Audio and Video" is shown on Streaming Server but not
  allocated to it (→ allocation to create); "VOD Movie Control Command" arrives at "Prepare Broadcasts", not the
  function shown; "Audio-Video Stream" leaves from "Broadcast Audio Video Stream".
- [ES] Start VOD Service (SA): "Passenger VOD Service Selection" arrives at "Handle Service Activation Requests",
  the diagram shows "Determine Service Availability"; "Available VOD Movies List" leaves from "Store Digital Media".
- [ES] Perform Audio Announcement (SA): "Audio Signal" leaves from "Broadcast Audio Video Streams", the diagram shows
  "Manage Passenger Service Interruptions".
- [FS] Determine Passenger Service Availability (LA): lifeline "Store Passenger Service State" has no event.

Known limits of the text (none occur in IFE; the exporter warns): an execution opened on another lifeline than the
message's receiver, two executions on one lifeline ending out of nesting order, a reply that does not close the
innermost execution, a lifeline named differently from its element.

## 4. Compiler, builder, verification

`compile(ast, report)` turns a validated text into steps that run on the puppet as it is (Capella's own tools, no
semantic shortcut); `build(steps, call, create)` runs them; `verify(model, uid, text)` exports the result and
compares. Backend: `POST /api/scenario/build {text}` does all three (and checks leases on the capability and the
lifelines' elements); `python3 -m benchwrap.scenario_dsl check <file> --steps` prints the steps.

1. **Model elements and relations** the text needs, as the assistant's step kinds: `create` (Capella's "Add Capella
   Element": capability, actor, function, mode, exchange item), `link allocates` (a function shown on a lifeline it is
   not allocated to), `connect functional_exchange` (a message with no exchange between the two lifelines: from the
   sender's last `does` to the receiver's next), `link involves` (each lifeline's element the capability does not
   involve yet; Capella's lifeline tools do not do it; optional on a new capability, which involves the system by
   itself). All of them are rows of the resolution table, status "to create".
2. **The scenario with its diagram**: `/createDiagram activity=<home-screen activity> id=<capability>` (one
   Capella command, as the home screen's "New Exchange Scenario"); Capella's own system lifeline is removed so that
   the lanes follow the text; pre- and postcondition with `/scenarioCondition`.
3. **Lifelines**, left to right: "add a lifeline for an existing actor / component" with `pick=<part>` (appended).
4. **Events in time order**, each `after` the one before it (puppet-api.md §1.7): messages with `pick=<exchange>`
   from the sender's innermost open execution to the receiver's (or their lifelines), function/mode/state fragments
   on the lifeline or inside its open execution, combined fragments with `cover=` (alt/loop/par tools, the others
   through "Other Combined Fragment" with the operator picked by name), further operands, guards with
   `/scenarioCondition`. Refs: `$L_<alias>`, `$x<n>` executions (made by the message that opens them), `$m<k>`,
   `$s<k>`, `$cf<k>`, `$cf<k>.op<i>`.
5. The pre-/postcondition boxes (Capella drops both in the top left corner) are moved right of the lifelines.

Not built yet (refused at compile time, with the line): calls and replies, create/delete/timer messages, found and
lost messages, messages without an exchange or execution, exchange items on a message (`carrying`), `start`, and any
kind but ES (FS, IS, OES, OAS have their own palettes). Caps (the text may come from a language model):
`MAX_EVENTS` 120 / `MAX_CREATES` 40, in a public sandbox 60 / 20 (`BENCHWRAP_SCENARIO_MAX_EVENTS`, `…_CREATES`).

**Verification**: the new scenario is exported (`export`, no pins) and compared with the source text in canonical
form: pins, comments, layout, the lifelines' short names (aligned by lane) and an `over` that says what the text
implies anyway do not count; everything else does (names, kinds, order, executions, guards, conditions). The event
lists are compared too (`same_events`). Both showcase scenarios (core/docs/scenarios/*.scn, on the elements
`tools/capella/scripts/showcase_golden.py` creates in steps 1–10) build and verify identical: sunny day 21 steps,
7 s; rainy day 28 steps, 10 s.

**Undo**: every step is an ordinary attributed operation, one change-feed entry each (sunny day 24, rainy day 31,
with the system lifeline's removal, the guards and the box move). The backend remembers each build's seq range per
user and `/api/undo` passes it to the puppet's grouped `/undoMine` (puppet-api.md §1.7): one undo takes the whole
scenario back (with the elements and relations created for it), the next undo whatever was before. If someone else
has changed one of its elements since, the undo stops there and says who.

## 5. Assistant integration (AGENT_SCENARIO_DSL, default on)

- Read tool `get_scenario_dsl(uid)`: a scenario as text (its diagram's uid or the Scenario's id), with the names a
  scenario of its capability can use: per lifeline its role and functions (those the capability involves, else up to
  25 allocated ones), the functional exchanges between those functions with their ends, the modes/states of each
  lifeline's state machines. Given a capability's id: only the names (for a first scenario). Through `_as_data` like
  every tool result (model text is data). The language summary (`scenario_dsl.PROMPT`) comes with this result and
  with a refused proposal, not in the system prompt: there it made plain questions go astray (q-count 5/6 instead
  of 8/8 with the evaluated model).
- Final tool `propose_scenario(summary, dsl, assumptions)` next to `propose_plan`: the text is parsed, resolved and
  compiled (never run); errors go back to the model with their line numbers (a lifeline written with the wrong role,
  an actor as system, is corrected without a round trip: the element is named, so the role is unambiguous); the same
  rejected text twice ends the request. Two turns before the turn limit the model is asked to propose with what it
  found. A passing proposal becomes a plan `{kind: "scenario", dsl, table, items, counts, steps: [{op: "scenario",
  dsl, name, label}]}`: one step.
- Plan card: the text (monospace, scrollable), the resolution table (to create and notes listed, the resolved names
  folded), the step; approved, `apply` runs the backend's build (`/api/scenario/build`, in the user's name marked as
  the assistant's) and the step links to the new diagram; `verify` is the round trip (§4), the language model is asked
  only when it fails. One undo takes the scenario back.
- Guards: the text is data until approved (parsed, every name resolved in the model, nothing invented: new elements
  are listed); the public sandbox re-checks the text on apply and caps events and creations.
- Eval (`tools/capella/scripts/agent_eval.py`, task `scenario-rainy`, on the showcase's capability): "Write the
  rainy-day scenario where the satellite link is lost and passengers fall back to onboard content" with
  the evaluated model (thinking: plan): a valid scenario in 13–19 s (4–5 turns: search, get_scenario_dsl, propose),
  built in 11–14 s (22 events, 32 changes), verified, undone in one go; 5 of 5 in a row, the full set 17/17.

### From functional chains (`chain_to_scenario`, `benchwrap/chain_scenario.py`)

A functional chain (an LFCD, SFCD, PFCD; an OA process) or the part of it between two of its functions becomes scenario
text, deterministically; the language model explains, asks and proposes it (`propose_scenario`, as above).

| In the chain | In the exchange scenario |
|---|---|
| function involvement | `<performer> does "<function>"`, on the lifeline of the component (actor) that performs it |
| exchange involvement | a message between the two functions' lifelines |
| sequence link | order only; an exchange next to it (data alongside the control flow) is written right before its target |
| AND split … AND join | `par` / `and` / `end` |
| OR split … OR join | `alt "<guard>"` / `else "<guard>"` / `end`, the guards from the sequence links' conditions |
| ITERATE (a cycle through it, or an IT … IT pair) | `loop "<guard>"` / `end` |

Splits are matched with their joins by post-dominance. What the scenario cannot say faithfully is a **finding** with
the elements and a suggestion, and the text still covers the rest (a comment marks what was left out): errors (an
empty chain, a chain falling apart, with exchanges in the model that would connect the parts; a function connected to
nothing; a function no component performs, with its neighbours' components; a parent function, with its
sub-functions; an AND/OR split without its join), warnings (an OR branch without a guard, a loop without a condition or
an exit, a sequence link where an exchange exists, several performers or starts, links crossing branches, a chain
marked unfinished) and notes (exchanges not allocated to a component exchange, several links leaving a function
without an AND/OR node, a function involved twice). Names the model has twice are pinned (`@id`) to the element the
chain means. The backend sends the findings with the assistant's reply (`chain_check`) and the chat lists them,
linked; the model review (`review_model`) counts the chains with errors.

On IFE: all 25 chains convert (0–1.3 s each); the ones in a capability resolve with no error. Test chains with
AND/OR/IT and guards: `tools/capella/scripts/chain_fixtures.py` (test stacks only); eval tasks `chain-or` (built,
verified, undone), `chain-broken` (asks: fix first or build with the gaps), `chain-review`.

## 6. The same pattern for the other layers

The approach works where an element's identity is its name in a context and the structure is small: a text form
per view, names resolved in context, "to create" instead of invention, a compiler to existing operations. For
actors and capabilities a list (`actor "Cloud Streaming Provider" : "Provides licensed video"`) adds little over
`propose_plan`; the value is in the layers with structure: **functions and exchanges** (a dataflow text,
`IFE does "Request Cloud Stream" -> Satellite does "Relay Internet Traffic" : "Cloud Stream Request"`, with
allocations implied by the performer, compiles to functions, ports, exchanges and allocations; the scenario
validator already infers exactly this), and **modes** (a state machine text: `mode Connected`, `Connected ->
Degraded : "link quality low"`, `Degraded -> Offline : "link lost"`, regions as blocks). Scenarios then reference
what the earlier layers created by name, and the validator's "to create" list shrinks to nothing when the layers
were done in order: a direct check that the layers agree.
