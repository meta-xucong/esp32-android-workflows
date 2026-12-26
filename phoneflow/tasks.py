"""Local task control. Cancellation touches the host database only."""

import json
import time
from collections import Counter
from contextlib import contextmanager
from uuid import uuid4

from . import __version__, build_info
from .device.queue import Foreground
from .storage import open_store, timestamp

STAT_COUNTERS = ("device_calls", "host_calls", "layout_reads", "screenshots", "reconnects", "retries")


class AlreadyRunning(Exception):
    pass


def marker(work_dir, generation):
    # Only generation tokens created by managed() become file names.
    if not generation or len(generation) != 32 or any(c not in "0123456789abcdef" for c in generation):
        raise ValueError("Invalid generation")
    return work_dir / ".local" / "stops" / generation


class StopSignal:
    """Combine Ctrl+C / button cancellation with targeted stop from a different process."""

    def __init__(self, event, db, run_id, signal):
        self.signal = signal
        self.event, self.db, self.run_id = event, db, run_id
        self.next_read = 0

    def set(self):
        self.event.set()

    def is_set(self, *, force=False):
        now = time.monotonic()
        if (force or now >= self.next_read) and not self.event.is_set():
            self.next_read = now + .08
            row = self.db.execute("SELECT stop FROM run_control WHERE run_id=?", (self.run_id,)).fetchone()
            if self.signal.exists() or (row and row[0]):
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
    generation = uuid4().hex
    signal = marker(store.work_dir, generation)
    with store.db:
        store.db.execute("UPDATE run_attempts SET state='abandoned' WHERE run_id=? AND state='running'",
                         (run_id,))
        store.db.execute("INSERT INTO run_attempts VALUES (?,?,?,?,'running')",
                         (run_id, generation, timestamp(), __version__))
        store.db.execute("INSERT INTO run_builds VALUES (?,?,?,?)",
                         (run_id, generation, build_info.commit(), json.dumps(build_info.CAPABILITIES)))
        store.db.execute("INSERT OR REPLACE INTO run_control(run_id,generation) VALUES (?,?)",
                         (run_id, generation))
        store.db.execute("UPDATE runs SET status='running',updated_at=? WHERE run_id=?",
                         (timestamp(), run_id))
    control.stop = StopSignal(event, store.db, run_id, signal)
    try:
        yield
    finally:
        control.stop = event
        try:
            signal.unlink(missing_ok=True)
        except OSError:
            pass  # Stale generation tokens never affect a new attempt.


def complete(store, result, elapsed_ms, counters):
    with store.db:
        store.db.execute("UPDATE run_attempts SET state=? WHERE run_id=? AND state='running'",
                         (result["status"], result["run_id"]))
        store.db.execute("UPDATE run_control SET summary=? WHERE run_id=?",
                         (json.dumps(result), result["run_id"]))
        store.db.execute("UPDATE runs SET status=?,updated_at=? WHERE run_id=?",
                         (result["status"], timestamp(), result["run_id"]))
        store.db.execute(
            """INSERT INTO run_stats SELECT run_id,generation,?,? FROM run_control WHERE run_id=?""",
            (elapsed_ms, json.dumps(counters), result["run_id"]))


def stats(work_dir, run_id=None, *, device=None, brief=False):
    if brief:
        from .task_summary import read
        return read(work_dir, run_id, device=device, stats=True)
    with open_store(work_dir) as store:
        store.db.execute("BEGIN")
        target = next(records(store, work_dir, run_id, device=device, headers_only=True), None)
        if not target:
            raise LookupError
        rid = target[0]["run_id"]
        elapsed, invocations, counters = totals(store.db, rid)
        result = {"status": "completed", "run_id": rid, "invocations": invocations,
                  **({"elapsed_ms": elapsed, **counters} if invocations else {})}
        attempts = []
        for version, state, ms, revision, capabilities in store.db.execute(
                """SELECT a.version,a.state,s.elapsed_ms,b.revision,b.capabilities FROM run_attempts a
                   LEFT JOIN run_stats s USING(run_id,generation)
                   LEFT JOIN run_builds b USING(run_id,generation) WHERE a.run_id=?
                   AND (s.run_id IS NOT NULL OR a.state IN ('running','abandoned')) ORDER BY a.rowid""", (rid,)):
            if state == "running" and target[0]["status"] == "interrupted":
                state = "abandoned"
            attempts.append({"version": version, "state": state, "elapsed_ms": ms,
                             "commit": revision or "unknown",
                             "capabilities": json.loads(capabilities) if capabilities else None})
        if attempts:
            raw = store.db.execute("SELECT json_extract(snapshot, '$.requires') FROM runs WHERE run_id=?",
                                   (rid,)).fetchone()[0]
            result["requires"] = json.loads(raw) if raw else None
            incomplete = sum(row["elapsed_ms"] is None for row in attempts)
            result.update(attempts=attempts, incomplete=incomplete, invocations=invocations + incomplete,
                          actions=action_stats(store.db, rid))
        return result


