"""Local read-plan checkpoints. Only the scheduler writes fleet tables."""

import json
import os
import sqlite3
from collections import Counter
from contextlib import closing
from hashlib import blake2s
from uuid import uuid4

from . import summary as view, tasks
from .storage import Store, open_store, timestamp

PENDING = {"queued", "running", "interrupted"}
DETAIL = ("path", "error", "reason", "unknown")


def create(store, plan, mode):
    fleet_id = uuid4().hex
    with store.db as db:
        db.execute("INSERT INTO fleet_plans VALUES (?,?,?,?,NULL)",
                   (fleet_id, timestamp(), mode, json.dumps(plan)))
        db.executemany("INSERT INTO fleet_jobs(fleet_id,position,run_id) VALUES(?,?,?)",
                       ((fleet_id, i, uuid4().hex) for i in range(len(plan["jobs"]))))
    return fleet_id


def load(store, fleet_id):
    row = store.db.execute("SELECT mode,definition FROM fleet_plans WHERE fleet_id=?", (fleet_id,)).fetchone()
    if not row:
        raise LookupError("No saved fleet")
    return row[0], json.loads(row[1])


def generation(store, fleet_id):
    row = store.db.execute("SELECT generation FROM fleet_plans WHERE fleet_id=?", (fleet_id,)).fetchone()
    if not row:
        raise LookupError("No saved fleet")
    if row[0]:
        lock = tasks.lease(store.work_dir, "fleet/" + fleet_id)
        if not lock.try_acquire():
            return row[0]
        lock.release()  # The process exited before clearing its generation.
    return None


def set_generation(store, fleet_id, token):
    with store.db as db:
        if token:
            db.execute("""UPDATE fleet_jobs SET state='interrupted'
                          WHERE fleet_id=? AND state='running'""", (fleet_id,))
        db.execute("UPDATE fleet_plans SET generation=? WHERE fleet_id=?", (token, fleet_id))


def claim(store, fleet_id, index, queued_ms):
    with store.db as db:
        return db.execute("""UPDATE fleet_jobs SET state='running',queued_ms=?,detail=NULL
                             WHERE fleet_id=? AND position=? RETURNING run_id""",
                          (queued_ms, fleet_id, index)).fetchone()[0]


def record(store, fleet_id, index, result):
    detail = {k: result[k] for k in DETAIL if k in result}
    with store.db as db:
        db.execute("UPDATE fleet_jobs SET state=?,detail=? WHERE fleet_id=? AND position=?",
                   (result["status"], json.dumps(detail), fleet_id, index))


# A child can commit before the worker reports back. Derive the same state and
# detail source for full output, resumption and SQL summaries, including stale owners.
JOBS = """
    WITH source AS (
        SELECT f.position, f.state, f.queued_ms, f.detail, r.run_id, r.status AS child,
               f.state<>r.status AND (r.status NOT IN ('queued','running','interrupted')
                    OR (f.state='running' AND NOT :active AND r.status='interrupted')) AS use_child
        FROM fleet_jobs f LEFT JOIN runs r ON r.run_id=f.run_id
        WHERE f.fleet_id=:fid
    ), jobs AS (
        SELECT position, queued_ms, source.run_id,
               CASE WHEN use_child THEN child
                    WHEN NOT :active AND state='running' THEN 'interrupted' ELSE state END AS status,
               CASE WHEN use_child THEN NULL
                    WHEN NOT :active AND state='running' THEN 'WorkerLost'
                    WHEN NOT :active AND state='queued' THEN 'QueuePaused' END AS fallback,
               CASE WHEN use_child THEN c.summary
                    ELSE detail END AS detail
        FROM source LEFT JOIN run_control c ON c.run_id=CASE WHEN use_child THEN source.run_id END
    )
"""


def pending(store, fleet_id):
    """Return only runnable positions and existing child IDs, in the original order."""
    return dict(store.db.execute(JOBS + """
        SELECT position,run_id FROM jobs WHERE status IN ('queued','running','interrupted')
        ORDER BY position""", {"fid": fleet_id, "active": False}))


def header(store, fleet_id, mode, frozen, token, size, completed, remaining):
    if token:
        status = "stop_requested" if tasks.marker(store.work_dir, token).exists() else "running"
    elif remaining:
        status = "interrupted"
    else:
        status = "completed" if completed == size else "partial"
    return {"status": status, "fleet_id": fleet_id, "mode": mode, "active": bool(token),
            "snapshot_mode": "frozen" if frozen else "legacy", "completed": completed, "remaining": remaining}


