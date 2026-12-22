-- Compatible with existing v1 databases. Never copy the workflow or device address.
CREATE INDEX IF NOT EXISTS runs_created ON runs(created_at);
CREATE INDEX IF NOT EXISTS dispatch_run ON dispatches(run_id);
CREATE TABLE IF NOT EXISTS run_control (
    run_id TEXT PRIMARY KEY REFERENCES runs(run_id),
    generation TEXT NOT NULL,
    stop INTEGER NOT NULL DEFAULT 0,
    summary TEXT
);
CREATE TABLE IF NOT EXISTS button_events (
    source TEXT NOT NULL,
    boot TEXT NOT NULL,
    seq INTEGER NOT NULL,
    PRIMARY KEY (source, boot, seq)
);
-- First observed start of each boot, in local receive order. A delayed stop
-- cannot change which boot is current. Keep the v1 event keys unchanged.
CREATE TABLE IF NOT EXISTS button_boots (
    position INTEGER PRIMARY KEY,
    source TEXT NOT NULL,
    boot TEXT NOT NULL,
    UNIQUE (source, boot)
);
CREATE INDEX IF NOT EXISTS button_boots_source ON button_boots(source, position);
CREATE TABLE IF NOT EXISTS batch_parts (
    run_id TEXT NOT NULL REFERENCES runs(run_id) ON DELETE CASCADE,
    part TEXT NOT NULL,
    platform TEXT NOT NULL,
    topic INTEGER NOT NULL,
    status TEXT NOT NULL,
    stop INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (run_id, part)
);
CREATE TABLE IF NOT EXISTS run_attempts (
    run_id TEXT NOT NULL REFERENCES runs(run_id) ON DELETE CASCADE,
    generation TEXT NOT NULL,
    started_at TEXT NOT NULL,
    version TEXT NOT NULL,
    state TEXT NOT NULL,
    PRIMARY KEY (run_id, generation)
);
CREATE TABLE IF NOT EXISTS run_builds (
    run_id TEXT NOT NULL,
    generation TEXT NOT NULL,
    revision TEXT NOT NULL,
    capabilities TEXT NOT NULL,
    PRIMARY KEY (run_id, generation),
    FOREIGN KEY (run_id, generation) REFERENCES run_attempts ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS run_stats (
    run_id TEXT NOT NULL REFERENCES runs(run_id) ON DELETE CASCADE,
    generation TEXT NOT NULL,
    elapsed_ms INTEGER NOT NULL,
    counters TEXT NOT NULL,
    PRIMARY KEY (run_id, generation)
);
-- An independent read plan reserves child IDs before any worker starts.
-- A reserved ID has no matching runs row until that child creates its snapshot.
CREATE TABLE IF NOT EXISTS fleet_plans (
    fleet_id TEXT PRIMARY KEY,
    created_at TEXT NOT NULL,
    mode TEXT NOT NULL,
    definition TEXT NOT NULL,
    generation TEXT
);
CREATE TABLE IF NOT EXISTS fleet_jobs (
    fleet_id TEXT NOT NULL REFERENCES fleet_plans(fleet_id) ON DELETE CASCADE,
    position INTEGER NOT NULL,
    run_id TEXT NOT NULL UNIQUE,
    state TEXT NOT NULL DEFAULT 'queued',
    queued_ms INTEGER,
    detail TEXT,
    PRIMARY KEY (fleet_id, position)
);
CREATE TABLE IF NOT EXISTS derived_inputs (
    run_id TEXT NOT NULL,
    step_id TEXT NOT NULL,
    item_key TEXT NOT NULL,
    fingerprint TEXT NOT NULL,
    PRIMARY KEY (run_id, step_id, item_key),
    FOREIGN KEY (run_id, step_id, item_key) REFERENCES steps ON DELETE CASCADE
);
