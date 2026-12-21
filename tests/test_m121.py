"""Resume a conditional read without reusing a stale local merge."""
import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from openpyxl import load_workbook

from phoneflow import archive, entry, offline, tasks
from phoneflow.storage import open_store


class ResumeTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.path = self.root / "demo.json"
        source = {p: [{"ref": "same", "title": "demo", "author_ref": p, "likes": 3,
                       "comments": [{"id": "first", "text": "test", "screen": 2}]}]
                  for p in ("douyin", "xhs")}
        self.path.write_text(json.dumps(source), encoding="utf8")

    def start(self):
        real = offline.review

        def low(ctx, **kwargs):
            ctx.control.deadline = time.monotonic() + 3
            return real(ctx, **kwargs)

        with patch("phoneflow.offline.review", side_effect=low):
            return entry.launch(self.root, preset="bounded_review", params={"keyword": "demo"}, fixture=self.path)

    def test_resume_rebuilds_only_affected_outputs(self):
        with patch("phoneflow.excel.export", side_effect=KeyboardInterrupt):
            first = self.start()
        rid = first["run_id"]
        self.assertEqual(first["status"], "interrupted")
        with patch("phoneflow.offline.review", wraps=offline.review) as read:
            result = entry.launch(self.root, run_id=rid)
            self.assertEqual(read.call_count, 2)
            self.assertEqual(result["comments"], 2)
            for _ in range(2):
                self.assertEqual(entry.launch(self.root, run_id=rid), result)
            self.assertEqual(read.call_count, 2)
        with open_store(self.root) as store:
            saved = store.outcomes(rid)
            self.assertEqual(len(saved["combined", "-"].output["rows"]), 2)
            self.assertEqual(sum(len(v.output["notes"][0]["comments"]) for k, v in saved.items()
                                 if k[0].startswith("extra_")), 2)
        exported = archive.export(self.root, rid, fmt="json")
        self.assertEqual(exported["comments"], 2)
        notes = json.loads(Path(exported["path"]).read_text(encoding="utf8"))
        self.assertEqual(sum(len(n["comments"]) for n in notes), 2)
        book = load_workbook(result["path"], read_only=True)
        try:
            self.assertEqual(len(list(book.worksheets[2].values)), 6)
        finally:
            book.close()
        self.assertEqual(tasks.stats(self.root, rid)["device_calls"], 0)

    def test_finished_partial_coverage_does_not_request_new_observations(self):
        result = self.start()
        self.assertEqual((result["status"], result["comments"]), ("completed", 0))
        with patch("phoneflow.offline.review", wraps=offline.review) as read:
            for _ in range(2):
                self.assertEqual(entry.launch(self.root, run_id=result["run_id"]), result)
            read.assert_not_called()
        self.assertEqual(result["time_deferred"], 2)

    def test_saved_positions_reserve_budget_across_branches(self):
        from phoneflow import runtime
        from phoneflow.runner import Action

        seen = []
        flow = {"name": "quota", "budget": {"items": 1}, "params": {"list": [{"ref": "one"}]},
                "steps": [{"id": "early", "action": "read", "foreach": "$params.list", "when": {"min_seconds": 5}},
                          {"id": "late", "action": "read", "foreach": "$params.list"},
                          {"id": "end", "action": "end"}]}

        def build(_):
            def read(ctx):
                seen.append(ctx.step_id)
                return {"rows": []}

            return {"read": Action(read), "end": Action(lambda ctx: {})}

        from phoneflow.device.commands import Control
        result = runtime.execute(self.root, snapshot={"flow": flow}, control=Control(run_timeout=3), build_actions=build)
        self.mark_interrupted(result["run_id"])
        done = runtime.execute(self.root, run_id=result["run_id"], build_actions=build)
        self.assertEqual(seen, ["late"])
        self.assertEqual(done["limited_items"], 1)

    def mark_interrupted(self, rid):
        with open_store(self.root) as store, store.db:
            store.db.execute("UPDATE runs SET status='interrupted' WHERE run_id=?", (rid,))

    def test_old_snapshot_rebuild_preserves_previous_workbook(self):
        first = self.start()
        path, rid = Path(first["path"]), first["run_id"]
        before = path.read_bytes()
        self.mark_interrupted(rid)
        with open_store(self.root) as store, store.db:
            store.db.execute("DROP TABLE derived_inputs")
        second = entry.launch(self.root, run_id=rid)
        self.assertEqual(second["comments"], 2)
        self.assertNotEqual(first["path"], second["path"])
        self.assertEqual(before, path.read_bytes())

    def test_export_interruption_alone_needs_no_repeated_read(self):
        with patch("phoneflow.excel.export", side_effect=KeyboardInterrupt):
            first = entry.launch(self.root, preset="bounded_review", params={"keyword": "demo"}, fixture=self.path)
        with patch("phoneflow.offline.review") as read, patch("phoneflow.local.supplement") as merge:
            result = entry.launch(self.root, run_id=first["run_id"])
            self.assertEqual(result["comments"], 2)
            read.assert_not_called()
            merge.assert_not_called()
