-- Migration 002: Add priority column to contents for custom n8n execution order
ALTER TABLE contents ADD COLUMN priority INTEGER NOT NULL DEFAULT 0;

CREATE INDEX IF NOT EXISTS idx_contents_n8n_queue
ON contents(group_id, status, priority DESC, scheduled_at ASC, id ASC);
