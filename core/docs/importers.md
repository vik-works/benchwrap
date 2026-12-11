<!--
SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)

SPDX-License-Identifier: Apache-2.0
-->

# Importers: "New model from…"

An importer is a plugin for the backend that makes a new model from something else: a specification document, a
spreadsheet, another tool's export. The user picks it in the web UI ("New model from…"), fills in its parameters and
starts it; the stages appear as they run; the model it produced is imported into the puppet's workspace and opened
for everyone in the session; then an optional post-open step builds what needs the open model (typically diagrams),
which the browsers see appear live through the change feed. "Download model" then hands the result to people who
want it in their own desktop tool.

BenchWrap ships one importer, `project-archive`: an Eclipse modelling project as a zip (Capella or Papyrus, for
whatever tool the puppet is). It checks the archive, unpacks it as it is and counts the diagrams. It is offered only
when `BENCHWRAP_IMPORTERS` names it; the lobby's "New model" uses it for project archives. Every other importer is a
plugin: an ordinary Python distribution installed into the backend's environment. Without one, or without the switch
below, the UI shows nothing of this.

## Switching it on

| Variable | |
|---|---|
| `BENCHWRAP_IMPORTERS` | `on` (every installed plugin) or a comma-separated list of importer ids (the built-in `project-archive` only when listed). Off by default. |
| `BENCHWRAP_EMPTY=1` | start without a model: the session opens nothing until an importer makes one (or someone switches to a model of the workspace) |
| `BENCHWRAP_IMPORT_UPLOADS=1` | allow file parameters in a public sandbox (`BENCHWRAP_PUBLIC`); always allowed otherwise |
| `BENCHWRAP_IMPORT_MAX_UPLOAD` | largest upload in bytes (default 100 MB, 20 MB in public) |
| `BENCHWRAP_IMPORT_LIMIT` | jobs per backend, i.e. per session (default unlimited, 5 in public): each one adds a project to the workspace |
| `BENCHWRAP_IMPORT_TIMEOUT` | seconds before a job is cancelled (default 1800) |
| `BENCHWRAP_IMPORT_HISTORY=0` | do not give an imported project a git history (by default it gets one, so the historian commits its changes) |
| `BENCHWRAP_IMPORT_WORK` | where scratch directories and uploads go (default: the system's temporary directory) |
| `BENCHWRAP_IMPORT_KEEP_WORK=1` | keep a job's scratch directory (debugging) |
| `BENCHWRAP_JOB_RUNNER`, `BENCHWRAP_IMPORT_JOB_*` | the job sandbox of split importers and its limits: "Sandboxed importers" below |
| `BENCHWRAP_ARCHIVE_MAX`, `BENCHWRAP_ARCHIVE_FILES`, `BENCHWRAP_ARCHIVE_RATIO` | `project-archive`'s caps (as the lobby's) |
| `BENCHWRAP_LOBBY_SHARE=1` | offer "Share in the lobby" (the lobby sets it for catalog entries with `share`) |

The models an importer made are recorded in the backend's state directory (`session.json`): a backend of an empty
session that starts again on the same work directory (the lobby's resume) imports them into the puppet again and
opens the last one before `/api/status` says ok.

Where the project goes: the backend's import directory, `PUPPET_IMPORT_DIR` (default: next to `PUPPET_MODEL_DIR`,
`<its parent>/import`), which the puppet sees as `PUPPET_IMPORT_DIR_CONTAINER` (default `/models/import`). The lobby's
instances fit this layout: their work directory is mounted as `/models`. In the lobby's catalog an entry gets the
switches with `importers = ["<id>", …]`, `empty = true` (no `source` or `model` then) and `download = true`
(`catalog.example.toml`).

A link may open the dialog: `#/import/<importer>?<param>=<value>…` after the workbench's URL (the lobby card's "New
model from …" lands there) chooses that importer and presets the given choice and text parameters once the session is
ready; unknown importers and values are left out.

A puppet on another machine (development: the backend on a laptop, the puppet on a server with podman): set
`PUPPET_IMPORT_SYNC` to an rsync destination that is the server's side of the import directory, e.g.
`server:bw-models/import` when `~/bw-models` is mounted as `/models`. `PUPPET_IMPORT_DIR` is then a local staging
copy: the project is sent with `rsync -a` (ssh) before the puppet imports it, and fetched back before a download
(the puppet saves on the server). Such a project has no git history (it would be the stale local copy). The
destination's parent must exist; `BENCHWRAP_RSYNC` names another rsync binary.

## Writing one

A plugin registers an entry point in the group `benchwrap.importers`:

