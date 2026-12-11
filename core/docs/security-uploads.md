<!--
SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)

SPDX-License-Identifier: Apache-2.0
-->

# Uploads and untrusted input: the threat model

The sandbox lets strangers upload files. They upload a project archive (.zip) or a specification PDF through the
lobby's "New model", or a file through an importer in the workbench. The files are handed to the parsers of
BenchWrap, of the importer plugins and of the modelling tools. This page covers three things: what is defended,
which layer defends it, and what is left over. The code is in `core/jobs/benchwrap_jobs` (shared by the lobby and the
backend), `core/lobby/benchwrap_lobby` (main.py `POST /lobby/api/new`, newmodels.py) and
`core/app/backend/benchwrap/importers.py`.

**Who is the administrator.** The operator, with ssh to the host and the lobby CLI (`core/lobby/benchwrap-demo`), is
the only administrator. A browser's "Delete" is a convenience for the person who made the model. There are no
accounts. A model belongs to the browser that made it: its random client id, kept in local storage and sent as
`X-Client-Id`. The lobby stores a hash of that id, not the id itself, plus the display name the person gave.

## What is defended, by which layer

| Threat | Layer that stops it |
|---|---|
| Flooding the server with uploads or new instances | **Edge.** The lobby's upload limit (`BENCHWRAP_UPLOAD_LIMIT`, counted on the bytes received). Creation rates per client id, per IP and in total (`BENCHWRAP_RL_CREATE`, `BENCHWRAP_RL_CREATE_GLOBAL`), plus the spawn rates. Caps on stored models (`BENCHWRAP_MODELS_MAX`), on the disk the made models use (`BENCHWRAP_MODELS_DISK_MAX`) and on running instances (`BENCHWRAP_MAX_INSTANCES`). Each refusal says why. |
| A file that is not what its name says | **Intake.** The body is streamed to a quarantine directory: outside every work directory, mode 0700, a random file name, mode 0600, a sha256 for the audit log. The type is sniffed from the first bytes (`intake.sniff`), never taken from the name or the Content-Type. The backend's importer route does the same against the file parameter's `accept`. |
| Zip slip: absolute, drive, backslash or `..` paths | **Inspection** (`archive.inspect`, in the sandbox): refused before anything is unpacked. **Extraction** (`archive.extract`) checks each path again: its real path must be inside the target. |
| Symbolic links, hard links, device files, pipes in the archive | Inspection refuses symbolic links, devices and pipes by their Unix mode. A zip has no hard links. Extraction writes regular files only, opened with `O_EXCL` (never overwriting). The backend refuses links and special files in any importer's output (`validate_output`, `_install`). |
| Zip bombs, nested bombs | Inspection sets caps on entries (`BENCHWRAP_ARCHIVE_FILES`), on the total uncompressed size (`BENCHWRAP_ARCHIVE_MAX`), on each member's compression ratio (`BENCHWRAP_ARCHIVE_RATIO`) and on the whole archive's ratio. It refuses archives inside the archive, found by name or by their first bytes. Extraction counts the bytes again (a header may lie). The sandbox's output-size limit sits on top of all this. |
| XXE, "billion laughs" in model XML | Only the first elements are parsed, by expat, from a capped number of bytes. A `<!DOCTYPE` or `<!ENTITY` refuses the archive, so no entity is ever expanded or fetched. |
| Hostile upload contents that run code (git hooks, Eclipse metadata) | `.git*`, `.metadata`, `.puppet`, `.benchwrap*` and `__MACOSX` are never unpacked. An uploaded repository's hooks would otherwise run at the historian's first commit. |
| A parser exploit or a runaway parser (archive inspection, a plugin reading a PDF) | **The job sandbox** (the runner seam, below). The parse runs as a separate process: without the server's secrets, in a new session, with limits on memory, CPU seconds, output size, file count and open files, and a wall clock after which its process group is killed. Every reason it gives back is a short sentence ("limit reached: memory"), never a stack trace. |
| A sandbox that lies | Everything the job returns is untrusted. `validate_output` checks the output directory (no links or special files, real paths inside it, size and file caps). The caller checks the result's schema (`inspect_archive`, `Runner._prepare`) and the project folder's name. A plugin's state comes back as JSON, never as a pickle. |
| A malicious model inside the modelling tool | **Runtime.** The tool runs in a rootless podman container, one per instance, that sees only its instance's work directory (`/models`). The host's egress firewall (`core/docs/deploy.md`, section 7) lets the service account reach only its own ports and the assistant's gateway. Least-privilege podman flags (no capabilities, no new privileges) come with the container-hardening change to the lobby's podman arguments. |
| Leftovers, half-made models | **Cleanup.** The quarantine is emptied on every outcome and swept when the lobby starts. An accepted upload is held in `state/uploads/` only until the backend has it. A failed making stops the instance and deletes its work at once; its card says why for 10 minutes, then goes. |
| Nobody noticing | **Audit.** The lobby writes one structured line per upload, refusal, model made and deletion to its log and to `state/logs/audit.jsonl`: time, hashed client id, display name, file name, size, sha256, sniffed type, detected tool and version, verdict and reason. `benchwrap-demo audit` and `benchwrap-demo models` show it. The backend logs each importer upload: size, sha256, sniffed type, verdict. |

## The runner seam

