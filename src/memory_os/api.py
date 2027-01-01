"""The local web app. It shows private files, so other web pages and other users must not reach it:

* it listens on 127.0.0.1 only;
* the Host header must be ours, which stops DNS rebinding;
* everything needs a session cookie, given only to who opens the link printed by `memory-os serve`;
* requests that change something must also come from our own origin.
"""

import io
import json
import secrets
import sqlite3
import subprocess
import sys
from collections.abc import Callable, Iterator
from datetime import date
from enum import Enum
from pathlib import Path
from typing import Annotated, Literal

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, PlainTextResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from memory_os import library
from memory_os.engine import Engine
from memory_os.ingest import documents, media
from memory_os.ingest.worker import THUMB_SIDE
from memory_os.models import hub
from memory_os.query_dates import Period
from memory_os.search import categories, duplicates, service
from memory_os.search.query import snippet

STATIC = Path(__file__).parent / "static"
HEADERS = {
    "Content-Security-Policy": "default-src 'self'; object-src 'none'; frame-ancestors 'none'; base-uri 'none'",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Cross-Origin-Resource-Policy": "same-origin",
}
MEDIA_TYPES = {
    ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".webp": "image/webp",
    ".bmp": "image/bmp", ".gif": "image/gif", ".tif": "image/tiff", ".tiff": "image/tiff",
    ".pdf": "application/pdf",
    # What browsers can play. They judge by the content, and refuse to try "video/quicktime".
    ".mp4": "video/mp4", ".m4v": "video/mp4", ".mov": "video/mp4", ".webm": "video/webm",
    ".mkv": "video/webm", ".3gp": "video/3gpp",
    ".mp3": "audio/mpeg", ".m4a": "audio/mp4", ".aac": "audio/aac", ".ogg": "audio/ogg", ".oga": "audio/ogg",
    ".opus": "audio/ogg", ".wav": "audio/wav", ".flac": "audio/flac",
}  # fmt: skip


Category = Enum("Category", {name: name for name in categories.CATEGORIES}, type=str)


class FolderIn(BaseModel):
    path: str


class SiteIn(BaseModel):
    site: Annotated[str, Field(max_length=500)]


