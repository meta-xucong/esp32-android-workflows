-- Additive to store-v1. Only request UUIDs and local references are retained.
CREATE TABLE IF NOT EXISTS dispatches (
    mode TEXT NOT NULL,
    request_id TEXT NOT NULL,
    run_id TEXT NOT NULL REFERENCES runs(run_id),
    PRIMARY KEY (mode, request_id)
);
