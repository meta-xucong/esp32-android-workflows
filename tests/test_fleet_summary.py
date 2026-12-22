"""Compare the SQLite projection with the original per-job view, with no devices."""
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from phoneflow import fleet, fleet_store, shortcut, summary, tasks
from phoneflow.__main__ import main
from phoneflow.storage import open_store
from phoneflow.summary import compact


class FleetSummaryTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def make(self, size, *, legacy=False, mode="mock"):
        plan = {"workers": 1, "queue_seconds": 100, "profiles": {}, "jobs": [
            {"device": "hidden", "preset": "douyin_feed", "params": {"match": "private"}}] * size}
        if not legacy:
            plan["snapshot_version"] = 1
        with open_store(self.root) as store:
            return fleet_store.create(store, plan, mode)

    def compare(self, fid):
        expected = compact(fleet_store.status(self.root, fid))
        with patch.object(fleet_store, "load", side_effect=AssertionError("decoded the plan")), \
                patch.object(fleet_store, "summary", side_effect=AssertionError("materialized jobs")):
            result = fleet_store.status(self.root, fid, brief=True)
        self.assertEqual(result, expected)
        self.assertEqual(json.dumps(result), json.dumps(expected))
        self.assertNotIn("jobs", result)
        self.assertNotIn("private", json.dumps(result))
        self.assertNotIn("hidden", json.dumps(result))
        return result

    def test_summary_entry_does_not_build_details(self):
        fid = self.make(1000)
        args = ["fleet-status", fid, "--work-dir", str(self.root)]
        expected = compact(fleet_store.status(self.root, fid))
        with patch.object(fleet_store, "load", side_effect=AssertionError("loaded plan")), \
                patch.object(fleet_store, "summary", side_effect=AssertionError("loaded jobs")):
            with redirect_stdout(StringIO()) as text:
                self.assertEqual(main([*args, "--summary"]), 0)
            self.assertEqual(json.loads(text.getvalue()), expected)
            with patch("sys.argv", ["shortcut", *args]), redirect_stdout(StringIO()) as text:
                self.assertEqual(shortcut.main(), 0)
            self.assertEqual(text.getvalue().strip(), shortcut.describe(expected))
        for extra in ([], ["--details"]):
            with redirect_stdout(StringIO()) as text:
                self.assertEqual(main(args + extra), 0)
            self.assertEqual(len(json.loads(text.getvalue())["jobs"]), 1000)

    def test_counts_all_exceptions_and_only_safe_report_paths(self):
        fid = self.make(20)
        paths = [None, "https://private/review.json", "private@host/review.xlsx", "private.csv",
                 "//private/review.xlsx", "private\n/review.xlsx", "p" * 1025 + "/review.xlsx",
                 "one/review.json", "two/review.xlsx", "three/gaps.json", "four/repair.json"]
        states = ["completed", "completed", "failed", "interrupted", "skipped", "partial",
                  "queued", "failed", "cancelled", "private-state", "completed"]
        with open_store(self.root) as store:
            for i, (path, state) in enumerate(zip(paths, states)):
                row = {"status": state, "path": path, "unknown": 2 if i == 10 else 0,
                       "error": "TimeoutError" if i == 2 else "private-message"}
                fleet_store.record(store, fid, i, row)
        out = self.compare(fid)
        self.assertEqual([r["index"] for r in out["issues"]], [2, 3, 4])
        self.assertEqual(out["other_issues"], 4)
        self.assertEqual((out["reports"], out["report_count"]), (paths[7:10], 4))
        self.assertEqual(out["unknown"], 2)
        self.assertNotIn("resume_hint", out)

    def test_activity_stop_stale_owner_and_legacy(self):
        fid = self.make(4, legacy=True, mode="adb")
        token = "a" * 32
        with open_store(self.root) as store:
            fleet_store.claim(store, fid, 0, 0)
            with tasks.ownership(self.root, "fleet/" + fid):
                fleet_store.set_generation(store, fid, token)
                fleet_store.claim(store, fid, 0, 20)
                self.assertEqual(self.compare(fid)["status"], "running")
                fleet_store.stop(self.root, fid)
                self.assertEqual(self.compare(fid)["status"], "stop_requested")
        out = self.compare(fid)
        self.assertEqual(out["snapshot_mode"], "legacy")
        self.assertEqual(out["issues"][0]["reason"], "WorkerLost")
        self.assertEqual(out["resume_hint"], f"fleet-resume {fid} --configured")

    def test_child_commit_precedes_coordinator_and_unknown_is_outside_sample(self):
        fid = self.make(8)
        with open_store(self.root) as store:
            for i, state in enumerate(("completed", "interrupted", "failed", "partial",
                                       "completed", "failed", "partial")):
                rid = fleet_store.claim(store, fid, i, 1)
                store.create({"flow": {"name": "sample"}}, rid)
                info = {"status": state, "path": "outputs/review.xlsx", "unknown": int(i == 6),
                        "error": "DeviceOffline", "parts": [{"private": "private"}] * 40}
                with store.db:
                    store.db.execute("UPDATE runs SET status=? WHERE run_id=?", (state, rid))
                    store.db.execute("INSERT INTO run_control(run_id,generation,summary) VALUES (?,?,?)",
                                     (rid, "a" * 32, json.dumps(info)))
        out = self.compare(fid)
        self.assertEqual((out["completed"], out["remaining"], out["unknown"]), (2, 2, 1))
        self.assertEqual([r["index"] for r in out["issues"]], [1, 2, 3])
        self.assertEqual(out["report_count"], 7)
        self.assertNotIn("resume_hint", out)

    def test_isolated_plans_and_absent_id(self):
        a, b = self.make(2), self.make(3)
        with open_store(self.root) as store:
            for i in range(2):
                fleet_store.record(store, a, i, {"status": "completed"})
        self.assertEqual(self.compare(a)["status"], "completed")
        self.assertEqual(self.compare(b)["remaining"], 3)
        with self.assertRaises(LookupError):
            fleet_store.status(self.root, "0" * 32, brief=True)

    def test_sql_rows_are_bounded_and_unknown_tail_prevents_resume(self):
        fid = self.make(1000)
        with open_store(self.root) as store:
            with store.db:
                store.db.execute("""UPDATE fleet_jobs SET state=CASE WHEN position%2=0 THEN 'completed'
                                    ELSE 'failed' END,detail=json_object('path',position||'/review.json')
                                    WHERE fleet_id=?""", (fid,))
            fleet_store.record(store, fid, 999, {"status": "interrupted", "unknown": 1})
            transferred = []

            def count_row(cursor, row):
                transferred.append(row)
                return row

            store.db.row_factory = count_row
            with patch("phoneflow.summary.artifact", wraps=summary.artifact) as safe:
                out = fleet_store.result(store, fid, brief=True)
                self.assertLessEqual(safe.call_count, 3)
            # Generation and metadata, three status buckets, three issues and three paths.
            self.assertLessEqual(len(transferred), 11)
            self.assertEqual((out["report_count"], out["other_issues"], out["remaining"]), (999, 497, 1))
            self.assertNotIn("resume_hint", out)
            self.assertNotIn("private", str(transferred))
        self.assertEqual(out, self.compare(fid))

    def test_samples_and_counts_use_one_read_snapshot(self):
        fid = self.make(2)
        with open_store(self.root) as reader, open_store(self.root) as writer:
            fleet_store.record(writer, fid, 0, {"status": "failed", "error": "QueueTimeout"})
            before = compact(fleet_store.status(self.root, fid))
            changed = []

            def on_row(cursor, row):
                if not changed and cursor.description[0][0] == "category":
                    fleet_store.record(writer, fid, 0, {"status": "completed", "path": "new/review.json"})
                    changed.append(True)
                return row

            reader.db.row_factory = on_row
            self.assertEqual(fleet_store.result(reader, fid, brief=True), before)
            self.assertTrue(changed)
            current = fleet_store.result(reader, fid, brief=True)
            self.assertEqual((current["completed"], current["issues"], current["report_count"]), (1, [], 1))

    def test_create_and_resume_do_not_build_detailed_results(self):
        plan = self.root / "fleet.json"
        plan.write_text(json.dumps({"workers": 1, "devices": {"a": "unused"}, "jobs": [
            {"device": "a", "preset": "douyin_feed", "params": {"count": 1}}] * 3}), encoding="utf8")

        def cli(*args):
            with redirect_stdout(StringIO()) as text:
                code = main([*args, "--summary", "--work-dir", str(self.root)])
            self.assertIn(code, (0, 130))
            return json.loads(text.getvalue())

        with patch.object(fleet_store, "summary", side_effect=AssertionError("decoded all jobs")):
            with patch.object(fleet, "schedule", side_effect=KeyboardInterrupt):
                started = cli("fleet", str(plan))
            fid = started["fleet_id"]
            self.assertEqual(started["remaining"], 3)
            done = cli("fleet-resume", fid)
            self.assertEqual(done["completed"], 3)
            with patch.object(fleet_store, "load", side_effect=AssertionError("loaded completed plan")), \
                    patch("phoneflow.entry.launch") as launch:
                self.assertEqual(cli("fleet-resume", fid), done)
                launch.assert_not_called()
        self.assertEqual(done, self.compare(fid))

    def test_many_unrecognized_states_cannot_create_unbounded_output(self):
        fid = self.make(100)
        with open_store(self.root) as store, store.db:
            store.db.execute("UPDATE fleet_jobs SET state='private-'||position WHERE fleet_id=?", (fid,))
        result = self.compare(fid)
        self.assertEqual(result["status_counts"], {"unknown": 100})
        self.assertEqual(result["other_issues"], 97)

    def test_no_plans_does_not_initialize_a_database(self):
        import sqlite3
        from contextlib import closing

        def check():
            self.assertEqual(fleet_store.status(self.root)["total"], 0)
            with self.assertRaises(LookupError):
                fleet_store.status(self.root, "0" * 32, brief=True)

        check()
        path = self.root / ".local" / "runs.sqlite3"
        self.assertFalse(path.exists())
        path.parent.mkdir(exist_ok=True)
        with closing(sqlite3.connect(path)) as db:
            db.execute("CREATE TABLE runs(run_id TEXT, status TEXT)")
        original = path.read_bytes()
        check()
        self.assertEqual(original, path.read_bytes())

    def test_confirmed_and_unknown_states_and_valid_reports_after_rejections(self):
        fid = self.make(12)
        names = ["review.json", "review.xlsx", "review.html", "gaps.json", "repair.json", "stress.json"]
        with open_store(self.root) as store:
            for i, bad in enumerate(("review.xlsx.bak", "a/notreview.json", "private\r/review.xlsx",
                                     "private@host/review.json", "file://private/review.xlsx")):
                fleet_store.record(store, fid, i, {"status": "completed", "path": bad})
            for i, name in enumerate(names):
                fleet_store.record(store, fid, 5 + i, {"status": "completed", "path": str(Path("中文") / name)})
            fleet_store.record(store, fid, 11, {"status": "unknown"})
        out = self.compare(fid)
        self.assertEqual((out["report_count"], out["unknown"]), (6, 1))
        self.assertEqual(out["reports"], [str(Path("中文") / name) for name in names[:3]])

    def test_completed_resume_never_treats_own_lease_as_stale_worker(self):
        fid = self.make(1)
        with open_store(self.root) as store:
            fleet_store.record(store, fid, 0, {"status": "completed"})
            fleet_store.set_generation(store, fid, "a" * 32)
        expected = self.compare(fid)
        self.assertEqual(expected["status"], "completed")
        with patch("phoneflow.entry.launch") as launch:
            self.assertEqual(fleet.resume(self.root, fid, brief=True), expected)
            self.assertEqual(compact(fleet.resume(self.root, fid)), expected)
            launch.assert_not_called()

    def test_path_and_explicit_empty_reason_match_legacy_projection(self):
        fid = self.make(8)
        paths = ["valid/review.xlsx", "bad/review.xlsx/", "review.json", "foo/review.html/.",
                 "x" * 1012 + "/review.xlsx", "x" * 1013 + "/review.xlsx", None, "中文/repair.json"]
        with open_store(self.root) as store:
            for i, path in enumerate(paths):
                fleet_store.record(store, fid, i, {"status": "running", "reason": None, "path": path})
        out = self.compare(fid)
        self.assertEqual(out["report_count"], 4)
        self.assertNotIn("reason", out["issues"][0])