def action_stats(db, rid):
    """Per logical step. Never infer actual delivery from a submitted gesture."""
    totals = {}
    for action, status, tries, output in db.execute(
            "SELECT action,status,attempts,output FROM steps WHERE run_id=?", (rid,)):
        group = totals.setdefault(action, Counter())
        group[status] += 1
        if not tries:
            group["not_started"] += 1
            continue
        group["recorded"] += 1
        if status in ("completed", "skipped"):
            group["decided"] += 1
        if tries > 1:
            group["retried"] += 1
        if status == "completed":
            group["first" if tries == 1 else "recovered"] += 1
            if action.endswith(".review"):
                for note in json.loads(output or "{}").get("notes", []):
                    key = ("visible" if note.get("comments") else
                           "zero" if note.get("comments_total") == 0 else "no_visible_text")
                    group[key] += 1
                    if not note.get("author_ref"):
                        group["missing_author"] += 1
    return totals


def totals(db, rid):
    counters = Counter(dict.fromkeys(STAT_COUNTERS, 0))
    elapsed = invocations = 0
    for duration, raw in db.execute(
            "SELECT elapsed_ms,counters FROM run_stats WHERE run_id=?", (rid,)):
        elapsed += duration
        invocations += 1
        counters.update(json.loads(raw))
    return elapsed, invocations, counters


def records(store, work_dir, run_id=None, active=False, *, device=None, headers_only=False):
    payload = "NULL, NULL" if headers_only else "c.summary, r.device"
    sql = f"""SELECT r.run_id, r.workflow, r.status, c.generation, c.stop, {payload}
             FROM runs r LEFT JOIN run_control c ON c.run_id=r.run_id"""
    where, params = [], []
    if run_id:
        where.append("r.run_id=?")
        params.append(run_id)
    if device is not None:
        where.append("r.device=?")
        params.append(device)
    if active:
        where.append("r.status='running'")
    if where:
        sql += " WHERE " + " AND ".join(where)
    # Creation order is the local database insertion order, not wall time.
    # Clock corrections (e.g. sleep/resume) can move created_at backwards.
    sql += " ORDER BY r.rowid DESC"
    if not active:
        sql += " LIMIT 1"
    for rid, workflow, status, generation, stop, summary, alias in store.db.execute(sql, params):
        if status == "running":
            lock = lease(work_dir, rid)
            if lock.try_acquire():
                lock.release()
                status = "interrupted"
            elif stop or (generation and marker(work_dir, generation).exists()):
                status = "stop_requested"
        if active and status not in {"running", "stop_requested"}:
            continue
        details = json.loads(summary) if summary else {}
        if alias is not None and alias != "mock":
            details["device"] = alias
        if workflow == "batch_review" and not summary and not headers_only:
            details["parts"] = parts(store.db, rid)
        yield ({**details, "run_id": rid,
                "workflow": workflow, "status": status}, generation)


def parts(db, run_id):
    return [{"id": key, "platform": platform, "topic": topic, "status": state}
            for key, platform, topic, state in db.execute(
                "SELECT part,platform,topic,status FROM batch_parts WHERE run_id=? ORDER BY rowid",
                (run_id,))]


def stop_part(work_dir, run_id, part, *, device=None):
    with open_store(work_dir) as store, store.db:
        owner = next(records(store, work_dir, run_id, active=True, device=device), None)
        if not owner:
            return {"status": "not_running", "run_id": run_id, "part": part}
        changed = store.db.execute(
            """UPDATE batch_parts SET stop=1 WHERE run_id=? AND part=?
               AND status IN ('queued','running') AND EXISTS
               (SELECT 1 FROM run_control WHERE run_id=? AND generation=? AND summary IS NULL)""",
            (run_id, part, run_id, owner[1])).rowcount
        return {"status": "stop_requested" if changed else "not_running", "run_id": run_id, "part": part}


def status(work_dir, run_id=None, active=False, *, device=None, brief=False):
    if brief:
        from .task_summary import read
        return read(work_dir, run_id, device=device, active=active)
    with open_store(work_dir) as store:
        rows = [info for info, _ in records(store, work_dir, run_id, active, device=device)]
        if active:
            return {"status": "ok", "active": rows}
        if not rows:
            raise LookupError
        return rows[0]


def stop(work_dir, run_id=None, *, device=None):
    with open_store(work_dir) as store:
        rows = list(records(store, work_dir, run_id, active=True, device=device))
        if device is not None and run_id and not rows and not store.db.execute(
                "SELECT 1 FROM runs WHERE run_id=? AND device=?", (run_id, device)).fetchone():
            return {"status": "not_running", "active": 0}
        owner = run_id or (rows[0][0]["run_id"] if len(rows) == 1 else None)
        if len(rows) == 1:
            info, generation = rows[0]
            rid = info["run_id"]
            if not generation:
                return {"status": "not_running", "run_id": rid}
            try:
                signal = marker(work_dir, generation)
                signal.parent.mkdir(parents=True, exist_ok=True)
                signal.touch()
            except OSError:
                return {"status": "stop_failed", "run_id": rid}
            current = store.db.execute("SELECT generation,summary FROM run_control WHERE run_id=?",
                                       (rid,)).fetchone()
            if not current or current[0] != generation or current[1] is not None:
                signal.unlink(missing_ok=True)
                return {"status": "too_late", "run_id": rid}
            return {"status": "stop_requested", "run_id": rid}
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
        return {"status": "not_running" if not rows else "ambiguous", "active": len(rows)}
