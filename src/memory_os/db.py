"""The SQLite index: one file holding metadata, recognised text, keyword index and vectors."""

from __future__ import annotations

import sqlite3
from pathlib import Path

SCHEMA_VERSION = 5

# assets: one row per distinct file content; locations: every path that content was seen at. A moved file is
# therefore never processed twice, and exact duplicates are simply assets with several locations. A page from the history
# of a browser is an asset too: its site and title stand in for the content, and its addresses are the locations.
# parts: the text of an asset. An image has at most one part; a document has several, each from one page; a video or
# sound file has one for every few sentences, with the time of each line.
#
# AUTOINCREMENT: ids are never reused, so vectors held in memory cannot be taken for those of something newer.
PARTS = """
CREATE TABLE parts (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  asset_id INTEGER NOT NULL REFERENCES assets (id) ON DELETE CASCADE,
  page INTEGER,                  -- from 1; NULL where there are no pages
  text TEXT NOT NULL
);
CREATE INDEX parts_asset ON parts (asset_id);
CREATE TABLE part_vectors (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  part_id INTEGER NOT NULL REFERENCES parts (id) ON DELETE CASCADE,
  model_id TEXT NOT NULL,
  vector BLOB NOT NULL,
  UNIQUE (part_id, model_id)
);
CREATE VIRTUAL TABLE part_text USING fts5 (body, tokenize = 'unicode61');
INSERT INTO part_text (part_text, rank) VALUES ('secure-delete', 1);
CREATE TRIGGER parts_delete AFTER DELETE ON parts BEGIN
  DELETE FROM part_text WHERE rowid = old.id;
END;
"""
CORRECTIONS = """
CREATE TABLE corrections (       -- what a person said about the category of a file
  asset_id INTEGER NOT NULL REFERENCES assets (id) ON DELETE CASCADE,
  category TEXT NOT NULL,
  member INTEGER NOT NULL,       -- 1: belongs to it, 0: does not
  PRIMARY KEY (asset_id, category)
);
"""
MEDIA = """
ALTER TABLE parts ADD COLUMN times TEXT;                          -- JSON: seconds at which each line begins
ALTER TABLE parts ADD COLUMN spoken INTEGER NOT NULL DEFAULT 0;   -- 1: said, 0: seen
CREATE TABLE scenes (            -- what videos look like: one row for every view
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  asset_id INTEGER NOT NULL REFERENCES assets (id) ON DELETE CASCADE,
  time REAL NOT NULL,            -- seconds
  model_id TEXT NOT NULL,
  vector BLOB NOT NULL,
  UNIQUE (asset_id, time, model_id)
);
CREATE TABLE reading (           -- how far an unfinished video or sound file has been read, in seconds
  asset_id INTEGER PRIMARY KEY REFERENCES assets (id) ON DELETE CASCADE,
  picture REAL NOT NULL DEFAULT 0,
  sound REAL NOT NULL DEFAULT 0
);
"""
HISTORY = """
ALTER TABLE locations ADD COLUMN source TEXT;  -- of a page: the history it comes from
CREATE INDEX locations_source ON locations (source);
CREATE TABLE histories (         -- of browsers that a person has switched on
  path TEXT PRIMARY KEY,
  name TEXT NOT NULL,
  error TEXT                     -- why it could not be read the last time
);
"""
ASSETS = """
CREATE TABLE assets (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  sha256 TEXT NOT NULL UNIQUE,
  kind TEXT NOT NULL DEFAULT 'image' CHECK (kind IN ('image', 'document', 'video', 'audio', 'page')),
  status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'done', 'failed')),
  error TEXT,                    -- why it failed, or what was left out
  width INTEGER,
  height INTEGER,
  pages INTEGER,
  fingerprint INTEGER,           -- see search/duplicates.py
  taken_at TEXT NOT NULL,        -- local time, ISO 8601, no zone
  date_source TEXT NOT NULL      -- exif: any date in the file
    CHECK (date_source IN ('exif', 'filename', 'mtime', 'visit')),
  seconds REAL                   -- length of a video or sound file
);
CREATE INDEX assets_taken_at ON assets (taken_at);
CREATE INDEX assets_status ON assets (status);
"""
SCHEMA = (
    """
CREATE TABLE folders (path TEXT PRIMARY KEY);
CREATE TABLE excluded (path TEXT PRIMARY KEY);
"""
    + ASSETS
    + """
CREATE TABLE locations (
  path TEXT PRIMARY KEY,
  asset_id INTEGER NOT NULL REFERENCES assets (id) ON DELETE CASCADE,
  size INTEGER NOT NULL,
  mtime_ns INTEGER NOT NULL
);
CREATE INDEX locations_asset ON locations (asset_id);
CREATE TABLE embeddings (        -- what images look like
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  asset_id INTEGER NOT NULL REFERENCES assets (id) ON DELETE CASCADE,
  model_id TEXT NOT NULL,
  vector BLOB NOT NULL,
  UNIQUE (asset_id, model_id)
);
"""
    + PARTS
    + CORRECTIONS
    + MEDIA
    + HISTORY
)


