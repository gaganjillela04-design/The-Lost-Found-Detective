-- The Lost & Found Detective — Supabase Postgres + Storage Schema
-- Run this once in the Supabase SQL Editor before enabling STORAGE_BACKEND=supabase.

-- 1. Core tables
CREATE TABLE IF NOT EXISTS items (
    id TEXT PRIMARY KEY,
    report_type TEXT NOT NULL,
    category TEXT NOT NULL,
    description TEXT NOT NULL,
    private_notes TEXT NOT NULL DEFAULT '',
    event_timestamp TIMESTAMPTZ NOT NULL,
    location TEXT NOT NULL,
    contact_name TEXT NOT NULL,
    contact_email TEXT NOT NULL,
    token_hash TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'reported',
    public_attributes JSONB NOT NULL DEFAULT '{}'::jsonb,
    private_details JSONB NOT NULL DEFAULT '{}'::jsonb,
    embedding JSONB NOT NULL DEFAULT '[]'::jsonb,
    embedding_model TEXT NOT NULL DEFAULT 'fallback',
    embedding_dim INTEGER NOT NULL DEFAULT 0,
    image_key TEXT,
    blurred_image_key TEXT,
    is_sensitive_id BOOLEAN NOT NULL DEFAULT FALSE,
    agent_logs JSONB NOT NULL DEFAULT '[]'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS matches (
    id TEXT PRIMARY KEY,
    lost_item_id TEXT NOT NULL REFERENCES items (id) ON DELETE CASCADE,
    found_item_id TEXT NOT NULL REFERENCES items (id) ON DELETE CASCADE,
    score DOUBLE PRECISION NOT NULL,
    breakdown JSONB NOT NULL DEFAULT '{}'::jsonb,
    explanation TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (lost_item_id, found_item_id)
);

CREATE TABLE IF NOT EXISTS claims (
    id TEXT PRIMARY KEY,
    match_id TEXT NOT NULL UNIQUE REFERENCES matches (id) ON DELETE CASCADE,
    lost_item_id TEXT NOT NULL REFERENCES items (id) ON DELETE CASCADE,
    found_item_id TEXT NOT NULL REFERENCES items (id) ON DELETE CASCADE,
    questions JSONB NOT NULL DEFAULT '[]'::jsonb,
    attempts_used INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'awaiting_answers',
    last_confidence DOUBLE PRECISION,
    last_verdicts JSONB NOT NULL DEFAULT '[]'::jsonb,
    last_feedback TEXT NOT NULL DEFAULT '',
    pickup_plan JSONB,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS notifications (
    id TEXT PRIMARY KEY,
    item_id TEXT NOT NULL REFERENCES items (id) ON DELETE CASCADE,
    notification_type TEXT NOT NULL,
    title TEXT NOT NULL,
    message TEXT NOT NULL,
    related_id TEXT,
    read BOOLEAN NOT NULL DEFAULT FALSE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- 2. Indexes for filtering, matching, and chronological sorting
CREATE INDEX IF NOT EXISTS idx_items_report_type ON items (report_type);
CREATE INDEX IF NOT EXISTS idx_items_category ON items (category);
CREATE INDEX IF NOT EXISTS idx_items_status ON items (status);
CREATE INDEX IF NOT EXISTS idx_items_created_at ON items (created_at DESC);
CREATE INDEX IF NOT EXISTS idx_items_location ON items (location);
CREATE INDEX IF NOT EXISTS idx_items_event_timestamp ON items (event_timestamp DESC);

CREATE INDEX IF NOT EXISTS idx_matches_lost_item_id ON matches (lost_item_id);
CREATE INDEX IF NOT EXISTS idx_matches_found_item_id ON matches (found_item_id);
CREATE INDEX IF NOT EXISTS idx_matches_score ON matches (score DESC);

CREATE INDEX IF NOT EXISTS idx_claims_lost_item_id ON claims (lost_item_id);
CREATE INDEX IF NOT EXISTS idx_claims_found_item_id ON claims (found_item_id);

CREATE INDEX IF NOT EXISTS idx_notifications_item_id_created
    ON notifications (item_id, created_at DESC);

-- 3. Row Level Security: enabled on every table with NO public policies.
-- Only the server-side SUPABASE_SERVICE_ROLE_KEY bypasses RLS.
ALTER TABLE items ENABLE ROW LEVEL SECURITY;
ALTER TABLE matches ENABLE ROW LEVEL SECURITY;
ALTER TABLE claims ENABLE ROW LEVEL SECURITY;
ALTER TABLE notifications ENABLE ROW LEVEL SECURITY;

-- 4. Private Supabase Storage bucket for uploaded originals and blurred thumbnails.
-- Served strictly via the FastAPI /api/reports/{item_id}/image route (never public).
INSERT INTO storage.buckets (id, name, public)
VALUES ('item-images', 'item-images', FALSE)
ON CONFLICT (id) DO UPDATE SET public = FALSE;
