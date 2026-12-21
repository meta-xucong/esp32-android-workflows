"""SQLite snapshots for runs and independent work items."""

import json
import sqlite3
import time
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

SCHEMA = Path(__file__).resolve().parents[1] / "contracts" / "store-v1.sql"


@dataclass(frozen=True)
class Outcome:
    status: str
    attempts: int
    output: dict | None = None
    error_code: str | None = None


def timestamp():
    return datetime.now(UTC).isoformat()


@contextmanager
def open_store(work_dir: Path):
    directory = work_dir / ".local"
    directory.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(directory / "runs.sqlite3", timeout=3)) as db:
        db.execute("PRAGMA foreign_keys = ON")
        # Readers must coexist with task writers even on slow local disks.
        # Keep the final submission reservation durable before the actual gesture.
        try:
            db.execute("PRAGMA journal_mode = WAL").fetchone()
        except sqlite3.OperationalError as exc:
            if (exc.sqlite_errorcode & 0xFF) not in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
                raise
            # Concurrent first opens can race on SQLite's one-time journal switch.
            time.sleep(.05)
            db.execute("PRAGMA journal_mode = WAL").fetchone()
        db.execute("PRAGMA synchronous = FULL")
        if db.execute("PRAGMA user_version").fetchone()[0] == 0:
            db.executescript(SCHEMA.read_text(encoding="utf-8"))
        db.executescript(SCHEMA.with_name("publish-v1.sql").read_text(encoding="utf-8"))
        db.executescript(SCHEMA.with_name("control-v1.sql").read_text(encoding="utf-8"))
        db.executescript(SCHEMA.with_name("replies-v1.sql").read_text(encoding="utf-8"))
        yield Store(db, work_dir)


class Store:
    def __init__(self, db, work_dir=None):
        self.work_dir = work_dir
        self.db = db

    def create(self, snapshot: dict, run_id=None) -> str:
        run_id, now = run_id or uuid4().hex, timestamp()
        with self.db:
            self.db.execute(
                """INSERT INTO runs(run_id, workflow, device, status, snapshot, created_at, updated_at)
                   VALUES (?, ?, ?, 'running', ?, ?, ?)""",
                (run_id, snapshot["flow"]["name"], snapshot.get("device", "mock"),
                 json.dumps(snapshot), now, now),
            )
        return run_id

    def snapshot(self, run_id):
        row = self.db.execute("SELECT snapshot FROM runs WHERE run_id = ?", (run_id,)).fetchone()
        if row is None:
            raise LookupError("No saved run")
        return json.loads(row[0])

    def load(self, run_id: str) -> tuple[dict, dict[tuple[str, str], Outcome]]:
        return self.snapshot(run_id), self.outcomes(run_id)

    def outcomes(self, run_id, *, parts_only=False):
        # Batch re-exports only need source records, not the duplicate combined payload.
        where = " AND instr(step_id, '/') > 0" if parts_only else ""
        results = self.db.execute(
            """SELECT step_id, item_key, status, attempts, output, error_code
               FROM steps WHERE run_id = ?""" + where,
            (run_id,),
        )
        values = {
            (step, key): Outcome(status, attempts, json.loads(output) if output else None, error)
            for step, key, status, attempts, output, error in results
        }
        combined = values.get(("combined", "-"))
        if combined and combined.output == {"_from_parts": 1}:
            from . import batch, local, tasks
            spec = self.db.execute("SELECT json_extract(snapshot,'$.batch') FROM runs WHERE run_id=?",
                                   (run_id,)).fetchone()[0]
            if spec:
                groups = batch.groups(json.loads(spec), tasks.parts(self.db, run_id), values)
                values["combined", "-"] = Outcome(combined.status, combined.attempts,
                                                  local.research(None, groups=groups), combined.error_code)
        return values

    def save(self, run_id: str, step: dict, item_key: str, result: Outcome, *, reply_id=None, input_key=None):
        payload = result.output
        if (step["id"] == "combined" and step["action"] == "data.research" and payload is not None
                and self.db.execute("SELECT 1 FROM batch_parts WHERE run_id=? LIMIT 1", (run_id,)).fetchone()):
            payload = {"_from_parts": 1}
        output = json.dumps(payload, ensure_ascii=False, separators=(",", ":")) if payload is not None else None
        with self.db:
            self.db.execute(
                """INSERT INTO steps(run_id,step_id,item_key,action,status,attempts,output,error_code)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(run_id,step_id,item_key) DO UPDATE SET
                   status=excluded.status, attempts=excluded.attempts,
                   output=excluded.output, error_code=excluded.error_code
                   WHERE steps.status NOT IN ('submitted','simulated')
                   AND (steps.status != 'unknown' OR excluded.status != 'skipped')""",
                (run_id, step["id"], item_key, step["action"], result.status,
                 result.attempts, output, result.error_code),
            )
            if input_key is not None:
                self.db.execute("INSERT OR REPLACE INTO derived_inputs VALUES (?,?,?,?)",
                                (run_id, step["id"], item_key, input_key))
            if reply_id and result.status in {"submitted", "simulated"}:
                self.db.execute(
                    """UPDATE reply_events SET status=?, updated_at=?
                       WHERE request_id=? AND status='unknown'""",
                    (result.status, timestamp(), reply_id),
                )

    def dispatched(self, mode, request_id, *, include_reserved=False):
        sql = "SELECT 1 FROM dispatches WHERE mode=:mode AND request_id=:rid"
        if include_reserved:
            sql += " UNION ALL SELECT 1 FROM reply_routes WHERE mode=:mode AND request_id=:rid"
        return self.db.execute(sql, {"mode": mode, "rid": request_id}).fetchone() is not None

    def claim(self, mode, request_id, run_id, step, item_key, *, reply=False):
        """Atomically reserve both the request and this run's final gesture."""
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            if self.dispatched(mode, request_id, include_reserved=not reply):
                return False
            # A cancellation before this transaction wins. From here on, neither
            # an expired callback nor an ordinary resume can repeat the gesture.
            if reply:
                now = timestamp()
                changed = self.db.execute(
                    """UPDATE reply_events SET status='unknown', updated_at=?
                       WHERE request_id=? AND status='preparing' AND request_id IN
                       (SELECT request_id FROM reply_routes WHERE request_id=? AND mode=?
                        AND action=? AND expires_at>?)""",
                    (now, request_id, request_id, mode, step["action"], now),
                ).rowcount
                if not changed:
                    return False
            self.db.execute("INSERT INTO dispatches VALUES (?,?,?)", (mode, request_id, run_id))
            self.db.execute(
                """INSERT INTO steps(run_id,step_id,item_key,action,status,attempts,error_code)
                   VALUES (?,?,?,?,'unknown',1,'interrupted_submission')""",
                (run_id, step["id"], item_key, step["action"]),
            )
        return True
