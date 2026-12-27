CREATE TABLE novels (
  id TEXT PRIMARY KEY, path TEXT NOT NULL UNIQUE, title TEXT NOT NULL,
  metadata TEXT NOT NULL, cover TEXT, available INTEGER NOT NULL CHECK(available IN (0,1))
);
CREATE TABLE chapters (
  id TEXT PRIMARY KEY, novel_id TEXT NOT NULL REFERENCES novels(id), path TEXT NOT NULL UNIQUE,
  title TEXT NOT NULL, number INTEGER, position INTEGER NOT NULL,
  size INTEGER NOT NULL, mtime INTEGER NOT NULL,
  available INTEGER NOT NULL CHECK(available IN (0,1)), warning TEXT
);
CREATE INDEX chapter_order ON chapters(novel_id,available,position);
CREATE TABLE progress (
  user_id TEXT NOT NULL, chapter_id TEXT NOT NULL REFERENCES chapters(id),
  content_version TEXT, offset_utf16 INTEGER, paragraph_index INTEGER, paragraph_offset_utf16 INTEGER,
  context_before TEXT, context_after TEXT, progress_pct REAL,
  revision INTEGER NOT NULL, completed_at INTEGER, updated_at INTEGER NOT NULL,
  PRIMARY KEY(user_id,chapter_id)
);
CREATE TABLE resume (
  user_id TEXT NOT NULL, novel_id TEXT NOT NULL REFERENCES novels(id),
  chapter_id TEXT NOT NULL REFERENCES chapters(id), revision INTEGER NOT NULL, updated_at INTEGER NOT NULL,
  PRIMARY KEY(user_id,novel_id)
);
CREATE INDEX resume_recent ON resume(user_id,updated_at DESC);
CREATE TABLE settings (
  user_id TEXT PRIMARY KEY, body TEXT NOT NULL,
  revision INTEGER NOT NULL, updated_at INTEGER NOT NULL
);
CREATE TABLE scans (
  id TEXT PRIMARY KEY, started_at INTEGER NOT NULL, finished_at INTEGER NOT NULL,
  status TEXT NOT NULL, novels INTEGER NOT NULL, chapters INTEGER NOT NULL,
  warnings TEXT NOT NULL
);
CREATE INDEX scans_recent ON scans(finished_at DESC);

CREATE TABLE novel_reading_epochs (
  user_id TEXT NOT NULL,
  novel_id TEXT NOT NULL REFERENCES novels(id),
  epoch INTEGER NOT NULL,
  PRIMARY KEY (user_id, novel_id)
);
CREATE TABLE shelf_state (
  user_id TEXT NOT NULL,
  novel_id TEXT NOT NULL REFERENCES novels(id),
  favorite INTEGER NOT NULL DEFAULT 0,
  hidden INTEGER NOT NULL DEFAULT 0,
  status TEXT CHECK(status IN ('paused','finished')),
  PRIMARY KEY(user_id,novel_id)
);
CREATE TABLE bookmarks (
  id TEXT PRIMARY KEY,
  user_id TEXT NOT NULL,
  chapter_id TEXT NOT NULL REFERENCES chapters(id),
  content_version TEXT NOT NULL,
  offset_utf16 INTEGER NOT NULL,
  progress_pct REAL NOT NULL,
  created_at REAL NOT NULL,
  UNIQUE(user_id,chapter_id,content_version,offset_utf16)
);
CREATE INDEX bookmark_chapter ON bookmarks(chapter_id);
CREATE INDEX progress_chapter ON progress(chapter_id);
CREATE TABLE reading_epochs (
  id TEXT PRIMARY KEY,
  reading_epoch INTEGER NOT NULL DEFAULT 0
);
