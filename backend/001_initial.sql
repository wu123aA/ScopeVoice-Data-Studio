CREATE TABLE admins(id TEXT PRIMARY KEY, username TEXT UNIQUE NOT NULL, password_hash TEXT NOT NULL, created_at TEXT NOT NULL);
CREATE TABLE admin_sessions(digest TEXT PRIMARY KEY, admin_id TEXT NOT NULL REFERENCES admins, expires INTEGER NOT NULL);
CREATE TABLE corpora(id TEXT PRIMARY KEY, name TEXT NOT NULL, version INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL);
CREATE TABLE imports(id TEXT PRIMARY KEY, corpus_id TEXT NOT NULL REFERENCES corpora,source_name TEXT NOT NULL,source_hash TEXT,sheet TEXT,mapping TEXT,created_at TEXT NOT NULL);
CREATE TABLE items(id TEXT PRIMARY KEY,corpus_id TEXT NOT NULL REFERENCES corpora,position INTEGER NOT NULL,UNIQUE(corpus_id,position));
CREATE TABLE item_revisions(
 id TEXT PRIMARY KEY,item_id TEXT NOT NULL REFERENCES items,revision INTEGER NOT NULL,corpus_version INTEGER NOT NULL,
 import_id TEXT REFERENCES imports,source_line INTEGER,source_fields TEXT,text TEXT NOT NULL,language TEXT,asr TEXT,
 external_id TEXT,category TEXT,scpi TEXT,created_at TEXT NOT NULL,UNIQUE(item_id,revision)
);
CREATE VIEW current_items AS
 SELECT i.id,i.corpus_id,i.position,r.id revision_id,r.revision,r.text,r.language,r.asr,r.external_id,r.category,r.scpi,r.created_at
 FROM items i JOIN item_revisions r ON r.item_id=i.id
 WHERE r.revision=(SELECT MAX(revision) FROM item_revisions WHERE item_id=i.id);
