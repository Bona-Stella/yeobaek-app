CREATE TABLE users (
  id TEXT PRIMARY KEY, name TEXT NOT NULL UNIQUE, display TEXT NOT NULL,
  password TEXT NOT NULL, role TEXT NOT NULL CHECK(role IN ('admin','reader')),
  enabled INTEGER NOT NULL DEFAULT 1, secret BLOB, last_step INTEGER NOT NULL DEFAULT -1,
  must_enroll INTEGER NOT NULL DEFAULT 0, created_at INTEGER NOT NULL
);
CREATE TABLE challenges (
  token TEXT PRIMARY KEY, user_id TEXT REFERENCES users(id), purpose TEXT NOT NULL,
  expires INTEGER NOT NULL, attempts INTEGER NOT NULL DEFAULT 0, pending BLOB
);
CREATE TABLE sessions (
  token TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id),
  expires INTEGER NOT NULL, last_seen INTEGER NOT NULL
);
CREATE INDEX sessions_user ON sessions(user_id);
CREATE TABLE recovery (
  user_id TEXT NOT NULL REFERENCES users(id), code TEXT NOT NULL,
  PRIMARY KEY(user_id, code)
);
CREATE TABLE rates (
  action TEXT NOT NULL, target TEXT NOT NULL, expires INTEGER NOT NULL,
  attempts INTEGER NOT NULL, PRIMARY KEY(action,target)
);
CREATE INDEX rates_expiry ON rates(expires);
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
  user_id TEXT NOT NULL REFERENCES users(id), chapter_id TEXT NOT NULL REFERENCES chapters(id),
  content_version TEXT, offset_utf16 INTEGER, paragraph_index INTEGER, paragraph_offset_utf16 INTEGER,
  context_before TEXT, context_after TEXT, progress_pct REAL,
  revision INTEGER NOT NULL, completed_at INTEGER, updated_at INTEGER NOT NULL,
  PRIMARY KEY(user_id,chapter_id)
);
CREATE TABLE resume (
  user_id TEXT NOT NULL REFERENCES users(id), novel_id TEXT NOT NULL REFERENCES novels(id),
  chapter_id TEXT NOT NULL REFERENCES chapters(id), revision INTEGER NOT NULL, updated_at INTEGER NOT NULL,
  PRIMARY KEY(user_id,novel_id)
);
CREATE INDEX resume_recent ON resume(user_id,updated_at DESC);
CREATE TABLE settings (
  user_id TEXT PRIMARY KEY REFERENCES users(id), body TEXT NOT NULL,
  revision INTEGER NOT NULL, updated_at INTEGER NOT NULL
);
CREATE TABLE scans (
  id TEXT PRIMARY KEY, started_at INTEGER NOT NULL, finished_at INTEGER NOT NULL,
  status TEXT NOT NULL, novels INTEGER NOT NULL, chapters INTEGER NOT NULL,
  warnings TEXT NOT NULL
);
CREATE INDEX scans_recent ON scans(finished_at DESC);
