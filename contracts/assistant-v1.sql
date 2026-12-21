-- Local work only. This database never carries a permit, device credential or dispatch.
CREATE TABLE IF NOT EXISTS profiles (
    name TEXT PRIMARY KEY,
    revision INTEGER NOT NULL,
    body TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY,
    source TEXT NOT NULL,
    goal TEXT NOT NULL,
    kind TEXT NOT NULL,
    policy TEXT NOT NULL,
    settings TEXT NOT NULL,
    max_targets INTEGER NOT NULL,
    phase TEXT NOT NULL,
    paused INTEGER NOT NULL DEFAULT 0,
    revision INTEGER NOT NULL DEFAULT 1,
    created TEXT NOT NULL,
    updated TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS recent_jobs ON jobs(updated DESC);
CREATE TABLE IF NOT EXISTS items (
    job TEXT NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
    number INTEGER NOT NULL,
    origin_key TEXT NOT NULL,
    platform TEXT NOT NULL,
    context TEXT,
    state TEXT NOT NULL DEFAULT 'new',
    reason TEXT,
    priority INTEGER,
    draft TEXT,
    question TEXT,
    PRIMARY KEY (job,number),
    UNIQUE (job,origin_key)
);
CREATE INDEX IF NOT EXISTS task_step ON items(job,state,number);
CREATE INDEX IF NOT EXISTS old_targets ON items(origin_key,state);
CREATE TABLE IF NOT EXISTS events (
    job TEXT NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
    revision INTEGER NOT NULL,
    operation TEXT NOT NULL,
    changed INTEGER NOT NULL,
    recorded TEXT NOT NULL,
    PRIMARY KEY(job,revision)
);
