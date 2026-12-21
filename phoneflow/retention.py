"""Report storage use or archive one explicitly selected, finished observation."""

import sqlite3
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from . import tasks
from .storage import open_store


ELIGIBLE = """(r.status='completed' OR (r.status='partial' AND r.workflow='repair_gaps'
    AND json_type(r.snapshot,'$.repair.base')='object'))
    AND json_extract(r.snapshot,'$.permit_digest') IS NULL
    AND NOT EXISTS(SELECT 1 FROM dispatches d WHERE d.run_id=r.run_id)
    AND NOT EXISTS(SELECT 1 FROM reply_events e WHERE e.run_id=r.run_id)
    AND NOT EXISTS(SELECT 1 FROM steps s WHERE s.run_id=r.run_id
                   AND s.status NOT IN ('completed','skipped'))
    AND EXISTS(SELECT 1 FROM steps s WHERE s.run_id=r.run_id AND s.status='completed'
               AND (s.action LIKE '%.review' OR s.action LIKE '%.comments' OR s.action='data.research'))"""


def usage(root):
    groups = {"database": 0, "reports": 0, "statistics": 0, "leases": 0, "archives": 0, "backups": 0}
    local = root / ".local"
    for folder, group in ((root / "outputs", "reports"), (local / "leases", "leases"),
                          (local / "archives", "archives"), (local / "state-backups", "backups")):
        for path in folder.rglob("*"):
            if path.is_file() and not path.is_symlink():
                key = "statistics" if group == "reports" and path.name == "stress.json" else group
                try:
                    groups[key] += path.stat().st_size
                except FileNotFoundError:
                    continue
    for path in local.glob("runs.sqlite3*"):
        try:
            groups["database"] += path.stat().st_size
        except FileNotFoundError:
            pass
    eligible = 0
    db_path = local / "runs.sqlite3"
    if db_path.is_file():
        with closing(sqlite3.connect(db_path.resolve().as_uri() + "?mode=ro", uri=True, timeout=3)) as db:
            tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if {"dispatches", "reply_events", "runs", "steps"} <= tables:
                eligible = db.execute("SELECT count(*) FROM runs r WHERE " + ELIGIBLE).fetchone()[0]
    return {"status": "completed", "bytes": groups, "eligible": eligible}


def copy_run(root, run_id):
    """Read a consistent snapshot. Publish the private, re-exportable copy atomically."""
    folder = root / ".local" / "archives"
    with tasks.ownership(root, run_id), open_store(root) as source:
        source.db.execute("BEGIN")
        if not source.db.execute("SELECT 1 FROM runs r WHERE r.run_id=? AND " + ELIGIBLE,
                                 (run_id,)).fetchone():
            raise PermissionError
        folder.mkdir(parents=True, exist_ok=True)
        dest = folder / uuid4().hex
        with TemporaryDirectory(dir=folder) as tmp:
            staged = Path(tmp) / "run"
            with open_store(staged) as target, target.db:
                for table in ("runs", "steps", "derived_inputs", "run_control", "batch_parts",
                              "run_stats", "run_attempts", "run_builds"):
                    cursor = source.db.execute(f"SELECT * FROM {table} WHERE run_id=?", (run_id,))
                    values = ",".join("?" for _ in cursor.description)
                    target.db.executemany(f"INSERT INTO {table} VALUES ({values})", cursor)
                if target.db.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
                    raise sqlite3.DatabaseError("Archive failed integrity check")
            staged.replace(dest)
    return {"status": "completed", "run_id": run_id, "path": str(dest)}
