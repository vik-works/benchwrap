# SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
#
# SPDX-License-Identifier: Apache-2.0

"""The built web UI from the backend itself (BENCHWRAP_DIST), for a single-model deployment without the lobby or a
development server in front: the one-container image. A catch-all route, so it is mounted after every API route."""

from __future__ import annotations

import mimetypes
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse, Response


def mount(app: FastAPI, dist: str | Path) -> None:
    root = Path(dist).resolve()

    def index() -> Response:
        p = root / "index.html"
        if p.is_file():
            return FileResponse(p, media_type="text/html", headers={"Cache-Control": "no-cache"})
        return Response("the web UI is not built (BENCHWRAP_DIST has no index.html)", status_code=404,
                        media_type="text/plain")

    @app.get("/{rest:path}", include_in_schema=False)
    async def web_ui(rest: str) -> Response:
        if rest == "api" or rest.startswith("api/"):
            return Response('{"detail":"Not Found"}', status_code=404, media_type="application/json")
        if rest:
            p = (root / rest).resolve()
            if p.is_file() and p.is_relative_to(root):
                cache = "public, max-age=31536000, immutable" if rest.startswith("assets/") else "no-cache"
                return FileResponse(p, media_type=mimetypes.guess_type(p.name)[0], headers={"Cache-Control": cache})
            # a missing asset is a 404, not the app (a stale tab would otherwise parse HTML as script)
            if rest.startswith("assets/") or (Path(rest).suffix and Path(rest).suffix != ".html"):
                return Response("not found", status_code=404, media_type="text/plain")
        return index()