def create_app(
    engine: Engine, token: str, port: int, on_quit: Callable[[], None] | None = None
) -> FastAPI:
    app = FastAPI(title="Memory OS", docs_url=None, redoc_url=None, openapi_url=None)
    hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
    origins = {f"http://{host}" for host in hosts}
    cookie = f"memory_os_{port}"  # cookies are shared between ports

    def valid(value: str | None) -> bool:
        return value is not None and secrets.compare_digest(value.encode(), token.encode())

    @app.middleware("http")
    async def guard(request: Request, call_next):
        if request.headers.get("host") not in hosts:
            return PlainTextResponse("Unknown host", 421)
        if request.url.path == "/" and valid(request.query_params.get("token")):
            response = RedirectResponse(
                "/", 303
            )  # takes the token out of the address bar and history
            response.set_cookie(cookie, token, httponly=True, samesite="strict")
            return response
        if not valid(request.cookies.get(cookie)):
            return PlainTextResponse("Open the link printed by `memory-os serve`.", 401)
        if request.method not in ("GET", "HEAD") and request.headers.get("origin") not in origins:
            return PlainTextResponse("Wrong origin", 403)
        response = await call_next(request)
        response.headers.update(HEADERS)
        return response

    def connection() -> Iterator[sqlite3.Connection]:
        conn = engine.connect()
        try:
            yield conn
        finally:
            conn.close()

    Conn = Annotated[sqlite3.Connection, Depends(connection)]

    def sha_of(conn: sqlite3.Connection, asset_id: int) -> str:
        row = conn.execute("SELECT sha256 FROM assets WHERE id = ?", (asset_id,)).fetchone()
        if row is None:
            raise HTTPException(404)
        return row["sha256"]

    def file_of(conn: sqlite3.Connection, asset_id: int) -> Path:
        """Only files in the index can be opened: the caller names an id, never a path."""
        if path := library.file_of(conn, asset_id):
            return path
        raise HTTPException(404, "The file is no longer there")

    def chosen(
        conn: Conn,
        start: date | None = None,
        end: date | None = None,
        kind: Literal["image", "document", "video", "audio", "page"] | None = None,
        category: Category | None = None,
    ) -> service.Filter:
        period = Period(start or date.min, end or date.max) if start or end else None
        members = (
            engine.categories.members(conn, engine.looks)[category.value] if category else None
        )
        return service.Filter(period, kind, None if members is None else frozenset(members))

    Chosen = Annotated[service.Filter, Depends(chosen)]

    def card(conn: sqlite3.Connection, asset_id: int, part_id: int | None = None) -> dict:
        item = library.describe(conn, asset_id, part_id)
        if item is None:
            raise HTTPException(404)
        return {**item, "thumb": engine.paths.thumb(sha_of(conn, asset_id)).is_file()}

    @app.get("/api/search")
    def search(
        conn: Conn,
        only: Chosen,
        q: Annotated[str, Query(max_length=500)] = "",
        limit: Annotated[int, Query(ge=1, le=200)] = 60,
        offset: Annotated[int, Query(ge=0, le=100_000)] = 0,
    ) -> dict:
        if not q.strip():
            return {
                "period": None,
                "kind": None,
                "items": [card(conn, i) for i in service.recent(conn, only, limit, offset=offset)],
            }
        results = service.search(conn, engine, q, only=only, limit=offset + limit)
        period = results.query.period
        return {
            "period": {"start": period.start, "end": period.end} if period else None,
            "kind": results.query.kind,
            "items": [
                {
                    **item,
                    "in_period": hit.in_period,
                    "time": hit.time,
                    "snippet": snippet(item["text"], hit.matched) if hit.part_id else [],
                }
                for hit in results.hits[offset:]
                if (item := card(conn, hit.asset_id, hit.part_id))
            ],
        }

    @app.get("/api/timeline")
    def timeline(conn: Conn, only: Chosen) -> list[dict]:
        return service.timeline(conn, only)

    @app.get("/api/duplicates")
    def duplicate_groups(conn: Conn) -> list[list[dict]]:
        """Only shows them: nothing here deletes a file."""
        groups = duplicates.groups(conn, engine.looks)[:200]
        size = "SELECT max(size) FROM locations WHERE asset_id = ?"
        return [
            [{**card(conn, i), "size": conn.execute(size, (i,)).fetchone()[0]} for i in g]
            for g in groups
        ]

    @app.get("/api/assets/{asset_id}/categories")
    def categories_of(conn: Conn, asset_id: int) -> list[str]:
        sha_of(conn, asset_id)
        members = engine.categories.members(conn, engine.looks)
        return [name for name, assets in members.items() if asset_id in assets]

    @app.put("/api/assets/{asset_id}/categories/{category}", status_code=204)
    def correct(conn: Conn, asset_id: int, category: Category, member: bool) -> None:
        sha_of(conn, asset_id)
        categories.correct(conn, asset_id, category.value, member)

    @app.get("/api/assets/{asset_id}/similar")
    def similar(conn: Conn, asset_id: int) -> dict:
        sha_of(conn, asset_id)
        ids = service.similar_to(conn, engine, asset_id)
        return {"period": None, "kind": None, "items": [card(conn, i) for i in ids]}

    @app.get("/api/assets/{asset_id}/thumb")
    def thumb(conn: Conn, asset_id: int) -> FileResponse:
        path = engine.paths.thumb(sha_of(conn, asset_id))
        if not path.is_file():
            raise HTTPException(404)
        # Not cached on disk by the browser: `forget` could not reach a copy there.
        return FileResponse(path, media_type="image/webp", headers={"Cache-Control": "no-store"})

    @app.get("/api/assets/{asset_id}/file")
    def original(conn: Conn, asset_id: int) -> Response:
        path = file_of(conn, asset_id)
        suffix, headers = path.suffix.lower(), {"Cache-Control": "no-store"}
        if suffix in documents.PLAIN:  # as text whatever its encoding, and never as a web page
            return PlainTextResponse(documents.read_plain(path), headers=headers)
        if suffix in MEDIA_TYPES:
            return FileResponse(path, media_type=MEDIA_TYPES[suffix], headers=headers)
        return FileResponse(path, filename=path.name, headers=headers)  # downloaded

    @app.get("/api/assets/{asset_id}/pages/{number}")
    def page(conn: Conn, asset_id: int, number: int) -> Response:
        path = file_of(conn, asset_id)
        if path.suffix.lower() != ".pdf":
            raise HTTPException(404)
        try:
            image = documents.page_image(path, number)
        except documents.DocumentError as error:
            raise HTTPException(422, str(error)) from error
        if image is None:
            raise HTTPException(404)
        buffer = io.BytesIO()
        image.save(buffer, "WEBP", quality=85)
        return Response(
            buffer.getvalue(), media_type="image/webp", headers={"Cache-Control": "no-store"}
        )

    @app.get("/api/assets/{asset_id}/frame")
    def frame(
        conn: Conn, asset_id: int, time: Annotated[float, Query(ge=0, le=media.LIMIT)]
    ) -> Response:
        """A small picture of a video at that time."""
        path = file_of(conn, asset_id)
        if path.suffix.lower() not in media.VIDEO:
            raise HTTPException(404)
        try:
            image = media.Media(path).frame(time)
        except (OSError, ValueError, media.MediaError) as error:  # PyAV's errors are among them
            raise HTTPException(422, "The video cannot be read") from error
        if image is None:
            raise HTTPException(404)
        image.thumbnail((THUMB_SIDE, THUMB_SIDE))
        buffer = io.BytesIO()
        image.save(buffer, "WEBP", quality=80)
        return Response(
            buffer.getvalue(), media_type="image/webp", headers={"Cache-Control": "no-store"}
        )

    @app.get("/api/assets/{asset_id}/moments")
    def moments(conn: Conn, asset_id: int) -> dict:
        """Everything in a video or sound file that has a time."""
        sha_of(conn, asset_id)
        scenes = conn.execute(
            "SELECT DISTINCT time FROM scenes WHERE asset_id = ? ORDER BY time", (asset_id,)
        )
        parts = conn.execute(
            "SELECT text, times, spoken FROM parts WHERE asset_id = ? AND times IS NOT NULL",
            (asset_id,),
        )
        lines = [
            {"time": time, "text": line, "spoken": bool(part["spoken"])}
            for part in parts
            for time, line in zip(json.loads(part["times"]), part["text"].splitlines(), strict=True)
        ]
        return {
            "scenes": [row["time"] for row in scenes],
            "lines": sorted(lines, key=lambda line: line["time"]),
        }

    @app.post("/api/assets/{asset_id}/reveal", status_code=204)
    def reveal(conn: Conn, asset_id: int) -> None:
        path = file_of(conn, asset_id)
        if sys.platform == "win32":
            command = f'explorer /select,"{path}"'  # explorer parses its own command line; " cannot be in a name
        elif sys.platform == "darwin":
            command = ["open", "-R", str(path)]
        else:
            command = ["xdg-open", str(path.parent)]
        try:
            subprocess.Popen(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError as error:
            raise HTTPException(501, "No file manager found") from error

    @app.delete("/api/assets/{asset_id}", status_code=204)
    def forget(conn: Conn, asset_id: int) -> None:
        sha_of(conn, asset_id)
        library.forget_assets(conn, engine.paths, [asset_id])

    @app.get("/api/status")
    def status(conn: Conn) -> dict:
        return {
            "folders": [str(f) for f in library.folders(conn)],
            "counts": library.counts(conn),
            "progress": vars(engine.progress),
            "downloading": bool(hub.downloading),
            "can_quit": on_quit is not None,
        }

    @app.post("/api/folders", status_code=204)
    def add_folder(conn: Conn, folder: FolderIn) -> None:
        try:
            library.add_folder(conn, engine.paths, Path(folder.path))
        except ValueError as error:
            raise HTTPException(400, error.args[0]) from error
        engine.index_in_background()

    @app.delete("/api/folders", status_code=204)
    def remove_folder(conn: Conn, folder: FolderIn) -> None:
        library.forget_path(conn, engine.paths, Path(folder.path))

    @app.get("/api/histories")
    def histories(conn: Conn) -> dict:
        return {"browsers": library.histories(conn), "forgotten": library.forgotten_sites(conn)}

    @app.post("/api/histories", status_code=204)
    def add_history(conn: Conn, history: FolderIn) -> None:
        try:
            library.add_history(conn, Path(history.path))
        except ValueError as error:
            raise HTTPException(400, error.args[0]) from error
        engine.index_in_background()

    @app.delete("/api/histories", status_code=204)
    def remove_history(conn: Conn, history: FolderIn) -> None:
        library.remove_history(conn, engine.paths, Path(history.path))
        engine.index_in_background()  # another browser may know some of the same pages

    @app.post("/api/sites/forgotten", status_code=204)
    def forget_site(conn: Conn, body: SiteIn) -> None:
        try:
            library.forget_site(conn, engine.paths, body.site)
        except ValueError as error:
            raise HTTPException(400, error.args[0]) from error

    @app.delete("/api/sites/forgotten", status_code=204)
    def allow_site(conn: Conn, body: SiteIn) -> None:
        library.allow_site(conn, body.site)
        engine.index_in_background()

    @app.post("/api/index", status_code=202)
    def index() -> None:
        engine.index_in_background()

    @app.post("/api/quit", status_code=204)
    def quit_() -> None:
        """Started from a menu, there is no terminal in which to stop it."""
        if on_quit is None:
            raise HTTPException(501)
        on_quit()

    if STATIC.is_dir():
        app.mount("/", StaticFiles(directory=STATIC, html=True))
    return app
