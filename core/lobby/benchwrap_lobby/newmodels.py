# SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
#
# SPDX-License-Identifier: Apache-2.0

""""New model": models the visitors make in the lobby (the "+" card), each its own instance, kept until deleted.

A model is made from a catalog [[template]]: a project archive (.zip; the tool image comes from the [[tool]] entries
that match the project's tool and version) or an importer plugin of the backend (a PDF, or a published document the
importer offers). The lobby checks the upload (archive.py), records the model in $BENCHWRAP_STATE/models.json (id,
title, owner, tool, image, how it was made: it survives a lobby restart), keeps the upload in state/uploads/ and starts
the model's instance as an empty session (catalog empty = true) with that one importer. Once the instance is up it
hands the upload to the backend's importer (POST /api/importers/<id>/jobs, as the workbench's "New model from…" does)
and follows the job (GET /api/importers/job), mirroring its stages into the model's steps (the card and the workbench
show them); then the upload is deleted.

Owner: there are no accounts. The model belongs to the browser that made it: the lobby's client id (X-Client-Id, kept
in the browser's local storage), stored hashed, with the display name given (shown on the card). The owner may delete
it; so may the operator (benchwrap-demo delete <id>, which leaves a request file in state/requests/ that the lobby
carries out). Deleting stops the instance and removes its work directory, the upload and the record.

A made model's instance follows the usual rules (the max-instances limit, the idle stop) except retention: its work is
kept until it is deleted (no BENCHWRAP_RETAIN, BENCHWRAP_MAX_AGE or BENCHWRAP_RETAIN_MAX), and a join resumes it.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import time
import urllib.parse

import httpx

from .config import Model, Template, Tool

log = logging.getLogger("benchwrap.lobby")

MODELS = "models.json"  # in the state directory: {"version": 1, "models": [record, …]}
CLIENT_RE = re.compile(r"[A-Za-z0-9_-]{8,128}")
#: the steps of a model's making, in order (the import's own stages are mirrored into import / open / diagrams)
STEPS = (("upload", "Upload"), ("checks", "Checks"), ("detect", "Tool and version"), ("start", "Starting the tool"),
         ("import", "Import"), ("open", "Opening"), ("diagrams", "Diagrams"))
CREATING, READY, FAILED = "creating", "ready", "failed"
#: a model whose making failed: its instance and work are gone at once; its card says why for this long, then it goes
FAILED_KEEP = 600.0
AUDIT = "audit.jsonl"  # in the lobby's log directory: one JSON line per upload, refusal, model made, deletion


class CreateFailed(Exception):
    pass


def owner_key(client: str | None) -> str | None:
    """What the record keeps of the client id that made a model (not the id itself)."""
    if not client or not CLIENT_RE.fullmatch(client):
        return None
    return hashlib.sha256(f"benchwrap-lobby-owner:{client}".encode()).hexdigest()[:32]


def slug(title: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")
    return s[:28].strip("-") or "model"


def model_of(rec: dict, s) -> Model:
    """The instance definition of a made model (an empty session with its one importer)."""
    env = {**(rec.get("env") or {}),
           # the backend takes the upload from the lobby (a file parameter in a public sandbox)
           "BENCHWRAP_IMPORT_UPLOADS": "1", "BENCHWRAP_IMPORT_MAX_UPLOAD": str(s.upload_limit),
           "BENCHWRAP_ARCHIVE_MAX": str(s.archive_max), "BENCHWRAP_ARCHIVE_FILES": str(s.archive_files),
           "BENCHWRAP_ARCHIVE_RATIO": str(s.archive_ratio)}
    return Model(id=rec["id"], title=rec["title"], tool=rec["tool"], tool_version=rec.get("toolVersion"),
                 description=rec.get("description") or "", image=rec["image"], source=None, model="", project="model",
                 mode=rec.get("mode"), memory=rec.get("memory") or "2g", cpus=rec.get("cpus"), history=True, env=env,
                 podman_args=list(rec.get("podmanArgs") or []), download=True, importers=[rec["importer"]],
                 importer_labels={}, empty=True, share=False, listed=True, dynamic=True)


class NewModels:
    """Mixed into instances.Manager: the records, the making, deleting, and what the "+" card offers."""

    # ------------------------------------------------------------ records

    def _load_records(self) -> dict[str, dict]:
        p = self.s.state / MODELS
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
            recs = d.get("models") if isinstance(d, dict) else None
        except FileNotFoundError:
            return {}
        except (OSError, ValueError) as e:
            log.error("%s unreadable (%s): no made models loaded", p, e)
            return {}
        out = {}
        for r in recs or []:
            if isinstance(r, dict) and isinstance(r.get("id"), str) and r.get("image") and r.get("importer"):
                out[r["id"]] = r
        return out

    def save_records(self) -> None:
        p = self.s.state / MODELS
        tmp = p.with_name(MODELS + ".tmp")
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp.write_text(json.dumps({"version": 1, "models": list(self.records.values())}, indent=1), encoding="utf-8")
        tmp.replace(p)

    def made_count(self) -> int:
        """Stored made models (not the cards of failed ones, which go by themselves)."""
        return sum(1 for r in self.records.values() if (r.get("creation") or {}).get("state") != FAILED)

    def made_disk(self) -> int:
        """Bytes the made models take: their work directories and the held uploads."""
        total = 0
        for d in [self.work_dir(mid) for mid in self.records] + [self.uploads_dir]:
            for root, _dirs, files in os.walk(d):
                for f in files:
                    try:
                        total += os.lstat(os.path.join(root, f)).st_size
                    except OSError:
                        pass
        return total

    def audit(self, event: str, **fields) -> None:
        """One structured line per upload, refusal, model made, deletion: in the lobby's log and in logs/audit.jsonl
        (rotated by size like the backend logs, deleted after BENCHWRAP_LOG_RETAIN with them)."""
        rec = {"at": _iso(time.time()), "event": event, **{k: v for k, v in fields.items() if v is not None}}
        line = json.dumps(rec, ensure_ascii=False)
        log.info("audit %s", line)
        try:
            self.log_dir.mkdir(parents=True, exist_ok=True)
            p = self.log_dir / AUDIT
            if self.s.log_max and p.exists() and p.stat().st_size > self.s.log_max:
                for i in range(max(1, self.s.log_keep) - 1, 0, -1):
                    src = p.with_name(f"{AUDIT}.{i}")
                    if src.exists():
                        src.replace(p.with_name(f"{AUDIT}.{i + 1}"))
                p.replace(p.with_name(f"{AUDIT}.1"))
            with open(p, "a", encoding="utf-8") as f:
                f.write(line + "\n")
        except OSError as e:
            log.warning("audit log: %s", e)

    def owns(self, rec: dict, client: str | None) -> bool:
        key = owner_key(client)
        return bool(key) and secrets.compare_digest(key, rec.get("owner") or "")

    # ------------------------------------------------------------ the "+" card

    def new_info(self) -> dict | None:
        """What the "+" card and its dialog offer: the templates (an importer's choice parameters as its backend
        reported them), the tools a project archive may be opened with, the limits, and whether a model can be made
        now (else why: disabled | capacity | models)."""
        cat = self.catalog
        if not cat.templates:
            return None
        learned = self._learned("_all")
        known = {x.get("id"): x for x in learned if isinstance(x, dict)}
        templates = []
        for t in cat.templates:
            d = {"id": t.id, "kind": t.kind, "label": t.label, "description": t.description, "accept": t.accept,
                 "importer": t.importer, **({"phrase": t.phrase} if t.phrase else {})}
            if t.kind == "project":
                d["tools"] = [{"label": x.label, "tool": x.tool, **({"toolVersion": x.tool_version} if x.tool_version else {})}
                              for x in cat.tools]
            else:
                tool = cat.tool_named(t.tool)
                if tool:
                    d["tools"] = [{"label": tool.label, "tool": tool.tool,
                                   **({"toolVersion": tool.tool_version} if tool.tool_version else {})}]
                info = known.get(t.importer) or {}
                if info.get("label"):
                    d["importerLabel"] = info["label"]
                if info.get("params") and t.choices:
                    d["params"] = info["params"]
            templates.append(d)
        reason = None
        if not self.enabled():
            reason = "disabled"
        elif self.made_count() >= self.s.models_max:
            reason = "models"
        elif self.running_count() >= self.s.max_instances:
            reason = "capacity"
        return {"templates": templates, "maxUpload": self.s.upload_limit, "count": self.made_count(),
                "max": self.s.models_max, "available": reason is None, **({"reason": reason} if reason else {})}

    def describe_made(self, inst, d: dict, client: str | None) -> None:
        """A made model's extra fields on its lobby entry."""
        rec = self.records.get(inst.model.id)
        if not rec:
            return
        c = rec.get("creation") or {}
        d.update({"dynamic": True, "owner": rec.get("ownerName") or None, "createdAt": rec.get("createdAt"),
                  "source": rec.get("source") or None, "detected": rec.get("detected") or None,
                  "template": rec.get("template"), "mine": self.owns(rec, client)})
        out = {"state": c.get("state") or READY}
        if out["state"] != READY:
            out["steps"] = c.get("steps") or []
            if c.get("error"):
                out["error"] = c["error"]
        d["creation"] = out

    # ------------------------------------------------------------ making one

    def new_id(self, title: str) -> str:
        base = slug(title)
        for _ in range(50):
            mid = f"{base}-{secrets.token_hex(2)}"
            if mid not in self.instances and mid not in self.catalog.models and mid not in self.records:
                return mid
        raise CreateFailed("no free model id")

    def create(self, *, template: Template, tool: Tool, title: str, owner: str | None, owner_name: str | None,
               upload: Path | None, upload_name: str | None, params: dict, source: str, detected: dict | None,
               detected_label: str | None, checks: str, sha256: str | None = None, size: int | None = None) -> "object":
        """Record a new model, start its instance and its making (in the background); returns the instance."""
        mid = self.new_id(title)
        kept_upload = None
        if upload:
            self.uploads_dir.mkdir(parents=True, exist_ok=True)
            kept_upload = self.uploads_dir / f"{mid}{''.join(upload.suffixes[-1:])[:10]}"
            upload.replace(kept_upload)
        now = time.time()
        steps = [{"id": sid, "label": label, "status": "pending"} for sid, label in STEPS]
        rec = {"id": mid, "title": title[:120], "template": template.id, "importer": template.importer,
               "tool": tool.tool, "toolId": tool.id, "toolVersion": tool.tool_version, "toolLabel": tool.label,
               "image": tool.image, "memory": tool.memory, "cpus": tool.cpus, "mode": tool.mode,
               "env": tool.env, "podmanArgs": tool.podman_args, "owner": owner, "ownerName": (owner_name or "")[:80],
               "createdAt": _iso(now), "source": source[:240], "detected": detected_label,
               "description": f"Made from {source[:200]}" + (f" by {owner_name[:60]}" if owner_name else ""),
               "creation": {"state": CREATING, "steps": steps, "upload": kept_upload.name if kept_upload else None,
                            "uploadName": upload_name, "params": params, "handedOff": False, "titleGiven": False},
               "inspect": detected, "sha256": sha256, "size": size}
        self.records[mid] = rec
        self._step(rec, "upload", "done", f"{upload_name} · {_mb(kept_upload)}" if kept_upload else source[:120])
        self._step(rec, "checks", "done", checks)
        self._step(rec, "detect", "done", f"{detected_label} → {tool.label}" if detected_label else tool.label)
        self._step(rec, "start", "pending", label=f"Starting {tool.label}")
        self.save_records()
        inst = self._instance(model_of(rec, self.s))
        self.instances[mid] = inst
        self.join(inst)  # starting now: it counts against the instance limit from this moment
        self._creating[mid] = asyncio.create_task(self._make(inst))
        log.info("new model id=%s template=%s tool=%s image=%s source=%r", mid, template.id, tool.id, tool.image,
                 source[:80])
        return inst

    def _step(self, rec: dict, sid: str, status: str, message: str | None = None, counts: dict | None = None,
              label: str | None = None) -> None:
        for st in rec["creation"]["steps"]:
            if st["id"] == sid:
                st["status"] = status
                if message is not None:
                    st["message"] = message[:300]
                if counts is not None:
                    st["counts"] = counts
                if label:
                    st["label"] = label
                if status == "running" and "since" not in st:
                    st["since"] = _iso(time.time())
                return

    async def _make(self, inst) -> None:
        mid = inst.model.id
        rec = self.records.get(mid)
        if rec is None:
            return
        c = rec["creation"]
        upload = self.uploads_dir / c["upload"] if c.get("upload") else None
        try:
            if not self.enabled():
                raise CreateFailed("the sandbox was switched off")
            self._step(rec, "start", "running", "starting the container")
            t0 = time.monotonic()
            if inst.state not in ("starting", "running"):
                self.join(inst)
            while inst.state != "running":
                if inst.state in ("error", "stopped"):
                    raise CreateFailed(f"the tool did not start: {inst.error or inst.state}")
                await asyncio.sleep(0.5)
            self._step(rec, "start", "done", f"up in {time.monotonic() - t0:.0f} s")
            self.save_records()
            if upload is not None and not upload.is_file():
                raise CreateFailed("the upload is gone (the lobby restarted while the model was being made)")
            self._step(rec, "import", "running", "handing it to the importer")
            await self._hand_off(inst, rec, upload)
            c["handedOff"] = True
            self.save_records()
            job = await self._follow(inst, rec)
            if (job or {}).get("state") != "done":
                raise CreateFailed((job or {}).get("error") or f"the import ended: {(job or {}).get('state') or 'unknown'}")
            await self._count_diagrams(inst, rec)
            meta = job.get("meta") or {}
            if not c.get("titleGiven") and isinstance(meta.get("title"), str) and meta["title"].strip():
                rec["title"] = " ".join(meta["title"].split())[:120]
                inst.model.title = rec["title"]
            for sid in ("import", "open", "diagrams"):
                st = next(x for x in c["steps"] if x["id"] == sid)
                if st["status"] in ("pending", "running"):
                    self._step(rec, sid, "done" if st["status"] == "running" else "skipped")
            c["state"] = READY
            c.pop("error", None)
            log.info("new model id=%s ready (%s)", mid, job.get("model"))
            self.audit("model-ready", id=mid, model=job.get("model"), title=rec["title"])
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001 - the card says what went wrong
            msg = str(e) if isinstance(e, CreateFailed) else f"{type(e).__name__}: {e}"
            log.warning("new model id=%s failed: %s", mid, msg)
            if mid in self.records:
                c["state"], c["error"], c["failedAt"] = FAILED, msg[:500], time.time()
                for st in c["steps"]:
                    if st["status"] == "running":
                        st["status"] = "failed"
                self.audit("create-failed", id=mid, reason=msg[:300])
                # no half-made model: the instance and its work go now; the card says why for a while (expire_failed)
                self._creating.pop(mid, None)
                inst.start_after_stop = False
                if inst.state in ("starting", "running", "stopping") or inst.proc:
                    await self.stop(inst, "making it failed", keep=False)
                work = self.work_dir(mid)
                if work.exists():
                    await asyncio.to_thread(shutil.rmtree, work, True)
        finally:
            if mid in self.records:
                if c.get("state") != CREATING or c.get("handedOff"):
                    if upload is not None:
                        upload.unlink(missing_ok=True)
                    c["upload"] = None
                self.save_records()
            self._creating.pop(mid, None)

    async def _hand_off(self, inst, rec: dict, upload: Path | None) -> None:
        """The upload (or the chosen parameters) to the backend's importer, as the workbench's "New model from…"."""
        backend = f"http://127.0.0.1:{inst.backend_port}"
        c = rec["creation"]
        r = await self.http.get(f"{backend}/api/importers", timeout=30)
        items = (r.json() or {}).get("importers") if r.status_code == 200 else None
        imp = next((x for x in items or [] if isinstance(x, dict) and x.get("id") == rec["importer"]), None)
        if imp is None:
            raise CreateFailed(f"the importer {rec['importer']!r} is not installed in this sandbox's backend")
        tpl = self.catalog.template(rec["template"])
        headers = {"X-Client-Id": f"lobby-new-{rec['id']}"[:128]}
        if rec.get("ownerName"):
            headers["X-User"] = urllib.parse.quote(rec["ownerName"])
        params = dict(c.get("params") or {})
        url = f"{backend}/api/importers/{urllib.parse.quote(rec['importer'], safe='')}/jobs"
        if upload is not None:
            fp = (tpl.file_param if tpl else None) or next((p["id"] for p in imp.get("params") or []
                                                           if isinstance(p, dict) and p.get("type") == "file"), None)
            if not fp:
                raise CreateFailed(f"the importer {rec['importer']!r} takes no file")
            body = await asyncio.to_thread(upload.read_bytes)
            headers.update({"Content-Type": "application/octet-stream",
                            "X-Upload-Name": urllib.parse.quote(c.get("uploadName") or upload.name)})
            r = await self.http.post(url, params={"file": fp, "params": json.dumps(params)}, content=body,
                                     headers=headers, timeout=300)
        else:
            r = await self.http.post(url, json={"params": params}, headers=headers, timeout=60)
        if r.status_code >= 400:
            try:
                detail = r.json().get("detail") or r.text
            except ValueError:
                detail = r.text
            raise CreateFailed(f"the importer refused it: {str(detail)[:300]}")

    async def _follow(self, inst, rec: dict) -> dict | None:
        """Poll the backend's job until it ends, its stages mirrored into the steps (and kept as activity)."""
        backend = f"http://127.0.0.1:{inst.backend_port}"
        job = None
        misses = 0
        while True:
            await asyncio.sleep(1)
            if inst.state != "running":
                raise CreateFailed("the instance stopped during the import")
            inst.touch()
            try:
                r = await self.http.get(f"{backend}/api/importers/job", timeout=20)
                job = r.json().get("job") if r.status_code == 200 else None
                misses = 0
            except (httpx.HTTPError, ValueError, AttributeError):
                misses += 1
                if misses > 30:
                    raise CreateFailed("the backend stopped answering during the import") from None
                continue
            if isinstance(job, dict):
                self._mirror(rec, job)
                if job.get("finished") is not None:
                    return job

    def _mirror(self, rec: dict, job: dict) -> None:
        events = [e for e in job.get("events") or [] if isinstance(e, dict)]
        rec["creation"]["stages"] = [{k: e[k] for k in ("stage", "status", "phase", "message", "counts") if k in e}
                                     for e in events][-300:]
        for sid, phase in (("import", "run"), ("open", "open"), ("diagrams", "post")):
            evs = [e for e in events if e.get("phase") == phase]
            if not evs:
                continue
            running = [e for e in evs if e.get("status") == "running"]
            failed = [e for e in evs if e.get("status") == "failed"]
            last = (running or evs)[-1]
            status = "failed" if failed else "running" if running else "done"
            counts = last.get("counts") if status != "running" else None
            if phase == "post" and len(evs) > 1:
                # several stages (one per diagram, say): their progress; a stage's own counts are not the step's (the
                # final count comes from the model when the job is done: _count_diagrams)
                done = sum(1 for e in evs if e.get("status") in ("done", "warning"))
                msg = f"{last.get('stage')} · {done} of {len(evs)} done"
                counts = None
            else:
                msg = str(last.get("stage") or "") + (f": {last['message']}" if last.get("message") else "")
            self._step(rec, sid, status, msg.split("\n")[0][:300], counts)

    async def _count_diagrams(self, inst, rec: dict) -> None:
        """The made model's diagrams and tables as the backend lists them, once the job is done: the Diagrams step's
        final count (whatever stages the importer reported)."""
        try:
            r = await self.http.get(f"http://127.0.0.1:{inst.backend_port}/api/diagrams", timeout=60)
            items = r.json() if r.status_code == 200 else None
        except (httpx.HTTPError, ValueError):
            return
        items = items.get("diagrams") if isinstance(items, dict) else items
        if not isinstance(items, list):
            return
        diagrams = sum(1 for d in items if isinstance(d, dict) and d.get("diagram", True))
        tables = len(items) - diagrams
        st = next(x for x in rec["creation"]["steps"] if x["id"] == "diagrams")
        st["counts"] = {"diagrams": diagrams, **({"tables": tables} if tables else {})}
        st["message"] = f"{diagrams} diagram{'s' if diagrams != 1 else ''}" + (f", {tables} table{'s' if tables != 1 else ''}" if tables else "")

    # ------------------------------------------------------------ deleting

    async def delete(self, mid: str, why: str) -> bool:
        rec = self.records.get(mid)
        if rec is None:
            return False
        log.info("delete id=%s (%s)", mid, why)
        task = self._creating.pop(mid, None)
        if task and not task.done():
            task.cancel()
            try:
                await task
            except BaseException:  # noqa: BLE001
                pass
        inst = self.instances.get(mid)
        if inst is not None:
            inst.start_after_stop = False
            if inst.state in ("starting", "running", "stopping") or inst.proc:
                await self.stop(inst, f"deleted ({why})", keep=False)
            inst.start_after_stop = False
        work = self.work_dir(mid)
        if work.exists():
            await asyncio.to_thread(shutil.rmtree, work, True)
        c = rec.get("creation") or {}
        if c.get("upload"):
            (self.uploads_dir / c["upload"]).unlink(missing_ok=True)
        (self.importers_dir / f"{mid}.json").unlink(missing_ok=True)
        (self.run_dir / f"{mid}.json").unlink(missing_ok=True)
        self.records.pop(mid, None)
        self.instances.pop(mid, None)
        self._shared_cache.pop(mid, None)
        self.save_records()
        self.audit("delete", id=mid, by=why, title=rec.get("title"), owner=rec.get("ownerName") or None)
        return True

    async def expire_failed(self, now: float | None = None) -> None:
        now = time.time() if now is None else now
        for mid, rec in list(self.records.items()):
            c = rec.get("creation") or {}
            if c.get("state") == FAILED and now - float(c.get("failedAt") or 0) > FAILED_KEEP:
                await self.delete(mid, "failed, expired")

    async def operator_requests(self) -> None:
        """benchwrap-demo delete <id>: a request file state/requests/delete-<id>; done = the file is gone."""
        d = self.requests_dir
        if not d.is_dir():
            return
        for f in sorted(d.glob("delete-*")):
            mid = f.name[len("delete-"):]
            ok = await self.delete(mid, "operator") if mid in self.records else False
            if not ok:
                log.warning("operator delete %s: no such made model", mid)
            f.unlink(missing_ok=True)

    # ------------------------------------------------------------ after a lobby restart

    async def resume_making(self) -> None:
        """Models whose making a lobby restart interrupted: made again from the kept upload if the import had not
        started; marked ready when the import finished all the same; else failed."""
        for mid, rec in list(self.records.items()):
            c = rec.get("creation") or {}
            if c.get("state") != CREATING:
                continue
            inst = self.instances.get(mid)
            if inst is None:
                continue
            upload = self.uploads_dir / c["upload"] if c.get("upload") else None
            if not c.get("handedOff") and (upload is None or upload.is_file()) and self.enabled():
                log.info("new model id=%s: making it again after a lobby restart", mid)
                self._creating[mid] = asyncio.create_task(self._make(inst))
            elif self._has_model(self.work_dir(mid), inst.model):
                c["state"] = READY
            else:
                c["state"], c["error"] = FAILED, "the lobby restarted while this model was being made: try again"
                c["failedAt"] = time.time()
                for st in c.get("steps") or []:
                    if st.get("status") == "running":
                        st["status"] = "failed"
                work = self.work_dir(mid)
                if work.exists():
                    shutil.rmtree(work, True)
                if c.get("upload"):
                    (self.uploads_dir / c["upload"]).unlink(missing_ok=True)
                    c["upload"] = None
        self.save_records()

    # ------------------------------------------------------------ the backend's importers, for the "+" dialog

    async def discover_importers(self) -> None:
        """Run the backend's importer listing once (labels, choice parameters) into importers/_all.json."""
        if not self.catalog.templates or not self.s.importers_cmd:
            return
        base = {k: v for k, v in os.environ.items() if not k.startswith("BENCHWRAP_")}
        base.pop("VIRTUAL_ENV", None)
        env = {**base, **self.catalog.backend_env}
        try:
            p = await asyncio.to_thread(subprocess.run, self.s.importers_cmd, cwd=self.s.backend_cwd, env=env,
                                        capture_output=True, text=True, timeout=300)
            line = next((x for x in reversed(p.stdout.splitlines()) if x.startswith("{")), "")
            items = json.loads(line).get("importers") if line else None
        except (OSError, ValueError, subprocess.SubprocessError, AttributeError) as e:
            log.warning("importer listing failed: %s", e)
            return
        if not isinstance(items, list):
            log.warning("importer listing: no JSON (exit %s): %s", p.returncode, (p.stderr or "")[-300:])
            return
        self._remember_importers(items)
        log.info("importers installed in the backend: %s", ", ".join(str(x.get("id")) for x in items
                                                                    if isinstance(x, dict)) or "none")


def _iso(t: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t))


def _mb(p: Path | None) -> str:
    try:
        n = p.stat().st_size if p else 0
    except OSError:
        n = 0
    return f"{n / 1048576:.1f} MB" if n >= 100 * 1024 else f"{max(1, round(n / 1024))} KB"
