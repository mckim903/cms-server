-- PKM CMS v1 Schema (SQLite)
-- 멱등성 보장을 위한 설계:
--   * notes.source_path = UNIQUE → INSERT OR REPLACE
--   * note_tags/note_entities = composite PK → INSERT OR IGNORE
--   * tags.name = UNIQUE, entities.name+type = UNIQUE → INSERT OR IGNORE

PRAGMA foreign_keys = ON;
PRAGMA journal_mode = WAL;

-- ============================================================================
-- Notes (main content)
-- ============================================================================
CREATE TABLE IF NOT EXISTS notes (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    source_path     TEXT UNIQUE NOT NULL,
    title           TEXT,
    body_md         TEXT,
    content_hash    TEXT NOT NULL,
    word_count      INTEGER DEFAULT 0,
    created_at      TEXT,
    updated_at      TEXT,
    synced_at       TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_notes_updated ON notes(updated_at);
CREATE INDEX IF NOT EXISTS idx_notes_synced ON notes(synced_at);
CREATE INDEX IF NOT EXISTS idx_notes_hash ON notes(content_hash);

-- ============================================================================
-- Tags
-- ============================================================================
CREATE TABLE IF NOT EXISTS tags (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    name    TEXT UNIQUE NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_tags_name ON tags(name);

CREATE TABLE IF NOT EXISTS note_tags (
    note_id     INTEGER NOT NULL,
    tag_id      INTEGER NOT NULL,
    PRIMARY KEY (note_id, tag_id),
    FOREIGN KEY (note_id) REFERENCES notes(id) ON DELETE CASCADE,
    FOREIGN KEY (tag_id)  REFERENCES tags(id)  ON DELETE CASCADE
);

-- ============================================================================
-- Entities (people, projects, concepts)
-- ============================================================================
CREATE TABLE IF NOT EXISTS entities (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    type            TEXT NOT NULL,        -- person / project / concept / etc
    name            TEXT NOT NULL,
    properties_json TEXT,
    created_at      TEXT,
    UNIQUE(type, name)
);
CREATE INDEX IF NOT EXISTS idx_entities_type ON entities(type);
CREATE INDEX IF NOT EXISTS idx_entities_name ON entities(name);

CREATE TABLE IF NOT EXISTS note_entities (
    note_id     INTEGER NOT NULL,
    entity_id   INTEGER NOT NULL,
    relation    TEXT DEFAULT 'mentioned',
    PRIMARY KEY (note_id, entity_id, relation),
    FOREIGN KEY (note_id)   REFERENCES notes(id)     ON DELETE CASCADE,
    FOREIGN KEY (entity_id) REFERENCES entities(id)  ON DELETE CASCADE
);

-- ============================================================================
-- FTS5 (full-text search) — virtual table
-- ============================================================================
CREATE VIRTUAL TABLE IF NOT EXISTS notes_fts USING fts5(
    title,
    body_md,
    content='notes',
    content_rowid='id',
    tokenize='unicode61 remove_diacritics 2'
);

-- FTS triggers (keep FTS in sync with notes)
CREATE TRIGGER IF NOT EXISTS notes_ai AFTER INSERT ON notes BEGIN
    INSERT INTO notes_fts(rowid, title, body_md)
    VALUES (new.id, new.title, new.body_md);
END;
CREATE TRIGGER IF NOT EXISTS notes_ad AFTER DELETE ON notes BEGIN
    INSERT INTO notes_fts(notes_fts, rowid, title, body_md)
    VALUES('delete', old.id, old.title, old.body_md);
END;
CREATE TRIGGER IF NOT EXISTS notes_au AFTER UPDATE ON notes BEGIN
    INSERT INTO notes_fts(notes_fts, rowid, title, body_md)
    VALUES('delete', old.id, old.title, old.body_md);
    INSERT INTO notes_fts(rowid, title, body_md)
    VALUES (new.id, new.title, new.body_md);
END;

-- ============================================================================
-- Sync metadata (DB-side; state.json is file-side)
-- ============================================================================
CREATE TABLE IF NOT EXISTS sync_log (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at      TEXT NOT NULL,
    finished_at     TEXT,
    status          TEXT NOT NULL,    -- success / error / partial
    files_seen      INTEGER DEFAULT 0,
    files_synced    INTEGER DEFAULT 0,
    files_skipped   INTEGER DEFAULT 0,
    error_message   TEXT
);
CREATE INDEX IF NOT EXISTS idx_sync_started ON sync_log(started_at);
