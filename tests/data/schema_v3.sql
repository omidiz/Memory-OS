CREATE TABLE folders (path TEXT PRIMARY KEY);
CREATE TABLE excluded (path TEXT PRIMARY KEY);
CREATE TABLE assets (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  sha256 TEXT NOT NULL UNIQUE,
  kind TEXT NOT NULL DEFAULT 'image' CHECK (kind IN ('image', 'document')),
  status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'done', 'failed')),
  error TEXT,                    -- why it failed, or what was left out
  width INTEGER,
  height INTEGER,
  pages INTEGER,
  fingerprint INTEGER,           -- see search/duplicates.py
  taken_at TEXT NOT NULL,        -- local time, ISO 8601, no zone
  date_source TEXT NOT NULL CHECK (date_source IN ('exif', 'filename', 'mtime'))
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
CREATE TABLE embeddings (        -- what images look like
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  asset_id INTEGER NOT NULL REFERENCES assets (id) ON DELETE CASCADE,
  model_id TEXT NOT NULL,
  vector BLOB NOT NULL,
  UNIQUE (asset_id, model_id)
);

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

CREATE TABLE corrections (       -- what a person said about the category of a file
  asset_id INTEGER NOT NULL REFERENCES assets (id) ON DELETE CASCADE,
  category TEXT NOT NULL,
  member INTEGER NOT NULL,       -- 1: belongs to it, 0: does not
  PRIMARY KEY (asset_id, category)
);
