-- Databases Neo can answer questions from (Neo 2.2).
-- Passwords are never stored here: they live in the SecretStore under
-- "db_password:<id>", the same place as cloud API keys.
CREATE TABLE database_connections (
    id              TEXT PRIMARY KEY,
    name            TEXT NOT NULL UNIQUE,
    kind            TEXT NOT NULL CHECK (kind IN ('postgres', 'mysql', 'sqlite')),
    host            TEXT,
    port            INTEGER,
    database_name   TEXT,
    username        TEXT,
    path            TEXT,
    ssl_mode        TEXT NOT NULL DEFAULT 'auto',
    allow_writes    INTEGER NOT NULL DEFAULT 0,
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL
);
