-- Migration 004: Add Reels/Post engagement & trending metrics to publish_logs
ALTER TABLE publish_logs ADD COLUMN fb_post_id TEXT NOT NULL DEFAULT '';
ALTER TABLE publish_logs ADD COLUMN views INTEGER NOT NULL DEFAULT 0;
ALTER TABLE publish_logs ADD COLUMN likes INTEGER NOT NULL DEFAULT 0;
ALTER TABLE publish_logs ADD COLUMN comments INTEGER NOT NULL DEFAULT 0;
ALTER TABLE publish_logs ADD COLUMN shares INTEGER NOT NULL DEFAULT 0;
ALTER TABLE publish_logs ADD COLUMN prev_views INTEGER NOT NULL DEFAULT 0;
ALTER TABLE publish_logs ADD COLUMN views_delta INTEGER NOT NULL DEFAULT 0;
ALTER TABLE publish_logs ADD COLUMN metrics_updated_at TEXT;

CREATE INDEX IF NOT EXISTS idx_publish_logs_fb_post_id ON publish_logs(fb_post_id);
CREATE INDEX IF NOT EXISTS idx_publish_logs_views ON publish_logs(views DESC);
CREATE INDEX IF NOT EXISTS idx_publish_logs_views_delta ON publish_logs(views_delta DESC);
CREATE INDEX IF NOT EXISTS idx_publish_logs_page_views ON publish_logs(page_id, views DESC);