CREATE TABLE campaigns(id TEXT PRIMARY KEY,token TEXT UNIQUE NOT NULL,status TEXT NOT NULL CHECK(status IN ('open','paused','ended')),created_at TEXT NOT NULL);
CREATE TABLE campaign_revisions(
 id TEXT PRIMARY KEY,campaign_id TEXT NOT NULL UNIQUE REFERENCES campaigns,corpus_id TEXT NOT NULL REFERENCES corpora,corpus_version INTEGER NOT NULL,
 name TEXT NOT NULL,description TEXT NOT NULL,kind TEXT NOT NULL,per_person INTEGER NOT NULL,target_people INTEGER NOT NULL,
 allow_skip INTEGER NOT NULL,allow_retake INTEGER NOT NULL,min_seconds REAL NOT NULL,max_seconds REAL NOT NULL
);
CREATE TABLE campaign_items(
 id TEXT PRIMARY KEY,campaign_revision_id TEXT NOT NULL REFERENCES campaign_revisions,
 item_revision_id TEXT NOT NULL REFERENCES item_revisions,position INTEGER NOT NULL,
 UNIQUE(campaign_revision_id,position),UNIQUE(campaign_revision_id,item_revision_id)
);
CREATE TABLE campaign_events(id TEXT PRIMARY KEY,campaign_id TEXT NOT NULL REFERENCES campaigns,admin_id TEXT NOT NULL REFERENCES admins,status TEXT NOT NULL,created_at TEXT NOT NULL);
CREATE TABLE participants(id TEXT PRIMARY KEY,code TEXT NOT NULL UNIQUE,created_at TEXT NOT NULL);
CREATE TABLE consents(
 id TEXT PRIMARY KEY,participant_id TEXT NOT NULL REFERENCES participants,campaign_id TEXT NOT NULL REFERENCES campaigns,
 version TEXT NOT NULL,terms TEXT NOT NULL,accepted_at TEXT NOT NULL,withdrawn_at TEXT,UNIQUE(participant_id,campaign_id)
);
CREATE TABLE recording_sessions(id TEXT PRIMARY KEY,consent_id TEXT NOT NULL UNIQUE REFERENCES consents,secret_hash TEXT UNIQUE NOT NULL,created_at TEXT NOT NULL);
CREATE TABLE assignments(
 id TEXT PRIMARY KEY,consent_id TEXT NOT NULL REFERENCES consents,campaign_item_id TEXT NOT NULL REFERENCES campaign_items,
 skipped INTEGER NOT NULL DEFAULT 0,latest_take_id TEXT REFERENCES recordings,current_playable_recording_id TEXT REFERENCES recordings,
 approved_recording_id TEXT REFERENCES recordings,UNIQUE(consent_id,campaign_item_id)
);
CREATE TABLE recordings(
 id TEXT PRIMARY KEY,assignment_id TEXT NOT NULL REFERENCES assignments,recording_session_id TEXT NOT NULL REFERENCES recording_sessions,
 take_no INTEGER NOT NULL CHECK(take_no>0),upload_id TEXT NOT NULL UNIQUE,route TEXT NOT NULL,device_json TEXT NOT NULL,
 recorded_at TEXT NOT NULL,received_at TEXT NOT NULL,supersedes_id TEXT REFERENCES recordings,UNIQUE(assignment_id,take_no)
);
CREATE TABLE audio_assets(
 id TEXT PRIMARY KEY,recording_id TEXT NOT NULL REFERENCES recordings,parent_asset_id TEXT REFERENCES audio_assets,
 role TEXT NOT NULL CHECK(role IN ('raw','standard')),storage_key TEXT UNIQUE NOT NULL,sha256 TEXT NOT NULL,
 size INTEGER NOT NULL,format TEXT NOT NULL,codec TEXT NOT NULL,sample_rate INTEGER NOT NULL,channels INTEGER NOT NULL,
 duration REAL NOT NULL,bit_depth INTEGER,mime TEXT NOT NULL,UNIQUE(recording_id,role)
);
CREATE TABLE annotations(
 id TEXT PRIMARY KEY,recording_id TEXT NOT NULL REFERENCES recordings,label_revision INTEGER NOT NULL,
 candidate_label TEXT,label_source TEXT NOT NULL,actual_transcript TEXT,training_label TEXT,normalized_text TEXT,
 label_status TEXT NOT NULL DEFAULT 'pending',created_at TEXT NOT NULL,
 CHECK(label_status!='approved' OR length(trim(coalesce(training_label,'')))>0),UNIQUE(recording_id,label_revision)
);
CREATE UNIQUE INDEX one_approved_label ON annotations(recording_id) WHERE label_status='approved';
CREATE INDEX by_campaign ON consents(campaign_id);
CREATE INDEX by_time ON recordings(received_at);
CREATE INDEX by_content ON audio_assets(sha256);
CREATE TABLE model_predictions(id TEXT PRIMARY KEY,asset_id TEXT REFERENCES audio_assets,model_version TEXT,model_prediction TEXT);
CREATE VIEW recording_links AS
 SELECT r.*,a.consent_id,s.participant_id,p.code participant_code,v.id campaign_revision_id,
 v.campaign_id,v.name campaign_name,v.corpus_id,v.kind,ci.item_revision_id,i.text prompt_text,i.asr source_asr_label,
 n.candidate_label,n.label_source,n.label_revision,n.id annotation_id,n.label_status,n.actual_transcript,n.training_label,n.normalized_text,
 raw.id raw_asset_id,raw.sha256 file_hash,w.id standard_asset_id,a.current_playable_recording_id=r.id is_current,s.withdrawn_at
 FROM recordings r JOIN assignments a ON a.id=r.assignment_id
 JOIN consents s ON s.id=a.consent_id JOIN participants p ON p.id=s.participant_id
 JOIN campaign_items ci ON ci.id=a.campaign_item_id JOIN campaign_revisions v ON v.id=ci.campaign_revision_id
 JOIN item_revisions i ON i.id=ci.item_revision_id JOIN annotations n ON n.recording_id=r.id
 JOIN audio_assets raw ON raw.recording_id=r.id AND raw.role='raw'
 JOIN audio_assets w ON w.recording_id=r.id AND w.role='standard'
 WHERE n.label_revision=(SELECT MAX(label_revision) FROM annotations WHERE recording_id=r.id);
PRAGMA user_version=1;
