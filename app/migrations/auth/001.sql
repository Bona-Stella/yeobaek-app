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
CREATE TABLE key_binding (
  singleton INTEGER PRIMARY KEY CHECK(singleton=1),
  fingerprint BLOB NOT NULL
);