```toml
# pyproject.toml of the plugin
[project.entry-points."benchwrap.importers"]
csv-blocks = "my_importer:CsvBlocks"
```

The entry point names a class (instantiated without arguments), a factory, or an instance. The plugin does not need to
import anything from BenchWrap: it is called with plain values and duck-typed objects.

```python
# my_importer.py: blocks from a CSV file, one block per line ("name,description")
import csv
from pathlib import Path

PROJECT = """<?xml version="1.0" encoding="UTF-8"?>
<projectDescription><name>{name}</name><comment/><projects/><buildSpec/><natures/></projectDescription>
"""


class CsvBlocks:
    id = "csv-blocks"
    label = "CSV of blocks"
    tool = "papyrus"  # the puppet it makes models for: papyrus | capella
    description = "One SysML block per line of a CSV file (name, description)."
    params = [
        {"id": "file", "type": "file", "label": "CSV file", "required": True, "accept": ".csv,text/csv"},
        {"id": "package", "type": "text", "label": "Package name", "default": "Blocks"},
    ]

    def run(self, params, ctx):
        yield {"stage": "Read", "status": "running", "message": ctx.upload_name}
        rows = list(csv.reader(ctx.upload.open(encoding="utf-8")))
        if not rows:
            yield {"stage": "Read", "status": "failed", "message": "the file has no lines"}
            return None
        yield {"stage": "Read", "status": "done", "counts": {"blocks": len(rows)}}

        ctx.check()  # raises if the job was cancelled
        yield {"stage": "Write", "status": "running"}
        name = ctx.free_project_name("Blocks")
        project = Path(ctx.work_dir) / name
        project.mkdir()
        (project / ".project").write_text(PROJECT.format(name=name))
        write_papyrus_model(project, name, params["package"], rows)  # writes <name>.di, .uml, .notation
        (project / "NOTICE").write_text("Made from a CSV file with the csv-blocks importer.\n")
        yield {"stage": "Write", "status": "done", "counts": {"files": 4}}
        ctx.state["rows"] = rows  # for post_open
        return project

    def post_open(self, ctx):  # optional
        yield {"stage": "Diagram", "status": "running"}
        root = ctx.puppet.call("/tree")["items"][0]["id"]
        kinds = ctx.puppet.call("/diagramKinds", {"id": root})["kinds"]
        bdd = next(k["id"] for k in kinds if "Block Definition" in k["name"])
        d = ctx.puppet.post("/createDiagram", id=root, kind=bdd, name="Blocks")
        yield {"stage": "Diagram", "status": "done", "counts": {"diagrams": 1}, "message": d["name"]}
```

### The importer object

| Attribute | |
|---|---|
| `id` | short and stable (URL-safe): the id in `BENCHWRAP_IMPORTERS` and in the routes |
| `label`, `description` | what the dialog shows |
| `tool` | `papyrus` or `capella`: an importer is offered only when the puppet is that tool |
| `params` | a list (or a property computing it) of parameter dicts, below |
| `run(params, ctx)` | a generator: yields events, returns the project directory (a `Path` or `str`) |
| `post_open(ctx)` | optional generator, run after the model is open; yields events |

