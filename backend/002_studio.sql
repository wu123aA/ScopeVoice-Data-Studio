-- V0.5 additive migration. Existing tasks retain ordered, fixed-size assignment.
ALTER TABLE consents ADD COLUMN deleted_at TEXT;
ALTER TABLE items ADD COLUMN enabled INTEGER NOT NULL DEFAULT 1;
ALTER TABLE item_revisions ADD COLUMN terms TEXT NOT NULL DEFAULT '';
ALTER TABLE item_revisions ADD COLUMN reading TEXT NOT NULL DEFAULT '';
ALTER TABLE item_revisions ADD COLUMN custom_label TEXT NOT NULL DEFAULT '';
ALTER TABLE campaign_revisions ADD COLUMN goal TEXT NOT NULL DEFAULT 'people';
ALTER TABLE campaign_revisions ADD COLUMN allocation TEXT NOT NULL DEFAULT 'sequence';
ALTER TABLE campaign_revisions ADD COLUMN coverage INTEGER NOT NULL DEFAULT 1;
ALTER TABLE campaign_revisions ADD COLUMN total INTEGER NOT NULL DEFAULT 1;
ALTER TABLE campaign_revisions ADD COLUMN mode TEXT NOT NULL DEFAULT 'normal';
ALTER TABLE campaign_revisions ADD COLUMN allow_trial INTEGER NOT NULL DEFAULT 1;
ALTER TABLE campaign_revisions ADD COLUMN purpose TEXT NOT NULL DEFAULT 'unknown';
ALTER TABLE campaign_revisions ADD COLUMN label_policy TEXT NOT NULL DEFAULT 'auto';
ALTER TABLE campaign_revisions ADD COLUMN short_seconds REAL NOT NULL DEFAULT 0.22;
ALTER TABLE campaign_revisions ADD COLUMN sentence_seconds REAL NOT NULL DEFAULT 0.7;
ALTER TABLE campaign_revisions ADD COLUMN lease_minutes INTEGER NOT NULL DEFAULT 1440;
CREATE TABLE campaign_sources(campaign_revision_id TEXT REFERENCES campaign_revisions,corpus_id TEXT REFERENCES corpora,version INTEGER NOT NULL,PRIMARY KEY(campaign_revision_id,corpus_id));
INSERT INTO campaign_sources SELECT id,corpus_id,corpus_version FROM campaign_revisions;
ALTER TABLE assignments ADD COLUMN order_no INTEGER;
ALTER TABLE assignments ADD COLUMN lease_until REAL;
ALTER TABLE assignments ADD COLUMN released INTEGER NOT NULL DEFAULT 0;
CREATE INDEX slot_lookup ON assignments(campaign_item_id);
CREATE INDEX revision_item ON campaign_items(item_revision_id);
CREATE TABLE recording_reviews(
 recording_id TEXT PRIMARY KEY REFERENCES recordings, review_version INTEGER NOT NULL DEFAULT 0,
 audio_status TEXT NOT NULL DEFAULT 'pending',reviewer_id TEXT REFERENCES admins,reviewed_at TEXT,
 reason TEXT NOT NULL DEFAULT '',purpose TEXT,qc_state TEXT NOT NULL DEFAULT 'unchecked',qc_json TEXT NOT NULL DEFAULT '{}'
);
INSERT INTO recording_reviews(recording_id) SELECT id FROM recordings;
CREATE TABLE review_events(
 recording_id TEXT REFERENCES recordings,review_version INTEGER,reviewer_id TEXT REFERENCES admins,reviewed_at TEXT,
 reason TEXT,action TEXT,annotation_id TEXT REFERENCES annotations,PRIMARY KEY(recording_id,review_version)
);
CREATE TABLE failed_attempts(assignment_id TEXT REFERENCES assignments,recording_id TEXT,upload_id TEXT PRIMARY KEY,take_no INTEGER,sha256 TEXT,received_at TEXT);
CREATE INDEX failed_assignment ON failed_attempts(assignment_id,take_no);
DROP VIEW current_items;
CREATE VIEW current_items AS
 SELECT i.id,i.corpus_id,i.position,r.id revision_id,r.revision,r.text,r.language,r.asr,r.external_id,r.category,r.scpi,r.created_at,i.enabled,r.terms,r.reading,r.custom_label
 FROM items i JOIN item_revisions r ON r.item_id=i.id
 WHERE r.revision=(SELECT MAX(revision) FROM item_revisions WHERE item_id=i.id);
DROP VIEW recording_links;
CREATE VIEW recording_links AS
 SELECT r.*,a.consent_id,s.participant_id,p.code participant_code,v.id campaign_revision_id,
 v.campaign_id,v.name campaign_name,src.corpus_id,v.kind,ci.item_revision_id,i.text prompt_text,i.asr source_asr_label,
 i.terms,i.reading,i.language,i.external_id,i.category,i.custom_label,i.import_id source_import_id,i.source_line,i.item_id,
 coalesce(rr.purpose,v.purpose) purpose,v.purpose campaign_purpose,rr.audio_status,rr.review_version,rr.reviewer_id,
 rr.reviewed_at,rr.reason,rr.qc_state,rr.qc_json,a.approved_recording_id,a.latest_take_id,a.current_playable_recording_id,
 s.accepted_at,s.deleted_at,coalesce(a.order_no,ci.position) position,
 n.candidate_label,n.label_source,n.label_revision,n.id annotation_id,n.label_status,n.actual_transcript,n.training_label,n.normalized_text,
 raw.id raw_asset_id,raw.sha256 file_hash,w.id standard_asset_id,a.current_playable_recording_id=r.id is_current,s.withdrawn_at
 FROM recordings r JOIN assignments a ON a.id=r.assignment_id JOIN recording_reviews rr ON rr.recording_id=r.id
 JOIN consents s ON s.id=a.consent_id JOIN participants p ON p.id=s.participant_id
 JOIN campaign_items ci ON ci.id=a.campaign_item_id JOIN campaign_revisions v ON v.id=ci.campaign_revision_id
 JOIN item_revisions i ON i.id=ci.item_revision_id JOIN items src ON src.id=i.item_id JOIN annotations n ON n.recording_id=r.id
 JOIN audio_assets raw ON raw.recording_id=r.id AND raw.role='raw'
 JOIN audio_assets w ON w.recording_id=r.id AND w.role='standard'
 WHERE n.label_revision=(SELECT MAX(label_revision) FROM annotations WHERE recording_id=r.id);
CREATE VIEW active_consents AS SELECT * FROM consents WHERE withdrawn_at IS NULL AND deleted_at IS NULL AND julianday(accepted_at,'+24 months')>julianday('now');
CREATE VIEW active_recordings AS SELECT * FROM recording_links WHERE withdrawn_at IS NULL AND deleted_at IS NULL AND julianday(accepted_at,'+24 months')>julianday('now');
PRAGMA user_version=2;
