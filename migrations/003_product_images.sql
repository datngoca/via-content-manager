-- Migration 003: Cache product preview images fetched from product/video URLs
CREATE TABLE IF NOT EXISTS product_images (
    url TEXT PRIMARY KEY,
    image_url TEXT NOT NULL DEFAULT '',
    final_url TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'ok' CHECK (status IN ('ok', 'not_found')),
    fetched_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);
