"""Bring the index in line with the watched folders. Only reads the user's files."""

from __future__ import annotations

import contextlib
import hashlib
import os
import sqlite3
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from PIL import Image

from memory_os import library
from memory_os.config import Paths
from memory_os.db import transaction
from memory_os.ingest import browsers, documents, media
from memory_os.ingest.dates import taken_at
from memory_os.text_fa import tokens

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
        for row in conn.execute("SELECT path FROM locations WHERE source IS NULL")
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


def read_histories(conn: sqlite3.Connection, paths: Paths) -> None:
    """Bring the pages in line with the browsers that are switched on. What a person deleted there disappears here too,
    but what a browser only dropped for its age stays."""
    found: dict[str, tuple[browsers.Visit, str]] = {}
    read: list[str] = []
    for row in conn.execute("SELECT path FROM histories ORDER BY path").fetchall():
        source, error = row["path"], None
        try:
            visits = browsers.read(Path(source), paths.home)
        except (OSError, sqlite3.Error) as problem:  # what is known from it stays
            error = f"{type(problem).__name__}: {problem}"
        else:
            read.append(source)
            for url, visit in visits.items():
                if url not in found or found[url][0].time < visit.time:
                    found[url] = visit, source
        conn.execute("UPDATE histories SET error = ? WHERE path = ?", (error, source))
    if not read:
        return
    with transaction(conn):
        # Read again in here: a person may have switched one off or forgotten a page in the meantime.
        switched_on = {row["path"] for row in conn.execute("SELECT path FROM histories")}
        known = {
            row["path"]: row
            for row in conn.execute(
                """SELECT l.path, l.mtime_ns, l.source, a.sha256 FROM locations l
                   JOIN assets a ON a.id = l.asset_id WHERE l.source IS NOT NULL"""
            )
        }
        excluded = library.excluded(conn)
        sites = library.forgotten_sites(conn)
        changed = set()
        for url, (visit, source) in found.items():
            old, when = known.get(url), int(visit.time.timestamp()) * 10**9
            if old and (old["sha256"], old["mtime_ns"], old["source"]) == (
                visit.sha256,
                when,
                source,
            ):
                continue
            if (
                source in switched_on
                and not {library.page_key(visit.sha256), library.page_key(browsers.hashed(url))}
                & excluded
                and not any(library.in_site(visit.site, site) for site in sites)
            ):
                changed.add(_record_page(conn, visit, source, when))
        for asset_id in changed:
            newest = conn.execute(
                "SELECT max(mtime_ns) FROM locations WHERE asset_id = ?", (asset_id,)
            ).fetchone()[0]
            if newest:  # None: its only address has a new title by now
                day = datetime.fromtimestamp(newest // 10**9).isoformat()
                conn.execute("UPDATE assets SET taken_at = ? WHERE id = ?", (day, asset_id))
    library.remove_locations(conn, paths, _deleted(known, found, read))


def _record_page(conn: sqlite3.Connection, visit: browsers.Visit, source: str, when: int) -> int:
    """Nothing is left to be read, so it is done at once; only its vector is still missing."""
    row = conn.execute("SELECT id FROM assets WHERE sha256 = ?", (visit.sha256,)).fetchone()
    if row:
        asset_id = row["id"]
    else:
        asset_id = conn.execute(
            """INSERT INTO assets (sha256, kind, status, taken_at, date_source)
               VALUES (?, 'page', 'done', ?, 'visit')""",
            (visit.sha256, visit.time.isoformat()),
        ).lastrowid
        text = f"{visit.title}\n{browsers.words_of(visit.url)}"
        part = conn.execute(
            "INSERT INTO parts (asset_id, text) VALUES (?, ?)", (asset_id, text)
        ).lastrowid
        conn.execute(
            "INSERT INTO part_text (rowid, body) VALUES (?, ?)", (part, " ".join(tokens(text)))
        )
    conn.execute(
        "INSERT OR REPLACE INTO locations (path, asset_id, size, mtime_ns, source) VALUES (?, ?, 0, ?, ?)",
        (visit.url, asset_id, when, source),
    )
    return asset_id


def _deleted(
    known: dict[str, sqlite3.Row], found: dict[str, tuple[browsers.Visit, str]], read: list[str]
) -> list[str]:
    fresh = (datetime.now() - browsers.KEPT_BY_BROWSERS).timestamp() * 10**9
    gone = []
    for source in read:
        mine = [row for row in known.values() if row["source"] == source]
        recent = [row["path"] for row in mine if row["mtime_ns"] >= fresh]
        missing = [url for url in recent if url not in found]
        if recent and len(missing) == len(
            recent
        ):  # everything was cleared, so the older ones go too
            missing = [row["path"] for row in mine if row["path"] not in found]
        gone += missing
    return gone
