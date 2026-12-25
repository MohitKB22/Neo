-- Memory returns in 2.2, managed in Settings > Memory.
-- Rows saved by PRIVIA 2.0 stay and are marked as restored.
ALTER TABLE memories ADD COLUMN status TEXT NOT NULL DEFAULT 'kept';
-- restored: from PRIVIA 2.0; told: you asked Neo to remember it; suggested: Neo
-- suggested it and you kept it; added: you added it in Settings.
ALTER TABLE memories ADD COLUMN source TEXT NOT NULL DEFAULT 'restored';
-- The database or file a memory is about, if any.
ALTER TABLE memories ADD COLUMN subject TEXT;
CREATE INDEX idx_memories_status ON memories(status, updated_at DESC);
