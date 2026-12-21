"""Tiny, isolated single-task measurements. Never opens an existing task directory."""
import json
import sqlite3
import sys
import tempfile
import tracemalloc
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from phoneflow import tasks
from phoneflow.storage import open_store
from phoneflow.summary import compact


def fixture(root, size, *, saved=True):
    with open_store(root) as store, store.db as db:
        rid = store.create({"flow": {"name": "batch_review"}, "device": "example-private"})
        parts = [{"id": f"p{i:02}", "topic": i, "platform": "xhs",
                  "status": "completed" if i % 2 else "failed"} for i in range(size)]
        db.executemany("INSERT INTO batch_parts VALUES (?,?,'xhs',?,?,0)",
                       [(rid, p["id"], p["topic"], p["status"]) for p in parts])
        if saved:
            db.execute("UPDATE runs SET status='partial' WHERE run_id=?", (rid,))
            payload = {"parts": parts, "rows": 3, "path": "outputs/review.xlsx",
                       "errors": {"TimeoutError": 2}, "posts_by_platform": {"xhs": 4},
                       "stress": {"path": "outputs/stress.json", "elapsed_ms": 7}}
            db.execute("INSERT INTO run_control VALUES (?, ?, 0, ?)", (rid, "d" * 32, json.dumps(payload)))
        db.executemany("INSERT INTO run_attempts VALUES (?,?, '1','local','completed')",
                       [(rid, str(i)) for i in range(size)])
        db.executemany("INSERT INTO run_stats VALUES (?,?, 12, ?)",
                       [(rid, str(i), '{"retries":1,"cpu_ms":3}') for i in range(size)])
        db.executemany("INSERT INTO steps(run_id,step_id,item_key,action,status,attempts,output) "
                       "VALUES (?,?,'-','xhs.review','completed',1,?)",
                       [(rid, str(i), '{"notes":[{"comments":["example-private"]}]}') for i in range(size)])
        return rid


def measure(root, rid, query, brief):
    # Count rows crossing SQLite -> Python separately from memory profiling.
    count = 0
    connect = sqlite3.connect

    def observe(cursor, row):
        nonlocal count
        count += 1
        return row

    def tracked(*args, **kwargs):
        db = connect(*args, **kwargs)
        db.row_factory = observe
        return db

    def read():
        return compact(query(root, rid, brief=brief))

    with patch("sqlite3.connect", tracked):
        result = read()
    tracemalloc.start()
    try:
        if read() != result:
            raise AssertionError("Query result changed between measurements")
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    return result, {"rows": count, "peak_bytes": peak,
                    "output_bytes": len(json.dumps(result, separators=(",", ":")).encode())}


def main():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        for size in (10, 50):
            for saved in (False, True):
                rid = fixture(root, size, saved=saved)
                for query in ((tasks.status, tasks.stats) if saved else (tasks.status,)):
                    old, baseline = measure(root, rid, query, False)
                    new, direct = measure(root, rid, query, True)
                    if old != new:
                        raise AssertionError("Projection mismatch")
                    print(json.dumps({"size": size, "saved": saved, "query": query.__name__,
                                      "baseline": baseline, "direct": direct}))


if __name__ == "__main__":
    main()
