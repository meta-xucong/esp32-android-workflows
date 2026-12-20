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
