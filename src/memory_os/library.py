"""What the index contains, and removing things from it for good."""

from __future__ import annotations

import shutil
import sqlite3
from collections.abc import Iterable
from pathlib import Path

from memory_os.config import Paths
from memory_os.db import checkpoint, transaction


def folders(conn: sqlite3.Connection) -> list[Path]:
    return [Path(row["path"]) for row in conn.execute("SELECT path FROM folders ORDER BY path")]


def excluded(conn: sqlite3.Connection) -> set[str]:
    return {row["path"] for row in conn.execute("SELECT path FROM excluded")}


def add_folder(conn: sqlite3.Connection, paths: Paths, path: Path) -> None:
    """Watch a folder. Adding something that was forgotten before brings it back.

    Raises ValueError with "not_a_folder" or "own_data"."""
    path = path.expanduser().resolve()
    was_excluded = conn.execute("DELETE FROM excluded WHERE path = ?", (str(path),)).rowcount
    if path.is_dir():
        if path.is_relative_to(paths.home) or paths.home.is_relative_to(path):
            raise ValueError("own_data")
        conn.execute("INSERT OR IGNORE INTO folders (path) VALUES (?)", (str(path),))
    elif not was_excluded:
        raise ValueError("not_a_folder")


def forget_path(conn: sqlite3.Connection, paths: Paths, path: Path) -> int:
    """Erase a file or folder from the index and never read it again. The file itself is not touched.

    Copies of a forgotten file are forgotten too: the point is that its content is gone."""
    path = path.expanduser().resolve()
    for folder in folders(conn):
        if folder.is_relative_to(path):
            conn.execute("DELETE FROM folders WHERE path = ?", (str(folder),))
    row = conn.execute("SELECT asset_id FROM locations WHERE path = ?", (str(path),)).fetchone()
    if row:
        return forget_assets(conn, paths, [row["asset_id"]])
    conn.execute("INSERT OR IGNORE INTO excluded (path) VALUES (?)", (str(path),))
    inside = [
        r["path"]
        for r in conn.execute("SELECT path FROM locations")
        if Path(r["path"]).is_relative_to(path)
    ]
    return remove_locations(conn, paths, inside)


def forget_assets(conn: sqlite3.Connection, paths: Paths, asset_ids: Iterable[int]) -> int:
    locations = [
        row["path"]
        for asset_id in asset_ids
        for row in conn.execute("SELECT path FROM locations WHERE asset_id = ?", (asset_id,))
    ]
    with transaction(conn):
        conn.executemany(
            "INSERT OR IGNORE INTO excluded (path) VALUES (?)", [(p,) for p in locations]
        )
    return remove_locations(conn, paths, locations)


def remove_locations(conn: sqlite3.Connection, paths: Paths, locations: Iterable[str]) -> int:
    """Drop paths, then every asset left without one: text, vectors and thumbnail. Returns how many assets were dropped."""
    with transaction(conn):
        conn.executemany("DELETE FROM locations WHERE path = ?", [(p,) for p in locations])
        orphans = conn.execute(
            "SELECT id, sha256 FROM assets WHERE id NOT IN (SELECT asset_id FROM locations)"
        ).fetchall()
        conn.executemany("DELETE FROM assets WHERE id = ?", [(row["id"],) for row in orphans])
    for row in orphans:
        paths.thumb(row["sha256"]).unlink(missing_ok=True)
    if orphans:
        checkpoint(conn)
    return len(orphans)


def purge(paths: Paths) -> None:
    """Delete the whole index. The user's own files are not touched."""
    for name in ("index.db", "index.db-wal", "index.db-shm"):
        (paths.home / name).unlink(missing_ok=True)
    shutil.rmtree(paths.thumbs, ignore_errors=True)


def describe(conn: sqlite3.Connection, asset_id: int, part_id: int | None = None) -> dict | None:
    """What people are shown of a file. ``part_id`` is the text to show; without it, the first of the file, but for
    videos the first that is said."""
    row = conn.execute(
        """SELECT a.id, a.kind, a.width, a.height, a.pages, a.taken_at, a.date_source, a.error AS note,
                  a.seconds, p.page, coalesce(p.text, '') AS text
           FROM assets a LEFT JOIN parts p
             ON p.id = coalesce(?, (SELECT id FROM parts WHERE asset_id = a.id ORDER BY spoken DESC, id LIMIT 1))
           WHERE a.id = ?""",
        (part_id, asset_id),
    ).fetchone()
    found = [
        r["path"]
        for r in conn.execute(
            "SELECT path FROM locations WHERE asset_id = ? ORDER BY path", (asset_id,)
        )
    ]
    if row is None or not found:  # forgotten a moment ago
        return None
    return {**dict(row), "name": Path(found[0]).name, "paths": found}


def file_of(conn: sqlite3.Connection, asset_id: int) -> Path | None:
    """One of the places where the file still is."""
    for row in conn.execute(
        "SELECT path FROM locations WHERE asset_id = ?", (asset_id,)
    ).fetchall():
        if Path(row["path"]).is_file():
            return Path(row["path"])
    return None


def counts(conn: sqlite3.Connection) -> dict[str, int]:
    result = {"pending": 0, "done": 0, "failed": 0}
    result.update(
        {
            r["status"]: r["n"]
            for r in conn.execute("SELECT status, count(*) n FROM assets GROUP BY status")
        }
    )
    return result
