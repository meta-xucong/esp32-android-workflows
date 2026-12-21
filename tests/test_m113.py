"""Bounded gap recovery using temporary stores and synthetic observations."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from openpyxl import load_workbook

from phoneflow import archive, entry, tasks
from phoneflow.__main__ import dispatch, parse_args
from phoneflow.storage import open_store


class RepairTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.items = {p: [{"title": "sample", "ref": "same", "likes": 1, "author_ref": p,
                           "comments": [{"text": p, "id": "one", "screen": 2}]}]
                      for p in ("douyin", "xhs")}

    def source(self, screens=1):
        path = self.root / "fixture.json"
        path.write_text(json.dumps(self.items), encoding="utf8")
        return entry.launch(self.root, fixture=path, batch_plan={
            "keywords": ["sample"], "posts": 4, "comment_screens": screens})

    def cli(self, *args):
        return dispatch(parse_args([*args, "--work-dir", str(self.root)]))

    def test_addressed_only_and_local_rebuild(self):
        original = self.source()
        before = Path(original["path"]).read_bytes()
        with patch("phoneflow.live.execute") as live:
            result = self.cli("repair", original["run_id"], "--limit", "1")
            live.assert_not_called()
        self.assertEqual((result["initial_comments"], result["added"], result["gaps"]), (0, 1, 1))
        self.assertEqual(result["decisions"], {"filled": 1, "budget": 1})
        self.assertEqual(result["status"], "partial")
        self.assertEqual(Path(original["path"]).read_bytes(), before)
        self.assertEqual(tasks.stats(self.root, result["run_id"])["device_calls"], 0)
        with open_store(self.root) as store:
            steps = store.outcomes(result["run_id"])
            self.assertEqual(len(steps), 1)
        with patch("phoneflow.entry.launch") as start:
            again = self.cli("export", result["run_id"])
            start.assert_not_called()
        self.assertEqual(again["comments"], 1)
        book = load_workbook(again["path"], read_only=True)
        try:
            self.assertIn("补采记录", book.sheetnames)
        finally:
            book.close()

    def test_no_gaps_does_not_launch_a_run(self):
        rid = self.source(screens=2)["run_id"]
        with patch("phoneflow.offline.execute") as offline, patch("phoneflow.live.execute") as live:
            result = self.cli("repair", rid, "--limit", "5")
            self.assertEqual((result["attempted"], result["added"], result["gaps"]), (0, 0, 0))
            offline.assert_not_called()
            live.assert_not_called()
        self.assertEqual(len(archive.history(self.root)["runs"]), 1)

    def test_one_platform_failure_does_not_block_the_other(self):
        from phoneflow import offline
        original = offline.review
        rid = self.source()["run_id"]
        def read(*args, **kwargs):
            if kwargs["platform"] == "douyin":
                raise TimeoutError
            return original(*args, **kwargs)
        with patch("phoneflow.offline.review", side_effect=read) as action:
            result = self.cli("repair", rid)
        self.assertEqual((action.call_count, result["added"], result["undetermined"]), (3, 1, 1))
        self.assertEqual(result["decisions"], {"failed": 1, "filled": 1})
        self.assertEqual(result["by_platform"], {"douyin": 0, "xhs": 1})
        self.assertEqual(result["recovered"], 0)

    def test_blocked_workbook_only_rebuilds_the_report(self):
        rid = self.source()["run_id"]
        with patch("phoneflow.excel.export", side_effect=PermissionError) as write:
            failed = self.cli("repair", rid)
        self.assertEqual((failed["status"], failed["export_error"], write.call_count),
                         ("partial", "PermissionError", 2))
        with patch("phoneflow.offline.review") as read, patch("phoneflow.live.execute") as live:
            fixed = self.cli("export", failed["run_id"])
            read.assert_not_called()
            live.assert_not_called()
        self.assertEqual((fixed["comments"], fixed["added"], fixed["gaps"]), (2, 2, 0))
        self.assertTrue(Path(fixed["path"]).exists())

    def test_ambiguous_and_same_prefix_are_not_substituted(self):
        self.items["xhs"].append({**self.items["xhs"][0], "title": "sample second"})
        self.items["douyin"].append({**self.items["douyin"][0], "ref": "same2", "title": "sample second"})
        rid = self.source()["run_id"]
        result = self.cli("repair", rid)
        self.assertEqual(result["decisions"], {"ambiguous": 1, "filled": 2})
        self.assertEqual(result["comments"], 2)
        detail = json.loads(Path(result["gap_path"]).read_text("utf8"))
        self.assertEqual({r["ref"] for r in detail if r["added"]}, {"same", "same2"})
        self.assertEqual(tasks.stats(self.root, result["run_id"])["invocations"], 1)

    def test_missed_reference_and_result_for_a_different_target(self):
        rid = self.source()["run_id"]
        def other(*args, **kwargs):
            if kwargs["platform"] == "douyin":
                raise LookupError
            return {"notes": [{"platform": "xhs", "ref": "different", "comments": []}]}
        with patch("phoneflow.offline.review", side_effect=other):
            result = self.cli("repair", rid)
        self.assertEqual(result["decisions"], {"unmatched": 2})
        self.assertEqual((result["added"], result["gaps"], result["undetermined"]), (0, 2, 2))

    def test_same_delta_twice_and_explicit_zero_budget(self):
        rid = self.source()["run_id"]
        zero = self.cli("repair", rid, "--limit", "0")
        self.assertEqual((zero["attempted"], zero["decisions"]), (0, {"budget": 2}))
        result = self.cli("repair", rid)
        delta = self.root / "delta.json"
        already = self.items["xhs"][0]
        delta.write_text(json.dumps([dict(already, platform="xhs")]), encoding="utf8")
        again = self.cli("export", result["run_id"], "--supplement", str(delta), "--supplement", str(delta))
        self.assertEqual((again["added"], again["comments"]), (0, 2))
        self.assertEqual(archive.export(self.root, rid)["comments"], 0)

    def test_stop_and_resume_reuses_the_first_read(self):
        from phoneflow import offline
        real = offline.review
        rid = self.source()["run_id"]
        def stop_second(*args, **kwargs):
            if kwargs["platform"] == "xhs":
                raise KeyboardInterrupt
            return real(*args, **kwargs)
        with patch("phoneflow.offline.review", side_effect=stop_second):
            stopped = self.cli("repair", rid)
        self.assertEqual(stopped["status"], "interrupted")
        with patch("phoneflow.offline.review", wraps=real) as resumed:
            final = self.cli("resume", stopped["run_id"])
        self.assertEqual(resumed.call_count, 1)
        self.assertEqual((final["status"], final["comments"]), ("completed", 2))

    def test_archived_follow_up_is_self_contained(self):
        from phoneflow.retention import copy_run
        rid = self.source()["run_id"]
        repair = self.cli("repair", rid)["run_id"]
        root = Path(copy_run(self.root, repair)["path"])
        self.assertEqual(len(archive.history(root)["runs"]), 1)
        self.assertEqual(archive.export(root, repair)["comments"], 2)
