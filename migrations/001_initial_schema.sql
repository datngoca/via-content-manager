-- Migration 001: Initial schema for Via, Group, Page, Content Plan, and Publish Logs
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS vias (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    uid TEXT NOT NULL DEFAULT '',
    n8n_credential_id TEXT NOT NULL DEFAULT '',
    proxy TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'checkpoint', 'disabled')),
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);

CREATE TABLE IF NOT EXISTS groups (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    slug TEXT NOT NULL UNIQUE,
    description TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);

CREATE TABLE IF NOT EXISTS pages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    page_name TEXT NOT NULL,
    page_id TEXT NOT NULL UNIQUE,
    via_id INTEGER REFERENCES vias(id) ON DELETE SET NULL,
    group_id INTEGER REFERENCES groups(id) ON DELETE SET NULL,
    status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'paused', 'die')),
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);

CREATE TABLE IF NOT EXISTS contents (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    group_id INTEGER NOT NULL REFERENCES groups(id) ON DELETE CASCADE,
    caption TEXT NOT NULL DEFAULT '',
    video_url TEXT NOT NULL,
    video_id TEXT NOT NULL DEFAULT '',
    product_links TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'scheduled' CHECK (status IN ('scheduled', 'processing', 'posted', 'error')),
    scheduled_at TEXT,
    posted_at TEXT,
    status_detail TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);

CREATE TABLE IF NOT EXISTS publish_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    content_id INTEGER NOT NULL REFERENCES contents(id) ON DELETE CASCADE,
    page_id INTEGER REFERENCES pages(id) ON DELETE SET NULL,
    fb_page_id TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL CHECK (status IN ('success', 'failed')),
    post_url TEXT NOT NULL DEFAULT '',
    error_message TEXT NOT NULL DEFAULT '',
    posted_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);

-- Indexes for fast filtering and n8n polling
CREATE INDEX IF NOT EXISTS idx_vias_status ON vias(status);
CREATE INDEX IF NOT EXISTS idx_pages_via_id ON pages(via_id);
CREATE INDEX IF NOT EXISTS idx_pages_group_id ON pages(group_id);
CREATE INDEX IF NOT EXISTS idx_pages_status ON pages(status);
CREATE INDEX IF NOT EXISTS idx_contents_group_status ON contents(group_id, status);
CREATE INDEX IF NOT EXISTS idx_contents_status_scheduled ON contents(status, scheduled_at, id);
CREATE INDEX IF NOT EXISTS idx_contents_posted_at ON contents(posted_at);
CREATE INDEX IF NOT EXISTS idx_publish_logs_content_id ON publish_logs(content_id);
CREATE INDEX IF NOT EXISTS idx_publish_logs_page_id ON publish_logs(page_id);
