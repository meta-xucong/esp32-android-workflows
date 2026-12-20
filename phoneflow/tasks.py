"""Local task control. Cancellation touches the host database only."""

import json
import time
from collections import Counter
from contextlib import contextmanager
from uuid import uuid4

from .device.queue import Foreground
from .storage import open_store, timestamp


class AlreadyRunning(Exception):
    pass


class StopSignal:
    """Combine Ctrl+C / button cancellation with targeted stop from a different process."""

    def __init__(self, event, db, run_id):
        self.event, self.db, self.run_id = event, db, run_id
        self.next_read = 0

    def set(self):
        self.event.set()

    def is_set(self):
        now = time.monotonic()
        if now >= self.next_read and not self.event.is_set():
            self.next_read = now + .08
            row = self.db.execute("SELECT stop FROM run_control WHERE run_id=?", (self.run_id,)).fetchone()
            if row and row[0]:
                self.event.set()
        return self.event.is_set()

    def wait(self, delay):
        self.event.wait(min(delay, .08))
        return self.is_set()


def lease(work_dir, run_id):
    return Foreground(run_id, work_dir / ".local" / "leases")


@contextmanager
def ownership(work_dir, run_id):
    lock = lease(work_dir, run_id)
    if not lock.try_acquire():
        raise AlreadyRunning
    try:
        yield
    finally:
        lock.release()


@contextmanager
def managed(store, run_id, control):
    event = control.stop
    with store.db:
        store.db.execute("INSERT OR REPLACE INTO run_control(run_id,generation) VALUES (?,?)",
                         (run_id, uuid4().hex))
        store.db.execute("UPDATE runs SET status='running',updated_at=? WHERE run_id=?",
                         (timestamp(), run_id))
    control.stop = StopSignal(event, store.db, run_id)
    try:
        yield
    finally:
        control.stop = event


def complete(store, result, elapsed_ms, counters):
    with store.db:
        store.db.execute("UPDATE run_control SET summary=? WHERE run_id=?",
                         (json.dumps(result), result["run_id"]))
        store.db.execute("UPDATE runs SET status=?,updated_at=? WHERE run_id=?",
                         (result["status"], timestamp(), result["run_id"]))
        store.db.execute(
            """INSERT INTO run_stats SELECT run_id,generation,?,? FROM run_control WHERE run_id=?""",
            (elapsed_ms, json.dumps(counters), result["run_id"]))


def stats(work_dir, run_id=None):
    with open_store(work_dir) as store:
        target = next(records(store, work_dir, run_id), None)
        if not target:
            raise LookupError
        rid = target[0]["run_id"]
        elapsed, invocations, counters = totals(store.db, rid)
        return {"status": "completed", "run_id": rid, "invocations": invocations,
                **({"elapsed_ms": elapsed, **counters} if invocations else {})}


def totals(db, rid):
    counters = Counter(dict.fromkeys(("device_calls", "host_calls", "layout_reads",
                                     "screenshots", "reconnects", "retries"), 0))
    elapsed = invocations = 0
    for duration, raw in db.execute(
            "SELECT elapsed_ms,counters FROM run_stats WHERE run_id=?", (rid,)):
        elapsed += duration
        invocations += 1
        counters.update(json.loads(raw))
    return elapsed, invocations, counters


def records(store, work_dir, run_id=None, active=False):
    sql = """SELECT r.run_id, r.workflow, r.status, c.generation, c.stop, c.summary
             FROM runs r LEFT JOIN run_control c ON c.run_id=r.run_id"""
    if run_id:
        sql += " WHERE r.run_id=?"
    elif active:
        sql += " WHERE r.status='running'"
    # Two processes can insert on the same system clock tick.
    sql += " ORDER BY r.created_at DESC, r.rowid DESC"
    if not active:
        sql += " LIMIT 1"
    for rid, workflow, status, generation, stop, summary in store.db.execute(
            sql, (run_id,) if run_id else ()).fetchall():
        if status == "running":
            lock = lease(work_dir, rid)
            if lock.try_acquire():
                lock.release()
                status = "interrupted"
            elif stop:
                status = "stop_requested"
        if active and status not in {"running", "stop_requested"}:
            continue
        details = json.loads(summary) if summary else {}
        if workflow == "batch_review" and not summary:
            details["parts"] = parts(store.db, rid)
        yield ({**details, "run_id": rid,
                "workflow": workflow, "status": status}, generation)


def parts(db, run_id):
    return [{"id": key, "platform": platform, "topic": topic, "status": state}
            for key, platform, topic, state in db.execute(
                "SELECT part,platform,topic,status FROM batch_parts WHERE run_id=? ORDER BY rowid",
                (run_id,))]


def stop_part(work_dir, run_id, part):
    with open_store(work_dir) as store, store.db:
        changed = store.db.execute(
            """UPDATE batch_parts SET stop=1 WHERE run_id=? AND part=?
               AND status IN ('queued','running') AND EXISTS
               (SELECT 1 FROM runs WHERE run_id=? AND status='running')""",
            (run_id, part, run_id)).rowcount
        return {"status": "stop_requested" if changed else "not_running", "run_id": run_id, "part": part}


def status(work_dir, run_id=None, active=False):
    with open_store(work_dir) as store:
        rows = [info for info, _ in records(store, work_dir, run_id, active)]
        if active:
            return {"status": "ok", "active": rows}
        if not rows:
            raise LookupError
        return rows[0]


def stop(work_dir, run_id=None):
    with open_store(work_dir) as store:
        rows = list(records(store, work_dir, run_id, active=True))
        owner = run_id or (rows[0][0]["run_id"] if len(rows) == 1 else None)
        if owner:
            with store.db:
                now = timestamp()
                cancelled = store.db.execute(
                    """UPDATE reply_events SET status='cancelled', updated_at=?
                       WHERE run_id=? AND status IN ('pending','preparing')
                       AND EXISTS (SELECT 1 FROM reply_routes
                                   WHERE request_id=reply_events.request_id AND expires_at>?)""",
                    (now, owner, now),
                ).rowcount
            if cancelled and not rows:
                return {"status": "cancelled", "run_id": owner, "replies_cancelled": cancelled}
        if len(rows) != 1:
            return {"status": "not_running" if not rows else "ambiguous", "active": len(rows)}
        info, generation = rows[0]
        with store.db:
            changed = store.db.execute(
                """UPDATE run_control SET stop=1 WHERE run_id=? AND generation=? AND summary IS NULL""",
                (info["run_id"], generation)).rowcount
        return {"status": "stop_requested" if changed else "not_running", "run_id": info["run_id"]}
