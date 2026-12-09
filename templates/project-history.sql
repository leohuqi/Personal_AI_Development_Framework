CREATE TABLE IF NOT EXISTS event (
  seq INTEGER PRIMARY KEY,
  event_id TEXT NOT NULL UNIQUE,
  linear_id TEXT NOT NULL,
  version TEXT NOT NULL,
  kind TEXT NOT NULL,
  payload TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS event_task ON event(linear_id, seq);
CREATE INDEX IF NOT EXISTS event_version ON event(version, seq);
CREATE TABLE IF NOT EXISTS pending (
  request_id TEXT PRIMARY KEY REFERENCES event(event_id),
  linear_id TEXT NOT NULL,
  responsible TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS pending_task ON pending(linear_id);
CREATE TABLE IF NOT EXISTS projection (
  id INTEGER PRIMARY KEY CHECK(id=1),
  stamp TEXT NOT NULL
);
