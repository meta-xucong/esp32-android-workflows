-- Compatible with existing v1 databases. Never copy the workflow or device address.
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
CREATE TABLE IF NOT EXISTS batch_parts (
    run_id TEXT NOT NULL REFERENCES runs(run_id) ON DELETE CASCADE,
    part TEXT NOT NULL,
    platform TEXT NOT NULL,
    topic INTEGER NOT NULL,
    status TEXT NOT NULL,
    stop INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (run_id, part)
);
CREATE TABLE IF NOT EXISTS run_stats (
    run_id TEXT NOT NULL REFERENCES runs(run_id) ON DELETE CASCADE,
    generation TEXT NOT NULL,
    elapsed_ms INTEGER NOT NULL,
    counters TEXT NOT NULL,
    PRIMARY KEY (run_id, generation)
);
