CREATE TABLE dataset_versions (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    mode TEXT NOT NULL CHECK(mode IN ('training','general')),
    status TEXT NOT NULL CHECK(status IN ('published','restricted','invalid')),
    created_at TEXT NOT NULL,
    admin_id TEXT NOT NULL REFERENCES admins,
    formats_json TEXT NOT NULL,
    filters_json TEXT NOT NULL,
    report_json TEXT NOT NULL,
    archive_sha256 TEXT NOT NULL,
    archive_size INTEGER NOT NULL,
    restricted_at TEXT,
    restriction TEXT
);
CREATE TABLE dataset_members (
    dataset_version_id TEXT NOT NULL REFERENCES dataset_versions,
    recording_id TEXT NOT NULL REFERENCES recordings,
    campaign_id TEXT NOT NULL REFERENCES campaigns,
    consent_id TEXT NOT NULL REFERENCES consents,
    audio_asset_id TEXT NOT NULL REFERENCES audio_assets,
    annotation_revision_id TEXT NOT NULL REFERENCES annotations,
    purpose TEXT NOT NULL,
    wav_sha256 TEXT NOT NULL,
    document TEXT,
    PRIMARY KEY(dataset_version_id, recording_id)
);
CREATE INDEX dataset_by_consent ON dataset_members(consent_id);
CREATE INDEX dataset_by_recording ON dataset_members(recording_id);
CREATE INDEX dataset_by_audio ON dataset_members(wav_sha256);
CREATE TABLE consent_actions (
    id TEXT PRIMARY KEY,
    consent_id TEXT NOT NULL REFERENCES consents,
    admin_id TEXT NOT NULL REFERENCES admins,
    action TEXT NOT NULL CHECK(action IN ('withdraw', 'delete')),
    created_at TEXT NOT NULL,
    affected_versions TEXT NOT NULL
);
