-- Files the user gave Neo (uploaded or dropped). Neo keeps its own copy under
-- <data dir>/uploads/<id>/<name>; deleting one never touches the original.
CREATE TABLE uploads (
    id          TEXT PRIMARY KEY,
    name        TEXT NOT NULL,
    stored_path TEXT NOT NULL UNIQUE,
    size_bytes  INTEGER NOT NULL DEFAULT 0,
    media_type  TEXT NOT NULL DEFAULT '',
    sha256      TEXT NOT NULL,
    created_at  TEXT NOT NULL
);
CREATE INDEX idx_uploads_created ON uploads(created_at DESC);
