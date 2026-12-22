-- Additive to store-v1. Only the local address is kept, never the draft or AI context.
CREATE TABLE IF NOT EXISTS reply_routes (
    request_id TEXT PRIMARY KEY REFERENCES reply_events(request_id) ON DELETE CASCADE,
    mode TEXT NOT NULL,
    account_ref TEXT NOT NULL,
    action TEXT NOT NULL,
    args TEXT NOT NULL,
    expires_at TEXT NOT NULL
);