def _rebuild_assets(*added: str) -> str:
    """SQLite cannot change a CHECK, so the table is made anew. Rows that refer to it stay as they are, because foreign
    keys are off during an upgrade."""
    names = (
        "id, sha256, kind, status, error, width, height, pages, fingerprint, taken_at, date_source"
    )
    columns = ", ".join([names, *added])
    table, *indexes = ASSETS.split("CREATE INDEX")
    return f"""{table.replace("TABLE assets", "TABLE new_assets")}
INSERT INTO new_assets ({columns}) SELECT {columns} FROM assets;
DROP TABLE assets;
ALTER TABLE new_assets RENAME TO assets;
{"".join(f"CREATE INDEX{index}" for index in indexes)}"""


MIGRATIONS = {
    1: """
ALTER TABLE assets ADD COLUMN kind TEXT NOT NULL DEFAULT 'image' CHECK (kind IN ('image', 'document'));
ALTER TABLE assets ADD COLUMN pages INTEGER;
"""
    + PARTS
    + """
INSERT INTO parts (id, asset_id, text) SELECT id, id, ocr_text FROM assets WHERE ocr_text != '';
INSERT INTO part_text (rowid, body)
  SELECT rowid, body FROM asset_text WHERE rowid IN (SELECT id FROM parts);
DROP TRIGGER assets_delete;
DROP TABLE asset_text;
ALTER TABLE assets DROP COLUMN ocr_text;
""",
    2: "ALTER TABLE assets ADD COLUMN fingerprint INTEGER;" + CORRECTIONS,
    3: _rebuild_assets() + MEDIA,
    4: _rebuild_assets("seconds") + HISTORY,
}


def connect(path: Path) -> sqlite3.Connection:
    """Open (and create if needed) the index. Never use one connection from two threads at once."""
    conn = sqlite3.connect(path, timeout=30, isolation_level=None, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA synchronous = NORMAL")
    conn.execute("PRAGMA foreign_keys = OFF")  # some builds of SQLite have it on
    conn.execute("PRAGMA secure_delete = ON")
    try:
        _upgrade(conn, path)
    except BaseException:
        conn.close()  # rolls back an unfinished upgrade
        raise
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def _upgrade(conn: sqlite3.Connection, path: Path) -> None:
    if conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION:
        return
    conn.execute("BEGIN IMMEDIATE")  # one step for everything, and only one program at a time
    version = conn.execute("PRAGMA user_version").fetchone()[0]
    if version > SCHEMA_VERSION:
        raise RuntimeError(f"{path} was made by a newer version of Memory OS")
    if version == 0:
        _run(conn, SCHEMA)
    else:
        for step in range(version, SCHEMA_VERSION):
            _run(conn, MIGRATIONS[step])
    conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
    conn.execute("COMMIT")


def _run(conn: sqlite3.Connection, script: str) -> None:
    """Like executescript, which would commit the open transaction first."""
    statement = ""
    for line in script.splitlines(keepends=True):
        statement += line
        if sqlite3.complete_statement(statement):
            conn.execute(statement)
            statement = ""


class transaction:  # noqa: N801 - reads as a statement
    """``with transaction(conn):`` commits on success and rolls back on error."""

    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn

    def __enter__(self) -> None:
        self.conn.execute("BEGIN IMMEDIATE")

    def __exit__(self, kind, *_) -> None:
        self.conn.execute("COMMIT" if kind is None else "ROLLBACK")


def checkpoint(conn: sqlite3.Connection) -> None:
    """Empty the write-ahead log, which would otherwise keep copies of deleted rows."""
    conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
