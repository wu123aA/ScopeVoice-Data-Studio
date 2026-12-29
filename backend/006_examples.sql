CREATE TABLE demo_hints(
 revision_id TEXT PRIMARY KEY REFERENCES item_revisions(id),
 spoken TEXT NOT NULL, demo_file TEXT NOT NULL
);
CREATE TABLE demos(
 id TEXT PRIMARY KEY, revision_id TEXT NOT NULL REFERENCES item_revisions(id),
 spoken TEXT NOT NULL, source TEXT NOT NULL, cache TEXT NOT NULL,
 status TEXT NOT NULL CHECK(status IN ('pending','ready','failed','queued')),
 wav_hash TEXT, original_hash TEXT, created_at TEXT NOT NULL, confirmed_at TEXT
);
CREATE INDEX demo_by_rev ON demos(revision_id,spoken,status,created_at);
CREATE INDEX demo_by_cache ON demos(cache);
CREATE INDEX demo_by_hash ON demos(wav_hash);
CREATE INDEX demo_by_raw ON demos(original_hash);
CREATE TABLE demo_settings(
 campaign_revision_id TEXT PRIMARY KEY REFERENCES campaign_revisions(id),
 settings TEXT NOT NULL
);
CREATE TABLE demo_snapshot(
 campaign_item_id TEXT PRIMARY KEY REFERENCES campaign_items(id),
 demo_id TEXT REFERENCES demos(id), info TEXT NOT NULL
);
CREATE TABLE demo_heard(
 assignment_id TEXT PRIMARY KEY REFERENCES assignments(id) ON DELETE CASCADE
);
CREATE TABLE demo_attempt(
 recording_id TEXT PRIMARY KEY REFERENCES recordings(id) ON DELETE CASCADE,
 demo_state TEXT NOT NULL,demo_count INTEGER NOT NULL,demo_completed INTEGER NOT NULL,
 demo_speed TEXT NOT NULL,demo_source TEXT NOT NULL,demo_version TEXT NOT NULL,
 demo_ever INTEGER NOT NULL,demo_events TEXT NOT NULL
);
