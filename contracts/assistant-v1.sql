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
CREATE INDEX IF NOT EXISTS old_authors ON items(json_extract(context,'$._author'),state)
    WHERE json_extract(context,'$._author') IS NOT NULL;
CREATE TABLE IF NOT EXISTS events (
    job TEXT NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
    revision INTEGER NOT NULL,
    operation TEXT NOT NULL,
    changed INTEGER NOT NULL,
    recorded TEXT NOT NULL,
    PRIMARY KEY(job,revision)
);
CREATE TABLE IF NOT EXISTS draft_edits (
    job TEXT NOT NULL,
    number INTEGER NOT NULL,
    request TEXT,
    old_draft TEXT,
    old_state TEXT,
    details TEXT NOT NULL DEFAULT '[]',
    PRIMARY KEY(job,number),
    FOREIGN KEY(job,number) REFERENCES items(job,number) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS default_profile (
    slot INTEGER PRIMARY KEY CHECK(slot=1),
    name TEXT NOT NULL REFERENCES profiles(name) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS sequences (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    state TEXT NOT NULL DEFAULT 'active',
    created TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS sequence_parts (
    list_id TEXT NOT NULL REFERENCES sequences(id) ON DELETE CASCADE,
    position INTEGER NOT NULL,
    dependency INTEGER,
    request TEXT,
    job TEXT UNIQUE REFERENCES jobs(id),
    issue TEXT,
    failures INTEGER NOT NULL DEFAULT 0,
    paused_here INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY(list_id,position)
);
CREATE TABLE IF NOT EXISTS device_ai_bindings (
    device_id TEXT PRIMARY KEY,
    profile_name TEXT REFERENCES profiles(name) ON DELETE RESTRICT,
    knowledge_scope TEXT,
    revision INTEGER NOT NULL CHECK(revision>0),
    updated TEXT NOT NULL
);
PRAGMA user_version=6;
