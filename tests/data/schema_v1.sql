CREATE TABLE folders (path TEXT PRIMARY KEY);
CREATE TABLE excluded (path TEXT PRIMARY KEY);
CREATE TABLE assets (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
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
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  asset_id INTEGER NOT NULL REFERENCES assets (id) ON DELETE CASCADE,
  model_id TEXT NOT NULL,
  vector BLOB NOT NULL,
  UNIQUE (asset_id, model_id)
);
CREATE VIRTUAL TABLE asset_text USING fts5 (body, tokenize = 'unicode61');
INSERT INTO asset_text (asset_text, rank) VALUES ('secure-delete', 1);
CREATE TRIGGER assets_delete AFTER DELETE ON assets BEGIN
  DELETE FROM asset_text WHERE rowid = old.id;
END;
