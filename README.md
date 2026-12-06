<!--
SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)

SPDX-License-Identifier: Apache-2.0
-->

# BenchWrap

**The real modelling tool, in the browser, for the whole team.** BenchWrap runs stock Eclipse Capella (and Eclipse
Papyrus) headless on a server and puts its models in the web browser: several people edit the same model at the same
time, every change becomes a commit in the model's git history, and an assistant proposes changes that a person
approves.

> **Status: proof of concept.** BenchWrap 0.x is not a production-grade application. It has no user accounts or
> authentication of its own: the name typed in the browser is the identity, and anyone who can reach a running
> instance can read and change its model. Run it on your own machine or behind your own access control, with models
> everyone who can reach it may see. The public-demo setup ([core/docs/deploy.md](core/docs/deploy.md)) is a
> hardened sandbox for sample models, not a way to share confidential work. Interfaces and formats may change
> between versions.

![Two people editing one Capella model in their browsers: Ann renames an actor and Bob's diagram follows live; Bob's history shows her commit; Bob asks the assistant to rename two actors, approves its plan, and both diagrams and Ann's history show the result.](core/docs/media/benchwrap-demo.gif)

*Two browsers, one model: a live rename, the shared history, and an assistant plan that is applied only after
approval (the assistant's thinking time is sped up).*

## Why

Model-based systems engineering tools are desktop applications, built for one person and one workspace. Teams work
around that with file locks, merge sessions and screenshots in slide decks. BenchWrap keeps the tool itself (its
metamodel, its commands and checks, its diagram engine) and adds what a team needs around it:

- **One live model, many people.** Everyone sees every change as it happens, sees who is where, and works on the
  same diagrams.
- **A history people can read.** Every change is a git commit with its author and a sentence that says what changed.
  Any version can be named and restored for everyone.
- **A browser instead of an installation.** A link opens a diagram at an element; reviewers need nothing installed.
- **An assistant that asks first.** It reads the model, proposes a plan of concrete steps, and changes nothing until
  someone approves. Every applied plan is checked against the request and can be undone.

It works on Capella 7.0.1 (with the common add-ons) and, at an earlier stage, on Papyrus 7.1 with SysML 1.6.

## How it works

```mermaid
flowchart LR
    subgraph browsers["Browsers"]
        A["Ann"]
        B["Bob"]
    end
    subgraph server["Server: one session per model"]
        BE["Backend<br/>queue, presence, locks,<br/>historian, assistant, layout"]
        subgraph container["Container: stock Capella, headless"]
            P["Puppet<br/>HTTP API, change feed,<br/>per-user undo"]
        end
        G[("Model working copy<br/>git repository")]
    end
    R[("Team remote<br/>e.g. GitLab")]
    LLM["Language model<br/>OpenAI-compatible"]

    A & B <-->|"HTTP + live events"| BE
    BE <-->|HTTP| P
    P -->|saves| G
    BE -->|commits| G
    G -->|push| R
    BE -.->|"reads, plans"| LLM
```

**The puppet is the real tool, driven over HTTP.** A small OSGi bundle starts inside an unmodified Capella
installation and serves its model over HTTP. Every request runs on Capella's own UI thread, one at a time, through
the tool's own commands: palette tools, Capella's delete and transfer dialogs (answered by the request), its
refresh. An edit through BenchWrap therefore leaves the model as the same edit in the desktop tool would. Diagrams
come back as SVG rendered by Sirius, with a map of every figure's geometry, so the browser can select, hover and
highlight without touching the SVG.

**One session, many people.** A change feed inside the puppet records every committed change, with who made it and
through which request. The backend streams it to every browser, so each one updates its tree, properties and diagram
the moment anyone changes something. Presence shows who is looking at what. Undo is per person, and refuses when
someone else has changed the same elements since.

**Git is the historian.** The model's files live in a git working copy. The backend groups each person's consecutive
edits into one commit, authored by that person and described in a sentence ("Rename SystemComponent “Cabin Crew” →
“Cabin Attendant”"), and pushes it to the team's remote. Restoring a version writes a new commit, so nothing is lost;
named versions are git tags. Work done elsewhere (desktop Capella, scripts) arrives as a branch and can be imported
into the live session.

**Layout.** Diagrams can be laid out with ELK, the Eclipse Layout Kernel. The result is written back into the
diagram's notation and keeps the boxes someone placed by hand.

**The assistant plans, a person decides.** Any OpenAI-compatible endpoint with tool calling works, including one on
your own hardware. The assistant reads the model through tools (search, properties, what the tool can create where),
answers questions, and turns a request into a plan of concrete steps with its assumptions. Nothing changes until
someone approves. The approved steps run through the same routes as a person's edits, are checked against the request
afterwards, and can be undone step by step.

**The lobby** runs a public sandbox: visitors pick a model, the first one in starts a session, everyone after joins
it, and an idle session is stopped and its copy discarded.

## Try it

With podman (or Docker), in one line: Capella's own sample model, on <http://localhost:8080>.

```sh
podman run --rm -p 8080:8080 ghcr.io/vik-works/benchwrap
```

Open it in a second browser window under another name to see the multiplayer side. Your own model, a Capella
project folder (the one with `.project` and the `.aird`):

```sh
podman run --rm -p 8080:8080 -v "$PWD/My Model:/models/My Model:ro" ghcr.io/vik-works/benchwrap
```

BenchWrap works on a copy inside the container, in a git repository of its own with one commit per change; your
files stay as they are. Options:

| | |
|---|---|
| `-v ~/capella-models:/models:ro -e BENCHWRAP_MODEL="My Model"` | a folder of projects: which one to open (default: the first) |
| `-v benchwrap-work:/work` | keep the copy and its history between runs |
| `-v "$PWD/My Model:/models/My Model" -e BENCHWRAP_IN_PLACE=1` | edit your project itself; in a git repository the history goes on a branch `benchwrap` (which stays checked out), and the working tree must be clean |
| `-e AGENT_BASE_URL=… -e AGENT_MODEL=… [-e AGENT_API_KEY=…]` | the assistant, with any OpenAI-compatible endpoint; off without |

One container serves one model. The image contains Eclipse Capella 7.0.1 with its common add-ons; see "Licence"
below.

### From source

Linux x86_64, podman or Docker (the development scripts call `docker`; podman's `docker` alias works), Python 3.13
with [uv](https://docs.astral.sh/uv/), Node.js 20 or later, git.

```sh
git clone https://github.com/vik-works/benchwrap && cd benchwrap

# the images: the build downloads Capella 7.0.1 and its common add-ons from where their authors publish them and
# checks each download against its pinned checksum
tools/capella/scripts/image.sh                     # the puppet: capella-puppet:latest
tools/capella/scripts/image-app.sh                 # BenchWrap in one container: benchwrap:latest

# or for development: a puppet on a fresh copy of the sample (models/In-Flight Entertainment System, from
# samples/IFE_samplemodel.zip in the Capella archive), then the backend (:8710) and the web UI (:5173)
tools/capella/scripts/fresh.sh pm-app 8642 workbench
core/app/dev.sh
```

For development, the assistant's endpoint goes into `core/app/backend/benchwrap.env` (from
`core/app/backend/benchwrap.env.example`). To run a sandbox with several models for visitors: [the lobby](core/docs/lobby.md)
and [deploying a public demo](core/docs/deploy.md).

## Repository

```
core/puppet/          the tool-independent puppet: HTTP server, UI-thread queue, change feed, per-user undo
core/app/backend/     FastAPI backend: proxy, live events, historian, assistant, layout
core/app/frontend/    React + Vite web UI
core/app/router/      elkjs layout and edge routing helpers (Node)
core/lobby/           the demo lobby: one session per model, on demand
core/reporter/        "Report an issue" relay for a public demo (Go)
core/docs/            documentation
tools/capella/        the Capella puppet, its backend adapter, image and scripts
tools/papyrus/        the same for Papyrus (SysML 1.6)
```

Documentation:

- [Puppet API](core/docs/puppet-api.md): the HTTP contract each tool's puppet implements
- [The demo lobby](core/docs/lobby.md) and [deploying a public demo](core/docs/deploy.md)
- [Scenario language](core/docs/scenario-dsl.md): the text form the assistant uses to write scenarios
- [Importers](core/docs/importers.md): plugins that make a new model from a document ("New model from…"), and
  "Download model"
- [Licence, third-party content and releases](core/docs/licensing-and-releases.md)

## Contributing and security

Contributions are welcome: see [CONTRIBUTING.md](CONTRIBUTING.md) (Apache-2.0 inbound = outbound, DCO sign-off).
Please report vulnerabilities privately, as described in [SECURITY.md](SECURITY.md).

## Licence

BenchWrap is open source, under the [Apache License 2.0](LICENSE) (see also [NOTICE](NOTICE)). Every file states its
copyright and licence, following [REUSE](https://reuse.software). The repository contains no third-party software:
Eclipse Capella, Eclipse Papyrus and the sample models come from their publishers when you build or run BenchWrap,
and keep their own licences (EPL-2.0, EPL-1.0). The puppet container image contains Capella; it carries the licences
and a list of what it contains and where each part comes from. Details:
[Licence, third-party content and releases](core/docs/licensing-and-releases.md).

The recording above shows Capella's In-Flight Entertainment System sample model and Capella's icons (EPL-2.0).

## Trademarks

Eclipse, Capella and Papyrus are trademarks of the Eclipse Foundation, Inc. All other product, project and model
names in this repository are trademarks of their respective owners. BenchWrap is an independent project: it is not
affiliated with, endorsed by or supported by the Eclipse Foundation or any of those owners, and it uses these names
only to say which tools it works with.
