"""What the index contains, and removing things from it for good."""

from __future__ import annotations

import shutil
import sqlite3
from collections.abc import Iterable
from pathlib import Path

from memory_os.config import Paths
from memory_os.db import checkpoint, transaction
from memory_os.ingest import browsers

# In `excluded`, beside the paths of files. Of a forgotten page only a fingerprint is kept, not what it was.
PAGE, SITE = "page:", "site:"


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
        for r in conn.execute("SELECT path FROM locations WHERE source IS NULL")
        if Path(r["path"]).is_relative_to(path)
    ]
    return remove_locations(conn, paths, inside)


def forget_assets(conn: sqlite3.Connection, paths: Paths, asset_ids: Iterable[int]) -> int:
    locations, forgotten = [], []
    for asset_id in asset_ids:
        for row in conn.execute(
            """SELECT l.path, l.source, a.sha256 FROM locations l JOIN assets a ON a.id = l.asset_id
               WHERE a.id = ?""",
            (asset_id,),
        ):
            locations.append(row["path"])
            if row["source"] is None:
                forgotten.append(row["path"])
            else:  # it may come back with another title or under another address
                forgotten += [page_key(row["sha256"]), page_key(browsers.hashed(row["path"]))]
    with transaction(conn):
        conn.executemany(
            "INSERT OR IGNORE INTO excluded (path) VALUES (?)", [(f,) for f in forgotten]
        )
    return remove_locations(conn, paths, locations)


def page_key(sha256: str) -> str:
    return f"{PAGE}{sha256}"


def forget_site(conn: sqlite3.Connection, paths: Paths, site: str) -> int:
    """Erase every page of a site and the sites below it, and never remember one again."""
    site = _plain_site(site)
    conn.execute("INSERT OR IGNORE INTO excluded (path) VALUES (?)", (f"{SITE}{site}",))
    inside = [
        r["path"]
        for r in conn.execute("SELECT path FROM locations WHERE source IS NOT NULL")
        if in_site(browsers.site_of(r["path"]), site)
    ]
    return remove_locations(conn, paths, inside)


def allow_site(conn: sqlite3.Connection, site: str) -> bool:
    """Take back `forget_site`. Its pages return with the next reading."""
    key = f"{SITE}{_plain_site(site)}"
    return conn.execute("DELETE FROM excluded WHERE path = ?", (key,)).rowcount > 0


def forgotten_sites(conn: sqlite3.Connection) -> list[str]:
    return sorted(e.removeprefix(SITE) for e in excluded(conn) if e.startswith(SITE))


def _plain_site(site: str) -> str:
    """Raises ValueError with "not_a_site"."""
    site = site.strip().lower()
    host = browsers.site_of(site if "://" in site else f"https://{site}")
    if "." not in host or any(c.isspace() for c in host):
        raise ValueError("not_a_site")
    return host


def in_site(host: str, site: str) -> bool:
    return host == site or host.endswith(f".{site}")


def histories(conn: sqlite3.Connection) -> list[dict]:
    """Every browser on this computer, and those that are switched on."""
    rows = {row["path"]: row for row in conn.execute("SELECT * FROM histories")}
    pages = dict(
        map(
            tuple,
            conn.execute(
                "SELECT source, count(DISTINCT asset_id) FROM locations WHERE source IS NOT NULL GROUP BY source"
            ),
        )
    )
    names = {str(p.path): p.name for p in browsers.profiles()}
    names |= {path: row["name"] for path, row in rows.items()}  # even if the browser is gone
    return [
        {
            "path": path,
            "name": name,
            "on": path in rows,
            "pages": pages.get(path, 0),
            "error": rows[path]["error"] if path in rows else None,
        }
        for path, name in names.items()
    ]


def add_history(conn: sqlite3.Connection, path: Path) -> None:
    """Switch on the history of a browser. Raises ValueError with "not_a_history"."""
    profile = next((p for p in browsers.profiles() if p.path == path), None)
    if profile is None:  # so that no other database can be read this way
        raise ValueError("not_a_history")
    conn.execute(
        "INSERT OR IGNORE INTO histories (path, name) VALUES (?, ?)", (str(path), profile.name)
    )


def remove_history(conn: sqlite3.Connection, paths: Paths, path: Path) -> int:
    """Switch it off and erase all pages that came from it."""
    conn.execute("DELETE FROM histories WHERE path = ?", (str(path),))
    rows = conn.execute("SELECT path FROM locations WHERE source = ?", (str(path),)).fetchall()
    return remove_locations(conn, paths, [row["path"] for row in rows])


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
    for left in paths.home.glob(f"{browsers.COPY}*"):
        shutil.rmtree(left, ignore_errors=True)
    for name in ("index.db", "index.db-wal", "index.db-shm", "app.log"):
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
            """SELECT path FROM locations WHERE asset_id = ?
               ORDER BY CASE WHEN source IS NULL THEN 0 ELSE -mtime_ns END, path""",
            (asset_id,),
        )
    ]
    if row is None or not found:  # forgotten a moment ago
        return None
    name = row["text"].partition("\n")[0] if row["kind"] == "page" else Path(found[0]).name
    return {**dict(row), "name": name, "paths": found}


def file_of(conn: sqlite3.Connection, asset_id: int) -> Path | None:
    """One of the places where the file still is."""
    for row in conn.execute(
        "SELECT path FROM locations WHERE asset_id = ? AND source IS NULL", (asset_id,)
    ).fetchall():
        if Path(row["path"]).is_file():
            return Path(row["path"])
    return None


def counts(conn: sqlite3.Connection) -> dict[str, int]:
    """Files by how far they are, and the pages from browsers."""
    result = {"pending": 0, "done": 0, "failed": 0, "pages": 0}
    for row in conn.execute(
        "SELECT kind = 'page' AS page, status, count(*) AS n FROM assets GROUP BY 1, 2"
    ):
        result["pages" if row["page"] else row["status"]] = row["n"]
    return result