def summary(store, fleet_id, mode, plan, token=None):
    rows = store.db.execute(JOBS + """
        SELECT position, status, queued_ms, detail, run_id, fallback FROM jobs ORDER BY position""",
        {"fid": fleet_id, "active": bool(token)})
    jobs = []
    for i, state, queued_ms, detail, rid, fallback in rows:
        alias = plan["jobs"][i]["device"]
        item = {"index": i, "device": alias if mode == "adb" else "mock/" + alias}
        if queued_ms is not None:
            item["queued_ms"] = queued_ms
        if rid:
            item["run_id"] = rid
        if fallback:
            item["reason"] = fallback
        if detail:
            info = json.loads(detail)
            item.update({k: info[k] for k in DETAIL if k in info})
        jobs.append({**item, "status": state})
    completed = sum(item["status"] == "completed" for item in jobs)
    remaining = sum(item["status"] in PENDING for item in jobs)
    result = header(store, fleet_id, mode, plan.get("snapshot_version"), token, len(jobs), completed, remaining)
    return {**result, "jobs": jobs}


# The filename list is the same public allowlist used when projecting full details.
# Filter before LIMIT so a rejected path cannot hide a later legitimate report.
def _report_filter():
    filename = "replace(path, char(92), '/')" if os.name == "nt" else "path"
    suffix = " OR ".join(f"('/' || {filename}) GLOB '*/{name}'" for name in sorted(view.ARTIFACTS))
    return f"""path IS NOT NULL AND length(path) BETWEEN 1 AND 1024
        AND instr(path, '://')=0 AND substr(path,1,2) NOT IN ('//',char(92)||char(92))
        AND instr(path,char(13))=0 AND instr(path,char(10))=0 AND instr(path,'@')=0
        AND instr(path,char(0))=0 AND ({suffix})"""


# Compute scalar metrics once. Keep errors, child summaries and business fields
# out of the grouping and materialize at most three examples of either kind.
_METRICS = JOBS + """
    , metrics AS MATERIALIZED (
        SELECT position, status, CASE WHEN json_type(detail,'$.unknown')='integer'
               THEN json_extract(detail,'$.unknown') ELSE status='unknown' END AS uncertain,
               json_extract(detail,'$.path') AS path FROM jobs
    )
"""
_STATES = ",".join(f"'{s}'" for s in sorted(view.STATES))
_COUNTS = _METRICS + f"""
    SELECT CASE WHEN status IN ({_STATES}) THEN status ELSE 'unknown' END AS category,
           count(*), sum(uncertain), count(*) FILTER (WHERE {_report_filter()})
    FROM metrics GROUP BY category ORDER BY min(position)
"""
_ISSUES = JOBS + """
    SELECT position, status, run_id, json_extract(detail,'$.error'),
           CASE WHEN json_type(detail,'$.reason') IS NULL THEN fallback ELSE json_extract(detail,'$.reason') END
    FROM jobs WHERE status NOT IN ('completed','running','queued') ORDER BY position LIMIT :cap
"""
_REPORTS = JOBS + f"""
    SELECT json_extract(detail,'$.path') AS path FROM jobs
    WHERE {_report_filter()} ORDER BY position LIMIT :cap
"""


def compact_status(store, fleet_id, token=None):
    """Run totals and samples under one SQLite read snapshot."""
    db = store.db
    row = db.execute("SELECT mode,json_extract(definition,'$.snapshot_version') FROM fleet_plans WHERE fleet_id=?",
                     (fleet_id,)).fetchone()
    if row is None:
        raise LookupError("No saved fleet")
    mode, frozen = row
    counts, issues, paths = Counter(), [], []
    unknown = reports = 0
    params = {"fid": fleet_id, "active": bool(token), "cap": view.ISSUE_LIMIT}
    for state, n, uncertain, files in db.execute(_COUNTS, params):
        counts[state] = n
        unknown += uncertain
        reports += files
    if any(s not in ("completed", "running", "queued") for s in counts):
        for pos, state, rid, error, reason in db.execute(_ISSUES, params):
            item = view.item_summary({"status": state, "run_id": rid, "error": error, "reason": reason})
            issues.append({**item, "index": pos})
    if reports:
        paths = [path for path, in db.execute(_REPORTS, params) if view.artifact(path)]
    out = header(store, fleet_id, mode, frozen, token, sum(counts.values()), counts["completed"],
                 sum(counts[s] for s in PENDING))
    out = view.base_summary(out)
    view.apply_counts(out, counts, issues, fleet=True, paths=paths, reports=reports, unknown=unknown)
    return view.FleetSummary(view.with_hints(out))


def result(store, fleet_id, *, brief, mode=None, plan=None, owner=False):
    # Counts, samples and the active generation must refer to the same commit.
    with store.db as db:
        db.execute("BEGIN")
        # The coordinator already owns the lease. A leftover token from a
        # previous process cannot prove that this session has live workers.
        token = None if owner else generation(store, fleet_id)
        if brief:
            return compact_status(store, fleet_id, token)
        if plan is None:
            mode, plan = load(store, fleet_id)
        return summary(store, fleet_id, mode, plan, token)