A parameter: `{"id", "type": "choice" | "file" | "text", "label", "required"?, "default"?, "help"?}`, plus `choices:
[{"value", "label", "description"?}]` for a choice, `accept` (the file input's accept string) for a file and
`placeholder` for a text. At most one file parameter. `run()` gets the other parameters as a dict of strings (choices
checked against their values, unknown keys refused, defaults filled in); the file is `ctx.upload`. A non-required
choice can be left empty (the dialog offers "—"); when an importer takes either a choice or a file, it decides in
`run()` (the dialog disables the choice while a file is chosen).

### Events

```python
{"stage": "Extract", "status": "running" | "done" | "failed" | "warning",
 "message": "optional text (several lines are fine)", "counts": {"rows": 557, "problems": 0, "contents": "52 entries"}}
```

One row per stage: a later event of the same stage replaces the earlier one (yield `running` when a stage starts,
then `done` with its counts). `counts` are free-form key/value pairs shown as chips (numbers or short strings).
`failed` ends the job: its message is the error the user reads, so list the problems there. `warning` marks a stage
that finished with something to look at and lets the job go on. An exception in `run()` fails the job too, with its
text; `ctx.check()` raises when the user cancels (or the time limit passes), and BenchWrap closes the generator.

The core adds its own stage between the two steps ("Open in the modelling tool": copy, import, open, switch); the
browser groups the events by phase (`run`, `open`, `post`).

### The context

| `ctx.` | |
|---|---|
| `work_dir` | a scratch directory of the job, deleted afterwards; write the project here |
| `upload`, `upload_name` | the uploaded file (a `Path`, deleted afterwards) and its name as the browser sent it, or `None` |
| `log` | a `logging.Logger` |
| `cancelled()`, `check()` | whether the job was cancelled; `check()` raises then |
| `free_project_name(base)` | `base`, or `base-2` …: an Eclipse project name not used in the workspace (a workspace cannot hold two projects of one name). Use it for the `.project`'s name. |
| `state` | a dict of the importer's own, from `run()` to `post_open()` |
| `meta` | what the session may show about the model, set in `run()`: `title` (e.g. the document's subject), `source` (the document); offered for "Share in the lobby" (`core/docs/lobby.md`) |
| `user`, `tool` | who started the job (their name, may be `None`), the tool |
| `puppet` | `post_open()` only: the puppet's HTTP API for the new model, below |
| `model`, `project_dir` | `post_open()` only: the model handle (`/Blocks/Blocks.di`) and the project's directory on the backend's side |

`ctx.puppet.call(route, params=None, body=None, method=None)` sends one request (GET, or POST when there is a JSON
body) with the model's handle added to the parameters and returns the JSON answer; `ctx.puppet.post(route,
**params)` is a POST with query parameters. Every change is attributed to the user who started the job, so it is in
the change feed (the browsers update live), in that user's undo and in the history. The routes are the puppet's
(`core/docs/puppet-api.md`, the tool's puppet README); call `/save` when you want the files written (the core saves
once more at the end).

### What the project must be

A directory with an Eclipse `.project` whose name is the project name (letters, digits, `_ . -`), holding the model
files the tool opens (Papyrus: `.di` with its `.uml` and `.notation`; Capella: `.aird`, `.capella`, `.afm`). The model
whose file name matches the project name is opened (else the first the puppet lists). The name may contain inner
spaces (Capella's samples do); the project may contain no symbolic links or special files. Put a `NOTICE` (or `CREDITS`)
in it when the source asks for attribution: it travels with the project, into "Download model" too.

## Sandboxed importers: prepare and apply

An importer reads a file from outside (a PDF, an archive), and a hostile file can make a parser allocate without end,
hang, or worse. An importer that is split in two runs its reading half isolated, in the job sandbox (on by default;
the built-in `project-archive` is split this way):

```python
class MyImporter:
    ...
    def prepare(self, params, inputs, out_dir, emit):  # in the sandbox: no network, no puppet, no secrets
        emit({"stage": "Read", "status": "running"})
        ...                                            # inputs[0]: the uploaded file (read-only)
        (Path(out_dir) / name).mkdir()                 # the project, and whatever apply() needs, in out_dir only
        return {"project": name, "meta": {"title": ..., "source": ...}}

    def apply(self, ctx):                              # in the backend, once the project is open
        ctx.emit({"stage": "Diagram", "status": "running"})
        ctx.puppet.post("/createDiagram", ...)         # ctx.out_dir, ctx.plan (out_dir/plan.json parsed), ctx.model
```

`prepare` gets the parameters as `run()` does, plus the reserved `_upload_name` (the file's name as the browser sent
it), `_taken` (project names already in the workspace: pick a free one, as `ctx.free_project_name` does), `_tool`,
`_user` and `_spec` (where the backend found the importer; the sandbox loads it by its entry point, else from there).
It must not import BenchWrap's backend. It may write a `plan.json` next to the project folder. It raises an
exception named `ImportFailed` to fail with a message for the person. Any other exception's text is not shown,
because it could carry what the sandbox saw. `apply(ctx)` gets `out_dir`, `plan`, `puppet`, `model`,
`project_dir`, `emit`, `check`, `cancelled`, `log`, `meta`. It may yield its events instead of calling `emit`.
An importer keeps `run()` (and `post_open()`) for `BENCHWRAP_JOB_RUNNER=none` (development) and for BenchWrap 0.4.0. Usually `run()`
is prepare into `ctx.work_dir`, and `post_open()` is apply.

When the importer has both methods (and `BENCHWRAP_JOB_RUNNER` is not `none`), the job runs like this:

1. A first stage, "Sandbox: checking in an isolated container" (or "… process"), shows the time spent.
2. `prepare` runs through the runner (`core/jobs`, `benchwrap_jobs`), with its events shown as they come.
3. The backend checks the output: no links or special files, nothing outside `out_dir`, size and file caps, and a
   `project` that is a folder of it with a `.project`.
4. The core installs and opens `out_dir/<project>`, then runs `apply`.

A limit or a refusal is the job's error ("limit reached: memory (4096 MB)", "limit reached: time (1500 s)", "the
job's output has a link (…)"). Importers without the split keep running `run()` in the backend, with a warning in the
log.

| Variable | |
|---|---|
| `BENCHWRAP_JOB_RUNNER` | `subprocess` (default: a child process without secrets, with resource limits) or `container` (a rootless podman container per job, `benchwrap_jobs.container`); `none`: a split importer's `run()` in the backend instead, if it has one (development only) |
| `BENCHWRAP_JOB_IMAGE` | the container image (default `localhost/benchwrap-intake:latest`; build it with `tools/jobs/scripts/image-jobs.sh`, which installs the importer plugins into it; not published: `licensing-and-releases.md`) |
| `BENCHWRAP_PODMAN` | the podman binary (default `podman`) |
| `BENCHWRAP_JOB_MOUNTS` | read-only data directories for the jobs, `host-dir:container-dir`, comma-separated (e.g. a plugin's offline documents) |
| `BENCHWRAP_JOB_ENV` | `NAME=value` pairs, comma-separated, set in the container (nothing of the backend's environment gets in otherwise) |
| `BENCHWRAP_JOB_PREFIX`, `BENCHWRAP_JOB_CPUS`, `BENCHWRAP_JOB_PIDS`, `BENCHWRAP_JOB_TMP_MB`, `BENCHWRAP_JOB_UID` | container names (`bwjob-`), CPUs (2), processes (128), the `/tmp` tmpfs (256 MB), the image's user (10001) |
| `BENCHWRAP_IMPORT_JOB_MEMORY_MB`, `_CPU_S`, `_WALL_S`, `_OUTPUT_MB`, `_FILES` | an import's prepare limits: 4096 MB, 1200 CPU s, 1500 s wall clock (at most `BENCHWRAP_IMPORT_TIMEOUT`), 1024 MB and 20000 files of output |

The container runs with `--rm --network=none --read-only --cap-drop=ALL --security-opt=no-new-privileges`. The
image's user is mapped onto the backend's own (`--userns=keep-id`), so what the job writes belongs to the backend.
Memory has no swap on top (`--memory` = `--memory-swap`). CPUs, processes, CPU seconds, file size, 256 open files
and core dumps are all capped. `/tmp` is a small tmpfs without exec. The inputs are mounted read-only at `/job/in` and
the out directory at `/job/out`; nothing else of the host is mounted besides `BENCHWRAP_JOB_MOUNTS`. The wall clock
and a cancel kill and remove the container from outside.

## Routes

| Route | |
|---|---|
| `GET /api/importers` | `{importers: [{id, label, tool, description, params, postOpen, sandboxed}], uploads, maxUpload, job}` (`tool` `"*"`: any tool) |
| `POST /api/importers/{id}/jobs` | start: JSON `{params}`; with a file, the file is the body (any content type but JSON), the other parameters JSON in `?params=`, the file parameter's id in `?file=`, its name in `X-Upload-Name` (percent-encoded). The file's type is sniffed from its first bytes and must fit the parameter's `accept` (415 otherwise); its size and sha256 are logged. 409 while a job runs (one per session), 429 past the limit. |
| `GET /api/importers/job` | `{job}`: the current or last job |
| `POST /api/importers/job/cancel` | cancel the running job |
| `GET /api/model/download` | the open model's project as a zip (`BENCHWRAP_DOWNLOAD`) |
| `GET /api/share`, `POST /api/share` | "Share in the lobby" (`BENCHWRAP_LOBBY_SHARE`, set by the lobby): `{available, shared, title?, source?, importer?, at?, suggested}`; POST `{shared, title?}`, broadcast as `{"type": "share"}` |

A job: `{id, importer, label, user, state: running | opening | post | done | failed | cancelled, events, error, model,
project, meta, started, finished}`. Every change of it is broadcast on `/api/events` as `{"type": "import", "job": …}`, so
everyone in the session sees the same progress; switching to the new model is the usual `model` event.

## Download model

`GET /api/model/download`, off unless `BENCHWRAP_DOWNLOAD=1` (lobby: `download = true`): the model is saved, then its
project directory is zipped under one folder named after the project, ready for File > Import > Existing Projects
into Workspace > Select archive file in Papyrus or Capella. Everything in the project goes in (model files, style
sheets, images, a `NOTICE`), except version control (`.git*`), the puppet's journal (`.puppet`), BenchWrap's state
(`.benchwrap*`), `.metadata` and symbolic links. `BENCHWRAP_DOWNLOAD_MAX` caps the project's size (bytes,
uncompressed; default 200 MB). The model must be one whose files the backend has: the session's own model
(`PUPPET_MODEL_DIR`) or an imported one.
