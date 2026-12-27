CREATE TABLE shelf_state (
  user_id TEXT NOT NULL REFERENCES users(id),
  novel_id TEXT NOT NULL REFERENCES novels(id),
  favorite INTEGER NOT NULL DEFAULT 0,
  hidden INTEGER NOT NULL DEFAULT 0,
  status TEXT CHECK(status IN ('paused','finished')),
  PRIMARY KEY(user_id,novel_id)
);
CREATE TABLE bookmarks (
  id TEXT PRIMARY KEY,
  user_id TEXT NOT NULL REFERENCES users(id),
  chapter_id TEXT NOT NULL REFERENCES chapters(id),
  content_version TEXT NOT NULL,
  offset_utf16 INTEGER NOT NULL,
  progress_pct REAL NOT NULL,
  created_at REAL NOT NULL,
  UNIQUE(user_id,chapter_id,content_version,offset_utf16)
);
CREATE INDEX bookmark_chapter ON bookmarks(chapter_id);
CREATE INDEX progress_chapter ON progress(chapter_id);