def listing(store, limit, state, before, cursor):
    # Aggregate states only. Do not decode templates or child output to discover an old active plan.
    rows = store.db.execute("""
        WITH jobs AS (
            SELECT f.fleet_id, CASE WHEN r.status IN ('completed','partial','failed')
                   THEN r.status ELSE f.state END AS state
            FROM fleet_jobs f LEFT JOIN runs r ON r.run_id=f.run_id)
        SELECT p.fleet_id,p.created_at,p.mode,p.generation,count(*),sum(j.state='completed'),
               sum(j.state IN ('queued','running','interrupted'))
        FROM fleet_plans p JOIN jobs j USING(fleet_id)
        GROUP BY p.rowid ORDER BY p.rowid DESC""")
    return _page(store, rows, limit, state, before, cursor)


def _page(store, rows, limit, state, before, cursor):
    # Bind the anchor to the filter and ordered membership. Job progress within
    # one unchanged state cannot invalidate a page. Keep only one page per tier.
    revision = blake2s((state or "*").encode(), digest_size=12)
    if cursor is not None:
        expected, _, before = cursor.partition(".")
    anchor = None
    buckets = [[], [], []]
    sizes = [0, 0, 0]
    counts = Counter()
    for fid, created, mode, token, size, done, remaining in rows:
        if token:
            token = generation(store, fid)
        if token:
            status = "stop_requested" if tasks.marker(store.work_dir, token).exists() else "running"
        else:
            status = "interrupted" if remaining else "completed" if done == size else "partial"
        counts[status] += 1
        if state and state != status and not (state == "active" and token):
            continue
        revision.update(f"\0{fid}\0{status}".encode())
        tier = 0 if token else 1 if remaining else 2
        sizes[tier] += 1
        if before == fid:
            anchor = (tier, sizes[tier])
            buckets[tier].clear()
            continue
        if len(buckets[tier]) >= limit:
            continue
        buckets[tier].append({
            "fleet_id": fid, "created_at": created, "mode": mode, "active": bool(token), "status": status,
            "completed": done, "remaining": remaining, "job_count": size})
    view_id = revision.hexdigest()
    if cursor is not None and (expected != view_id or not anchor):
        return {"status": "refresh_required"}
    if before and not anchor:
        raise LookupError("Plan cursor not found in this view")
    tier, position = anchor or (0, 0)
    page = [row for bucket in buckets[tier:] for row in bucket][:limit]
    left = sum(sizes[tier:]) - position - len(page)
    return {"status": "ok", "fleets": page, "total": sum(counts.values()), "matched_count": sum(sizes),
            "active_count": counts["running"] + counts["stop_requested"], "interrupted_count": counts["interrupted"],
            "status_counts": dict(counts), "remaining_count": left, "view_id": view_id,
            **(view.continuation(view_id, page[-1]["fleet_id"]) if left else {})}


def status(work_dir, fleet_id=None, *, limit=20, state=None, before=None, cursor=None, brief=False):
    if cursor is not None and (fleet_id is not None or before is not None):
        raise ValueError("Use a cursor only for a listing without --before")
    if fleet_id is None and not 1 <= limit <= 1000:
        raise ValueError("Expected 1 to 1000 plans")
    # A status lookup needs neither schema initialization nor a journal-mode change.
    # Use normal read-only WAL access, not immutable=1, so committed updates stay visible.
    path = work_dir / ".local" / "runs.sqlite3"
    if path.is_file():
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=3)) as db:
            store = Store(db, work_dir)
            try:
                if fleet_id is None:
                    return listing(store, limit, state, before, cursor)
                return result(store, fleet_id, brief=brief)
            except sqlite3.OperationalError as exc:
                if str(exc) not in ("no such table: fleet_plans", "no such table: fleet_jobs"):
                    raise
    # A new directory or a database predating fleet support has no saved plans.
    if fleet_id is not None:
        raise LookupError("No saved fleet")
    return _page(None, (), limit, state, before, cursor)


def stop(work_dir, fleet_id):
    with open_store(work_dir) as store:
        token = generation(store, fleet_id)
        if not token:
            return {"status": "not_running", "fleet_id": fleet_id}
        signal = tasks.marker(work_dir, token)
        try:
            signal.parent.mkdir(parents=True, exist_ok=True)
            signal.touch()
            if generation(store, fleet_id) != token:
                signal.unlink(missing_ok=True)
                return {"status": "too_late", "fleet_id": fleet_id}
        except OSError:
            return {"status": "stop_failed", "fleet_id": fleet_id}
        return {"status": "stop_requested", "fleet_id": fleet_id}
