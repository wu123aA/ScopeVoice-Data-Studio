CREATE TABLE lexicon_versions(id INTEGER PRIMARY KEY AUTOINCREMENT,stamp TEXT NOT NULL,actor TEXT NOT NULL,reason TEXT NOT NULL,entries TEXT NOT NULL);
CREATE TABLE voice_inspections(output TEXT PRIMARY KEY REFERENCES demos(id),started REAL NOT NULL,seconds REAL,report TEXT,finished TEXT);
CREATE INDEX inspection_time ON voice_inspections(finished);
CREATE TABLE voice_events(id INTEGER PRIMARY KEY,stamp TEXT NOT NULL,batch_id TEXT REFERENCES voice_batches(id),rev TEXT,kind TEXT NOT NULL,detail TEXT NOT NULL);
