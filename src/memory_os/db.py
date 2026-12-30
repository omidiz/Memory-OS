"""The SQLite index: one file holding metadata, recognised text, keyword index and vectors."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import sqlite_vec

SCHEMA_VERSION = 1

# assets: one row per distinct image content; locations: every path that content was seen at. A moved file is
# therefore never processed twice, and exact duplicates are simply assets with several locations.
#
# Vectors are plain BLOBs compared with sqlite-vec's distance function, not a vec0 virtual table: the search is
# exhaustive either way, and only ordinary rows are really erased by `secure_delete`.
SCHEMA = """
CREATE TABLE folders (path TEXT PRIMARY KEY);
CREATE TABLE excluded (path TEXT PRIMARY KEY);
CREATE TABLE assets (
  id INTEGER PRIMARY KEY,
  sha256 TEXT NOT NULL UNIQUE,
  status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'done', 'failed')),
  error TEXT,
  width INTEGER,
  height INTEGER,
  taken_at TEXT NOT NULL,        -- local time, ISO 8601, no zone
  date_source TEXT NOT NULL CHECK (date_source IN ('exif', 'filename', 'mtime')),
  ocr_text TEXT NOT NULL DEFAULT ''
);
CREATE INDEX assets_taken_at ON assets (taken_at);
CREATE INDEX assets_status ON assets (status);
CREATE TABLE locations (
  path TEXT PRIMARY KEY,
  asset_id INTEGER NOT NULL REFERENCES assets (id) ON DELETE CASCADE,
  size INTEGER NOT NULL,
  mtime_ns INTEGER NOT NULL
);
CREATE INDEX locations_asset ON locations (asset_id);
CREATE TABLE embeddings (
  asset_id INTEGER NOT NULL REFERENCES assets (id) ON DELETE CASCADE,
  model_id TEXT NOT NULL,
  vector BLOB NOT NULL,
  PRIMARY KEY (asset_id, model_id)
);
CREATE VIRTUAL TABLE asset_text USING fts5 (body, tokenize = 'unicode61');
INSERT INTO asset_text (asset_text, rank) VALUES ('secure-delete', 1);
CREATE TRIGGER assets_delete AFTER DELETE ON assets BEGIN
  DELETE FROM asset_text WHERE rowid = old.id;
END;
"""


def connect(path: Path) -> sqlite3.Connection:
    """Open (and create if needed) the index. Never use one connection from two threads at once."""
    conn = sqlite3.connect(path, timeout=30, isolation_level=None, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.enable_load_extension(True)
    sqlite_vec.load(conn)
    conn.enable_load_extension(False)
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA synchronous = NORMAL")
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA secure_delete = ON")
    version = conn.execute("PRAGMA user_version").fetchone()[0]
    if version == 0:
        conn.executescript(
            f"BEGIN IMMEDIATE; {SCHEMA} PRAGMA user_version = {SCHEMA_VERSION}; COMMIT;"
        )
    elif version != SCHEMA_VERSION:
        conn.close()
        raise RuntimeError(f"{path} was made by another version of Memory OS (schema {version})")
    return conn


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
