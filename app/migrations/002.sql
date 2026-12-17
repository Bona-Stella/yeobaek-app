ALTER TABLE users ADD COLUMN reading_epoch INTEGER NOT NULL DEFAULT 0;

CREATE TABLE novel_reading_epochs (
  user_id TEXT NOT NULL REFERENCES users(id),
  novel_id TEXT NOT NULL REFERENCES novels(id),
  epoch INTEGER NOT NULL,
  PRIMARY KEY (user_id, novel_id)
);
