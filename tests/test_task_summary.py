"""Small single-connection projections, no phone, child process or live database."""
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing, redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from phoneflow import shortcut, tasks
from phoneflow.__main__ import main
from phoneflow.storage import SCHEMA, open_store
from phoneflow.summary import compact
from tools.bench_task_summary import fixture, measure


class TaskProjectionTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def compare(self, query, *args, **kwargs):
        expected = compact(query(self.root, *args, **kwargs))
        result = query(self.root, *args, brief=True, **kwargs)
        self.assertEqual(expected, result)
        self.assertEqual(compact(result), expected)
        self.assertNotIn("private", json.dumps(result))
        return result

    def test_small_and_medium_samples(self):
        for size in (10, 50):
            for saved in (True, False):
                rid = fixture(self.root, size, saved=saved)
                result = self.compare(tasks.status, rid)
                self.assertEqual((len(result["issues"]), result["other_issues"]), (3, size // 2 - 3))
                self.assertEqual(result["issues"][-1]["index"], 4)
                self.assertEqual(self.compare(tasks.stats, rid)["retries"], size)
                for query, limit in [(tasks.status, 7), (tasks.stats, 3)]:
                    self.assertLessEqual(measure(self.root, rid, query, True)[1]["rows"], limit)

    def test_live_and_saved_queries_do_not_load_details(self):
        for saved in (True, False):
            rid = fixture(self.root, 10, saved=saved)
            with patch("phoneflow.tasks.parts", side_effect=AssertionError), \
                    patch("phoneflow.tasks.action_stats", side_effect=AssertionError), \
                    patch("phoneflow.tasks.totals", side_effect=AssertionError):
                for command, field in [("stats", "retries"), ("status", "part_count")]:
                    args = [command, rid, "--work-dir", str(self.root)]
                    with redirect_stdout(StringIO()) as output:
                        self.assertEqual(main([*args, "--summary"]), 0)
                    result = json.loads(output.getvalue())
                    self.assertEqual(result[field], 10)
                    with patch("sys.argv", ["phoneflow.shortcut", *args]), redirect_stdout(StringIO()) as windows:
                        self.assertEqual(shortcut.main(), 0)
                    self.assertEqual(windows.getvalue().strip(), shortcut.describe(result))
            self.assertEqual(len(tasks.status(self.root, rid)["parts"]), 10)
            self.assertEqual(len(tasks.stats(self.root, rid)["attempts"]), 10)

    def test_saved_parts_authoritative_and_unknown_tail(self):
        rid = fixture(self.root, 10)
        with open_store(self.root) as store, store.db as db:
            db.execute("DELETE FROM batch_parts")
            db.execute("UPDATE runs SET status='interrupted'")
            db.execute("""UPDATE run_control SET summary=json_set(summary, '$.parts[9].status','unknown',
                        '$.parts[0].error','TimeoutError', '$.parts[0].id','private',
                        '$.parts[2].reason','private', '$.mode','adb', '$.params','private',
                        '$.path','http://private/review.xlsx', '$.export_error','PermissionError')""")
        result = self.compare(tasks.status, rid)
        self.assertNotIn("resume_hint", result)
        self.assertIn("export_hint", result)
        self.assertEqual(result["status_counts"]["unknown"], 1)
        self.assertNotIn("part", result["issues"][0])

    def test_active_listing_skips_dead_leases_and_limits_materialized_parts(self):
        for _ in range(6):
            rid = fixture(self.root, 10, saved=False)
            self.enterContext(tasks.ownership(self.root, rid))
        fixture(self.root, 10, saved=False)
        from phoneflow import task_summary
        with patch.object(task_summary, "_parts", wraps=task_summary._parts) as parts:
            active = self.compare(tasks.status, active=True)
            self.assertEqual(parts.call_count, 5)
        self.assertEqual((active["listed_count"], active["omitted"]), (6, 1))
        self.assertEqual(self.compare(tasks.status, active=True, device="other")["active"], [])
        for query in (tasks.status, tasks.stats):
            with self.assertRaises(LookupError):
                query(self.root, rid, device="other", brief=True)

    def test_absent_database_and_unmigrated_v1(self):
        self.assertEqual(tasks.status(self.root, active=True, brief=True)["active"], [])
        with self.assertRaises(LookupError):
            tasks.stats(self.root, brief=True)
        self.assertFalse((self.root / ".local").exists())
        path = self.root / ".local" / "runs.sqlite3"
        path.parent.mkdir()
        with closing(sqlite3.connect(path)) as db, db:
            db.executescript(SCHEMA.read_text("utf8"))
            db.execute("INSERT INTO runs VALUES (?, 'batch_review', 'mock','completed','{}','1','1')", ("c"*32,))
        before = path.read_bytes()
        self.assertEqual(tasks.status(self.root, brief=True)["part_count"], 0)
        self.assertEqual(tasks.stats(self.root, brief=True)["invocations"], 0)
        self.assertEqual(path.read_bytes(), before)

    def test_incomplete_attempts_and_legacy_statistics(self):
        rid = fixture(self.root, 10)
        with open_store(self.root) as store, store.db as db:
            db.execute("DELETE FROM run_attempts")
        self.assertNotIn("incomplete", self.compare(tasks.stats, rid))
        with open_store(self.root) as store, store.db as db:
            db.execute("INSERT INTO run_attempts VALUES (?, 'old','1','v','abandoned')", (rid,))
        result = self.compare(tasks.stats, rid)
        self.assertEqual((result["incomplete"], result["invocations"]), (1, 11))
        with open_store(self.root) as store, store.db as db:
            db.execute("DELETE FROM run_stats")
        self.assertNotIn("elapsed_ms", self.compare(tasks.stats, rid))

    def test_header_and_parts_observe_the_same_snapshot(self):
        rid = fixture(self.root, 10, saved=False)
        from phoneflow import task_summary
        original = task_summary._parts

        def finish(*args):
            with open_store(self.root) as writer, writer.db as db:
                db.execute("UPDATE batch_parts SET status='completed'")
            return original(*args)

        with patch.object(task_summary, "_parts", side_effect=finish):
            self.assertEqual(tasks.status(self.root, rid, brief=True)["parts_completed"], 5)
        self.assertEqual(self.compare(tasks.status, rid)["parts_completed"], 10)

    def test_non_batch_filters_and_saved_follow_up_fields(self):
        with open_store(self.root) as store, store.db as db:
            rid = store.create({"flow": {"name": "repair_gaps"}})
            stored = dict(round=2, added=1, previous_run_id="a" * 32, source_run_id="f" * 32,
                          unknown=1, errors={"TimeoutError": 1}, params="private", body="private")
            db.execute("INSERT INTO run_control VALUES (?, ?,0,?)", (rid, "b" * 32, json.dumps(stored)))
        result = self.compare(tasks.status)
        self.assertEqual(result["round"], 2)
        self.assertNotIn("resume_hint", result)
        self.assertNotIn("part_count", result)
