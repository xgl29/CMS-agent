PRAGMA foreign_keys=ON;
CREATE TABLE IF NOT EXISTS alarm_snapshot (
  snapshot_key TEXT PRIMARY KEY, asset_id TEXT NOT NULL, source_ref TEXT NOT NULL, payload TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS review (
  review_id INTEGER PRIMARY KEY, snapshot_key TEXT UNIQUE NOT NULL REFERENCES alarm_snapshot(snapshot_key),
  state TEXT NOT NULL DEFAULT '待审核' CHECK(state IN ('待审核','待补证','已复核')),
  revision INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS review_history (
  review_id INTEGER NOT NULL REFERENCES review(review_id), revision INTEGER NOT NULL,
  recorded_at TEXT NOT NULL, reviewer TEXT NOT NULL, state TEXT NOT NULL,
  finding TEXT NOT NULL, evidence_ref TEXT NOT NULL, PRIMARY KEY(review_id, revision)
);
