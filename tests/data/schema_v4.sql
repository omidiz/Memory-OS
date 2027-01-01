CREATE TABLE folders (path TEXT PRIMARY KEY);
CREATE TABLE excluded (path TEXT PRIMARY KEY);

CREATE TABLE assets (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  sha256 TEXT NOT NULL UNIQUE,
  kind TEXT NOT NULL DEFAULT 'image' CHECK (kind IN ('image', 'document', 'video', 'audio')),
  status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'done', 'failed')),
  error TEXT,                    -- why it failed, or what was left out
  width INTEGER,
  height INTEGER,
  pages INTEGER,
  fingerprint INTEGER,           -- see search/duplicates.py
  taken_at TEXT NOT NULL,        -- local time, ISO 8601, no zone
  date_source TEXT NOT NULL CHECK (date_source IN ('exif', 'filename', 'mtime')),  -- exif: any date in the file
  seconds REAL                   -- length of a video or sound file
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
PRAGMA user_version = 4;