All parsing of untrusted input goes through one interface, `benchwrap_jobs.runner`, with two runners behind it: the
subprocess runner (the default) and the container runner (`benchwrap_jobs.container`: a rootless podman container per
job, `--network=none`, read-only root, no capabilities, no new privileges, memory without swap, CPU, process, file size
and open-file caps, a small noexec `/tmp`, only `/job/in` (read-only) and `/job/out` mounted, killed and removed from
outside on the wall clock or a cancel; its image is `tools/jobs`, built with `tools/jobs/scripts/image-jobs.sh` with the
importer plugins in it, not published). The callers do not know which one runs.

- `JobSpec(kind, importer, params, inputs, limits)`.
  - `kind`: `inspect-archive`, `extract-archive` or `import-prepare`.
  - `inputs`: host file paths, read-only for the job.
  - `limits`: `JobLimits(memory_mb, cpu_s, wall_s, output_mb, files)`, where `files` is the most files the output
    may hold.
- `Runner.run(spec, out_dir, on_event) -> JobResult`.
  - `out_dir` is empty, and the job writes only there.
  - `on_event` gets each progress event (an importer stage dict) and may raise to stop the job.
- `JobResult(ok, reason, data, events, files)`.
  - `reason` is user-facing.
  - `files` is the output's validated file list.
- The sandbox's side: `python -m benchwrap_jobs.worker`.
  - It reads the spec as JSON on stdin (a container: `/job/spec.json`).
  - It finds the inputs as `/job/in/<n>-<basename>`. The subprocess runner gives it read-only copies in a job
    directory.
  - It writes into `/job/out` (the subprocess runner: `BENCHWRAP_JOB_OUT`).
  - It prints `{"type": "event", …}` lines and exactly one `{"type": "result", "ok", "reason", "data"}`.
- `validate_output(out_dir, limits)` runs on the trusted side, whatever the runner was.
- `BENCHWRAP_JOB_RUNNER=subprocess` (the default) or `container` (`benchwrap_jobs.container.ContainerRunner`; its
  settings `BENCHWRAP_JOB_IMAGE`, `BENCHWRAP_JOB_MOUNTS`, `BENCHWRAP_JOB_ENV`, … in core/docs/importers.md). `none`
  runs a split importer's `run()` in the backend (development only).
- An import's limits: `BENCHWRAP_IMPORT_JOB_MEMORY_MB`, `_CPU_S`, `_WALL_S`, `_OUTPUT_MB`, `_FILES` (4096 MB, 1200 s,
  1500 s, 1024 MB, 20000 files). The lobby's archive check: `BENCHWRAP_WORKER_MEMORY`, `_CPU`, `_WALL`.

`SubprocessRunner` details:

- It runs `python -I` with the environment reduced to PATH, LANG and a HOME of its own. An `import-prepare` job gets
  the parent's environment minus every name that looks like a secret (KEY, TOKEN, SECRET, PASSW, AGENT_ …), so that a
  plugin finds its settings.
- The output directory is its working directory.
- `start_new_session`.
- RLIMIT_AS, RLIMIT_CPU, RLIMIT_FSIZE (= output_mb), RLIMIT_NOFILE 256, no core dumps.
- A wall clock and a cancel, both of which kill the process group.

The jobs:

- **inspect-archive.** The lobby, before it accepts a project archive: the tool, its version and the add-ons, which
  pick a `[[tool]]` image.
- **import-prepare.**
  - The backend, for every importer that has `prepare(params, inputs, out_dir, emit)`. The built-in
    `project-archive` is one: it checks and unpacks the archive.
  - The backend then validates the output, installs and opens the project, and runs the importer's `apply(ctx)` in
    its own process. `apply` talks to the puppet about a model that is already open.
  - An importer with only `run()` still runs in the backend's process, with a warning in the log that it is not
    sandboxed.

## Residual risks

- **The modelling tool parses the model.** Capella and Papyrus load the uploaded model in their container. A bug in
  EMF, Sirius or GMF that a crafted model triggers runs inside that container. The container sees only its instance's
  work and is held by the egress firewall, but it is a full JVM with the tool's permissions there.
- **Plugins without the split.** An importer that only has `run()` reads its input in the backend's process, with the
  backend's permissions (the log says so). Until it has `prepare()`/`apply()`, it is as trusted as the backend.
- **The subprocess runner is not a container.** It shares the host's kernel, network and file system view: it can
  read what the service account can read, and connect where the egress firewall lets it. RLIMIT_AS is not enforced on
  macOS (development). A public deployment should run `BENCHWRAP_JOB_RUNNER=container`; the container still shares
  the host's kernel (a kernel exploit is out of scope here).
- **The lobby's archive check** runs with the configured runner too (an `inspect-archive` job), so with the container
  runner it runs in the intake image. The lobby keeps its own `BENCHWRAP_*` settings from the backends it starts:
  set `BENCHWRAP_JOB_RUNNER` (and `BENCHWRAP_JOB_*`) in the lobby's environment for the archive check, and in the
  catalog's `[backend.env]` for the importers.
- **The display name and the client id prove nothing.** Anyone can claim any name. A client id in local storage is
  lost with the browser's site data (the model then belongs to nobody but the operator) and can be copied from the
  browser that holds it.
- **Disk use grows inside a running model.** The disk cap is checked when a model is made. A model that grows while
  people work in it is bounded only by the instance's own limits and the operator.
- **Visible to all.** Every made model is listed for every visitor (this is a sandbox). Anything confidential in an
  upload is public there; the lobby says so, it cannot prevent it.
- **Detection is advisory.** The tool and version come from the files' own declarations (`.afm`, namespaces). A
  project that lies about its version gets the image it claims; the tool may then refuse it ("Wrong model version").
