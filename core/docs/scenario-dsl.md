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
compile(ast, report) -> ordered steps: existing operations, and "needs <operation>" placeholders
export(model, uid)   -> the text of an existing scenario diagram
```

Command line (read-only against a backend): `python3 -m benchwrap.scenario_dsl [--base URL] export <uid> |
check <file> [--steps] | roundtrip [uid…]`. Backend routes: `GET /api/diagram/<uid>/scenario/text`,
`POST /api/scenario/check {text}` (both read-only).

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
  `affectToSequenceMessageDialogBox` wizard (choose or create the exchange), not a Sirius UICallBack.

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

## 4. Compiler and missing puppet operations

Steps, in order: (1) model elements to create, as the assistant's existing `create` op (Capella's "Add Capella
Element" menu: capability, System/Logical/Physical Actor, functions, modes, exchange items; the plan check confirms
each type against the menu before approval); (2) allocations and functional exchanges (`needs`); (3) the scenario
and its diagram: existing `POST /createDiagram activity=<…NewExchangeScenarioAdapter|…> id=<capability> name=`
(Capella's `NewScenarioRepresentationCommand`); (4) lifelines left to right; (5) every event in time order, each
inserted `after` the previous one. Refs: `$L_<short>` lifelines, `$x<n>` executions, `$<ref>.operands[k]` /
`$<ref>.finish` fragment anchors.

Why not `/tool`: the generic factory (`buildCreateEdgeCommandFromTool`) leaves the predecessor variables null, so
every message would land at the beginning, and the message tools open Capella's exchange wizard. Recommended:
semantic construction in one `RecordingCommand`, as the odesign's own initial operations do, then Sirius' sequence
refresh (the puppet already runs `RefreshLayoutCommand` after changes) draws it. A batch form
`POST /scenarioBuild {uid, steps:[…]}` taking the compiled steps in one transaction is the best fit (one undo, one
history entry); the single operations below are its step kinds and are useful for interactive editing.

| operation | inputs | construction |
|---|---|---|
| `scenarioLifeline` | `uid, instance` (Part / function id), `after` (role id \| null = first) | `InstanceRole{name, representedInstance}` inserted into `ownedInstanceRoles` after `after`; capability involvement ensured (Capella service `ensureCapabilityInvolvment`: `CapabilityInvolvement` / `CapabilityRealizationInvolvement` / `AbstractFunctionAbstractCapabilityInvolvement`); reuse an existing role for the instance. Sirius: `InstanceRoleCreationCommandBuilder(tool, diagram, predecessor)`. |
| `scenarioMessage` | `uid, from, to` (role ids, null = found/lost), `kind, exchange, items[], name, execution: bool, closes?` (execution id, reply), `after` | `EventSentOperation{operation}`, `EventReceiptOperation{operation}`, `SequenceMessage{kind,name,exchangedItems}` in `ownedMessages`, sending + receiving `MessageEnd` (`coveredInstanceRoles`, `event`) inserted after `after`; if `execution`: `ExecutionEvent`, `Execution{covered=to, start=receivingEnd}` and an `ExecutionEnd` placed right after (moved by `scenarioExecutionEnd`); a reply's sending end becomes `closes`' finish. Mirrors the odesign's `MessageCreationTool` minus the wizard. Returns `{message, sendingEnd, receivingEnd, execution}`. |
| `scenarioExecutionEnd` | `uid, execution, after` | move the execution's `ExecutionEnd` in `ownedInteractionFragments` to after `after` (its finish). |
| `scenarioExecutionStart` | `uid, lifeline, after` | `Execution` started by an `ExecutionEnd`-like start fragment (rare; IFE has none). |
| `scenarioState` | `uid, lifeline, what` (does\|mode\|state), `element`, `after` | `StateFragment{relatedAbstractFunction \| relatedAbstractState}` with start/finish `InteractionState`s covering the role, inserted after `after`. Sirius: `StateCreationCommandBuilder`. |
| `scenarioFragment` | `uid, operator, covers[], operands[]` (guards), `after` | `CombinedFragment{operator}` + start/finish `FragmentEnd` + one `InteractionOperand{guard: Constraint(OpaqueExpression body)}` per operand, all covering `covers`; returns `{fragment, operands[], finish}` as insertion anchors. Sirius: `FrameCreationCommandBuilder` / `OperandCreationCommandBuilder`. |
| `scenarioRef` | `uid, scenario, covers[], after` | `InteractionUse{referencedScenario}` + two `FragmentEnd`s. |
| `scenarioCondition` | `uid, which` (pre\|post), `text` | `Constraint` owned by the scenario with an `OpaqueExpression{bodies=[text]}`, set as `preCondition`/`postCondition`. |
| `createFunctionalExchange` | `name, source, target` (function ids) | `FunctionalExchange` in the common ancestor function, `FunctionOutputPort` on the source and `FunctionInputPort` on the target (as the data-flow diagrams' "Functional Exchange" tool does); possibly covered by the golden path (`/tool` on a data-flow diagram). |
| `allocateFunction` | `component, function` | `ComponentFunctionalAllocation` in the component (`ownedFunctionalAllocation`), as drag-and-drop in an architecture diagram does. |

The compiled steps of the showcase are listed by `python3 -m benchwrap.scenario_dsl check <file> --steps`.

## 5. Assistant integration (AGENT_SCENARIO_DSL=1, default off)

- Read tool `get_scenario_dsl(uid)`: the scenario's text, through `_as_data` like every tool result (model text is
  data). The system prompt gains a short summary of the language (`scenario_dsl.PROMPT`).
- Final tool `propose_scenario(summary, dsl, assumptions)` next to `propose_plan`: the text is parsed, resolved and
  compiled (never run); errors go back to the model with their line numbers, like `_check_plan`'s; the same rejected
  text twice ends the request. A passing proposal becomes a plan `{kind: "scenario", dsl, table, items,
  scenario_steps, missing, applicable, steps:[{op:"scenario", label}]}`: the plan card shows the summary, the text,
  the resolution table (what resolves to which element, what will be created where) and the step labels for
  approval.
- `apply` refuses any plan with an op other than create/rename/set/delete before changing anything, so a scenario
  plan can be reviewed now and applied once the operations above exist (then: run "create" steps through the
  existing path, the rest through `/scenarioBuild`, verify by re-exporting and comparing the text).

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
