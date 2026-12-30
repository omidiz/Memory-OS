"""Bring the index in line with the watched folders. Only reads the user's files."""

from __future__ import annotations

import contextlib
import hashlib
import os
import sqlite3
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path

from PIL import Image

from memory_os import library
from memory_os.config import Paths
from memory_os.db import transaction
from memory_os.ingest import documents, media
from memory_os.ingest.dates import taken_at

IMAGES = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".gif", ".tif", ".tiff"}
KINDS = {
    **dict.fromkeys(IMAGES, "image"),
    **dict.fromkeys(documents.EXTENSIONS, "document"),
    **dict.fromkeys(media.VIDEO, "video"),
    **dict.fromkeys(media.AUDIO, "audio"),
}
# Full of text files that nobody means to search for.
SKIPPED_FOLDERS = {"node_modules", "__pycache__", "venv", "site-packages"}


@dataclass
class ScanReport:
    added: int = 0  # files never seen before
    removed: int = 0  # paths that no longer exist
    unreadable: list[str] = field(default_factory=list)


def scan(conn: sqlite3.Connection, paths: Paths) -> ScanReport:
    """All folders are read before anything is removed, so a file moved between folders keeps its index entry."""
    report = ScanReport()
    excluded = library.excluded(conn)
    seen: set[str] = set()
    trusted: list[Path] = []  # folders read completely; only there does "not seen" mean "deleted"
    for folder in library.folders(conn):
        if not folder.is_dir():  # for example an unplugged drive: keep what is known about it
            report.unreadable.append(str(folder))
            continue
        errors: list[OSError] = []
        for path in _files(folder, excluded, errors):
            seen.add(str(path))
            try:
                report.added += _record(conn, path)
            except OSError as error:
                errors.append(error)
        if errors:
            report.unreadable += [str(e.filename or folder) for e in errors]
        else:
            trusted.append(folder)
    gone = [
        row["path"]
        for row in conn.execute("SELECT path FROM locations")
        if row["path"] not in seen and any(Path(row["path"]).is_relative_to(f) for f in trusted)
    ]
    library.remove_locations(conn, paths, gone)
    report.removed = len(gone)
    return report


def _files(folder: Path, excluded: set[str], errors: list[OSError]) -> Iterator[Path]:
    for root, dirs, files in os.walk(folder, onerror=errors.append):
        base = Path(root)
        dirs[:] = [
            d
            for d in dirs
            if not d.startswith(".") and d not in SKIPPED_FOLDERS and str(base / d) not in excluded
        ]
        for name in files:
            path = base / name
            if (
                not name.startswith(".")
                and path.suffix.lower() in KINDS
                and str(path) not in excluded
                and not path.is_symlink()
            ):
                yield path


def _record(conn: sqlite3.Connection, path: Path) -> bool:
    """Store the path; returns whether its content is new."""
    stat = path.stat()
    known = conn.execute(
        "SELECT size, mtime_ns FROM locations WHERE path = ?", (str(path),)
    ).fetchone()
    if known and (known["size"], known["mtime_ns"]) == (stat.st_size, stat.st_mtime_ns):
        return False
    with path.open("rb") as file:
        sha256 = hashlib.file_digest(file, "sha256").hexdigest()
    row = conn.execute(
        "SELECT id, taken_at, date_source FROM assets WHERE sha256 = ?", (sha256,)
    ).fetchone()
    date, source = _date(path, stat.st_mtime)
    with transaction(conn):
        if row is None:
            asset_id = conn.execute(
                "INSERT INTO assets (sha256, kind, taken_at, date_source) VALUES (?, ?, ?, ?)",
                (sha256, KINDS[path.suffix.lower()], date, source),
            ).lastrowid
        else:
            asset_id = row["id"]
            # A copy can only tell something new through a better source or an older modification time.
            order = ("exif", "filename", "mtime")
            if (order.index(source), date) < (order.index(row["date_source"]), row["taken_at"]):
                conn.execute(
                    "UPDATE assets SET taken_at = ?, date_source = ? WHERE id = ?",
                    (date, source, asset_id),
                )
        conn.execute(
            "INSERT OR REPLACE INTO locations (path, asset_id, size, mtime_ns) VALUES (?, ?, ?, ?)",
            (str(path), asset_id, stat.st_size, stat.st_mtime_ns),
        )
    return row is None


def _date(path: Path, mtime: float) -> tuple[str, str]:
    kind, date = KINDS[path.suffix.lower()], None
    with contextlib.suppress(Exception):  # a damaged file, which the worker reports
        if kind == "image":
            with Image.open(path) as image:
                date = taken_at(path, image, mtime)
        elif kind != "document":
            date = taken_at(path, None, mtime, recorded=media.Media(path).recorded_at())
    day, source = date or taken_at(path, None, mtime)
    return day.isoformat(), source
