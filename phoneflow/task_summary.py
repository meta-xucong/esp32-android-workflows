"""Bounded status and statistics projections. The caller holds one read snapshot."""
import json
import sqlite3
from collections import Counter
from contextlib import closing

from . import summary as view, tasks
from .catalog import SUMMARY_COUNTS, SUMMARY_IDS, SUMMARY_PATHS
from .storage import Store

# Select display fields, never the parts array, workflow arguments or observations.
_FIELDS = (*SUMMARY_COUNTS, *SUMMARY_IDS, *SUMMARY_PATHS, "error", "reason", "export_error",
           "mode", "created_at", "posts_by_platform", "by_platform", "errors", "stress", "weekly_state", "source_states")
_HEADER = f"""
    SELECT json_type(c.summary, '$.parts'), c.summary IS NULL,
           (SELECT json_group_object(key, CASE WHEN type='object' THEN json(value) ELSE value END)
              FROM json_each(c.summary) WHERE key IN ({','.join('?' for _ in _FIELDS)})
              AND type IN ('text','integer','real','object'))
      FROM run_control c WHERE run_id=?
"""
_SAVED = """
    SELECT p.key AS pos, json_extract(p.value,'$.status') AS state, p.value AS item
      FROM run_control c, json_each(c.summary,'$.parts') p WHERE c.run_id=:rid
"""
_LIVE = """
    SELECT row_number() OVER (ORDER BY rowid)-1 AS pos, status AS state,
           json_object('id',part,'status',status) AS item
      FROM batch_parts WHERE run_id=:rid
"""
_STATES = ",".join(f"'{state}'" for state in sorted(view.STATES))
_SUMS = ", ".join(f"coalesce(sum(json_extract(counters,'$.{key}')),0)" for key in tasks.STAT_COUNTERS)


def read(work_dir, run_id, *, device, active=False, stats=False):
    path = work_dir / ".local" / "runs.sqlite3"
    if not path.is_file():
        if active:
            return status_page(None, iter(()), True)
        raise LookupError
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=3)) as db:
        db.execute("BEGIN")
        store = Store(db, work_dir)

        def project():
            headers = tasks.records(store, work_dir, run_id, active, device=device, headers_only=True)
            if stats:
                target = next(headers, None)
                if not target:
                    raise LookupError
                return statistics(db, target[0]["run_id"])
            return status_page(db, headers, active)

        try:
            return project()
        except sqlite3.OperationalError as exc:
            # Pre-control databases have no attempts or control records. Supply
            # empty views only on this connection, without migrating the file.
            if not str(exc).startswith("no such table: "):
                raise
            tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if "runs" not in tables:
                if active:
                    return status_page(None, iter(()), True)
                raise LookupError from exc
            for name, columns in (
                ("run_control", "run_id generation stop summary"),
                ("run_stats", "run_id generation elapsed_ms counters"),
                ("run_attempts", "run_id generation state"),
                ("batch_parts", "rowid run_id part status"),
            ):
                if name not in tables:
                    fields = ",".join("NULL AS " + column for column in columns.split())
                    db.execute(f"CREATE TEMP VIEW {name} AS SELECT {fields} WHERE 0")
            return project()


def _parts(db, rid, source, out):
    # One scan of stored rows or saved JSON. Only categories and three issue
    # examples cross into Python, including when a saved batch is archived alone.
    sql = f"""
        WITH parts AS MATERIALIZED ({source}),
        counts AS (
            SELECT CASE WHEN state IN ({_STATES}) THEN state ELSE 'unknown' END AS category,
                   count(*) AS n, min(pos) AS first FROM parts GROUP BY category ORDER BY first
        ),
        issues AS (
            SELECT pos, item FROM parts WHERE state IS NULL OR state NOT IN ('completed','running','queued')
            ORDER BY pos LIMIT :cap
        )
        SELECT category, n, NULL FROM counts UNION ALL SELECT NULL, pos, item FROM issues
    """
    counts, issues = Counter(), []
    for category, n, item in db.execute(sql, {"rid": rid, "cap": view.ISSUE_LIMIT}):
        if category is None:
            issues.append(view.issue(json.loads(item), n, fleet=False))
        else:
            counts[category] = n
    view.apply_counts(out, counts, issues, fleet=False, paths=(), reports=0, unknown=0)


def _status(db, info):
    rid = info["run_id"]
    row = db.execute(_HEADER, (*_FIELDS, rid)).fetchone()
    kind, empty, raw = row or (None, True, "{}")
    out = view.fields({**json.loads(raw), **info})
    if kind == "array":
        _parts(db, rid, _SAVED, out)
    elif empty and info["workflow"] == "batch_review":
        _parts(db, rid, _LIVE, out)
    return view.with_hints(out)


def status_page(db, headers, active):
    if not active:
        target = next(headers, None)
        if not target:
            raise LookupError
        return view.Projection(_status(db, target[0]))
    rows, total = [], 0
    for info, _ in headers:
        total += 1
        if len(rows) < view.LIST_LIMIT:
            rows.append(_status(db, info))
    return view.Projection(status="ok", listed_count=total, omitted=total - len(rows), active=rows)


def statistics(db, rid):
    measured, elapsed, *sums = db.execute(
        f"SELECT count(*),sum(elapsed_ms),{_SUMS} FROM run_stats WHERE run_id=?", (rid,)).fetchone()
    attempts, missing = db.execute("""
        SELECT count(*),count(*) FILTER (WHERE s.run_id IS NULL)
          FROM run_attempts a LEFT JOIN run_stats s USING(run_id,generation)
         WHERE a.run_id=? AND (s.run_id IS NOT NULL OR a.state IN ('running','abandoned'))
    """, (rid,)).fetchone()
    result = {"status": "completed", "run_id": rid, "invocations": measured + missing}
    if measured:
        result.update(elapsed_ms=elapsed, **dict(zip(tasks.STAT_COUNTERS, sums)))
    if attempts:
        result["incomplete"] = missing
    return view.Projection(view.base_summary(result))
