"""Bounded public summaries across the CLI, skill and Windows wrapper."""

import json
import runpy
import tempfile
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from phoneflow import entry, fleet, shortcut
from phoneflow.__main__ import main
from phoneflow.shortcut import describe
from phoneflow.summary import compact


def sample(n):
    return {"fleet_id": "a" * 32, "mode": "mock", "status": "interrupted", "remaining": 1,
            "completed": n // 2, "jobs": [
                {"index": i, "run_id": f"{i:032x}", "device": "hidden-device", "author_ref": "private-account",
                 "status": "completed" if i % 2 == 0 else "interrupted" if i == n - 1 else "failed",
                 "comments": [{"text": "private-message"}], "error": "TimeoutError",
                 "config": "private-path", "serial": "private-host:12345"} for i in range(n)]}


class SummaryTests(unittest.TestCase):
    def test_output_is_bounded_without_mutating_rows(self):
        sizes = []
        for n in (10, 1000):
            raw = sample(n)
            result = compact(raw)
            self.assertEqual(len(raw["jobs"]), n)
            self.assertEqual(result["job_count"], n)
            self.assertEqual(result["failed"], n // 2 - 1)
            self.assertEqual(len(result["issues"]), 3)
            self.assertEqual(result["other_issues"], n // 2 - 3)
            self.assertIn("fleet-resume", result["resume_hint"])
            encoded = json.dumps(result, separators=(",", ":"))
            self.assertNotIn("private", encoded)
            self.assertNotIn("hidden-device", encoded)
            self.assertIn(f"{n // 2}/{n}", describe(result))
            sizes.append(len(encoded.encode("utf8")))
        self.assertLess(sizes[1] - sizes[0], 80)

    def test_safe_fields_and_no_auto_replay_advice_for_unknown(self):
        result = compact({"status": "interrupted", "run_id": "a" * 32, "unknown": 1,
                          "errors": {"account at private-host": 1}, "author_name": "private",
                          "path": "http://private:password@server/preview", "params": {"text": "private"},
                          "attempts": [{"text": "private"}]})
        self.assertNotIn("private", json.dumps(result))
        self.assertNotIn("resume_hint", result)
        self.assertEqual(result["unknown"], 1)

    def test_cli_keeps_legacy_output_and_supports_explicit_details(self):
        for flag, field in (([], "jobs"), (["--summary"], "issues"), (["--details"], "jobs")):
            with patch("phoneflow.__main__.dispatch", return_value=sample(10)), redirect_stdout(StringIO()) as out:
                self.assertEqual(main(["fleet-status", "a" * 32, *flag]), 0)
            self.assertIn(field, json.loads(out.getvalue()))

    def test_same_fleet_status_through_all_three_entry_points(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        plan = root / "demo.json"
        plan.write_text(json.dumps({"workers": 1, "devices": {"a": "test"},
                                    "jobs": [{"device": "a", "preset": "douyin_feed"}]}), "utf8")
        result = fleet.run(root, plan)
        args = ["fleet-status", result["fleet_id"], "--work-dir", str(root)]
        with redirect_stdout(StringIO()) as cli:
            self.assertEqual(main([*args, "--summary"]), 0)
        script = entry.EXAMPLES.parent / "skills" / "phoneflow-android" / "scripts" / "phone.py"
        skill = runpy.run_path(str(script))["main"]
        def forward(argv, **kwargs):
            self.assertEqual(argv[1:3], ["-m", "phoneflow"])
            return main(argv[3:])
        with patch("subprocess.call", side_effect=forward), redirect_stdout(StringIO()) as output:
            self.assertEqual(skill(args), 0)
        view = json.loads(cli.getvalue())
        self.assertEqual(view, json.loads(output.getvalue()))
        self.assertNotIn("jobs", view)
        self.assertEqual((view["completed"], view["job_count"]), (1, 1))
        with patch("sys.argv", ["phoneflow.shortcut", *args]), redirect_stdout(StringIO()) as windows:
            self.assertEqual(shortcut.main(), 0)
        self.assertEqual(windows.getvalue().strip(), describe(view))
        self.assertIn(result["fleet_id"], windows.getvalue())

    def test_compact_lists_and_error_codes_do_not_leak_free_text(self):
        raw = {"status": "ok", "active": [{"status": "running", "run_id": "f" * 32, "device": "private",
               "error": "PrivateAccount", "created_at": "private", "workflow": "private"}] * 10}
        out = compact(raw)
        self.assertEqual(len(out["active"]), 5)
        self.assertEqual(out["omitted"], 5)
        self.assertNotIn("private", json.dumps(out).lower())
        self.assertIn("另有 5 项", describe(out))
        parts = compact({"status": "partial", "parts": [{"id": "p01", "status": "failed", "topic": "private"}],
                         "errors": {"TimeoutError": 2, "DeviceOffline": 1, "KeyError": 1, "private": 1}})
        self.assertEqual(parts["other_errors"], 1)
        self.assertEqual(parts["issues"][0]["part"], "p01")
        self.assertNotIn("private", json.dumps(parts))

    def test_export_advice_uses_local_command_and_unknown_jobs_have_no_resume_hint(self):
        row = compact({"status": "partial", "run_id": "1" * 32, "export_error": "PermissionError"})
        self.assertIn("export " + "1" * 32, describe(row))
        summary = sample(10)
        summary["jobs"][1]["unknown"] = 1
        self.assertNotIn("resume_hint", compact(summary))

    def test_bounded_preset_repair_and_export_share_artifacts(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        def call(*args):
            with redirect_stdout(StringIO()) as output:
                self.assertEqual(main([*args, "--work-dir", str(root), "--summary"]), 0)
            return json.loads(output.getvalue())
        result = call("quick", "bounded_review")
        self.assertEqual((result["posts"], result["comments"], result["gaps"]), (7, 7, 0))
        repaired = call("repair", result["run_id"])
        self.assertEqual(repaired["attempted"], 0)
        self.assertTrue(Path(repaired["gap_path"]).is_file())
        self.assertNotEqual(repaired["path"], result["path"])
        self.assertEqual(call("export", result["run_id"])["comments"], 7)
        self.assertEqual(call("stats", result["run_id"])["device_calls"], 0)
