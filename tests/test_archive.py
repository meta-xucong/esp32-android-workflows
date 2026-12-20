"""T12. Export is a local projection, never a workflow replay."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from openpyxl import load_workbook

from phoneflow import archive, entry, offline, runtime, tasks, workflows
from phoneflow.__main__ import dispatch, parse_args
from phoneflow.device.commands import StopRequested
from phoneflow.runner import Action
from phoneflow.storage import open_store


class ArchiveTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def cli(self, *args):
        return dispatch(parse_args([*args, "--work-dir", str(self.root)]))

    def interrupted(self):
        def build(data):
            actions = offline.registry(data)
            original = actions["xhs.review"]
            def collect(ctx, **args):
                if ctx.item_key == "xhs-04":
                    raise StopRequested
                return original.execute(ctx, **args)
            actions["xhs.review"] = Action(collect, "notes")
            return actions
        fixture = json.loads((entry.EXAMPLES / "fixtures/review.json").read_text(encoding="utf-8"))
        flow = workflows.load(entry.EXAMPLES / "joint-review.yaml")
        return runtime.execute(self.root, snapshot={"flow": flow, "fixture": fixture}, build_actions=build)

    def test_interruption_exports_three_and_preserves_source_and_dispatches(self):
        stopped = self.interrupted()
        self.assertIsNone(stopped["path"])
        rid = stopped["run_id"]
        state = tasks.status(self.root, rid)
        with open_store(self.root) as store:
            before = list(store.db.iterdump())
        with patch("phoneflow.entry.launch") as start, patch("phoneflow.live.execute") as phone:
            restored = self.cli("export", rid)
            self.assertEqual((restored["status"], restored["saved_posts"], restored["gaps"]),
                             ("partial", 3, 1))
            self.assertEqual(self.cli("history", "--status", "interrupted", "--gaps")["runs"][0]["saved_posts"], 3)
            self.assertEqual(self.cli("history", "--status", "completed")["runs"], [])
            start.assert_not_called()
            phone.assert_not_called()
        self.assertEqual(tasks.status(self.root, rid), state)
        with open_store(self.root) as store:
            self.assertEqual(list(store.db.iterdump()), before)
        final = entry.launch(self.root, run_id=rid)
        self.assertEqual(final["status"], "completed")

    def test_locked_original_export_then_repeat_and_move(self):
        with patch("phoneflow.excel.export", side_effect=PermissionError):
            failed = entry.launch(self.root, preset="cross_platform_review")
        self.assertIsNone(failed["path"])
        rid = failed["run_id"]
        a = self.cli("export", rid)
        self.assertEqual((a["rows"], a["source_status"]), (4, "partial"))
        first = Path(a["path"])
        first.rename(first.with_name("moved.xlsx"))
        b = self.cli("export", rid)
        c = self.cli("export", rid)
        self.assertNotEqual(b["path"], c["path"])
        def cells(path):
            wb = load_workbook(path)
            try:
                return [list(s.values) for s in wb]
            finally:
                wb.close()
        self.assertEqual(cells(first.with_name("moved.xlsx")), cells(c["path"]))
        self.assertEqual(cells(b["path"]), cells(c["path"]))

    def test_json_html_no_config_and_bounded_write_recovery(self):
        source = entry.launch(self.root, preset="xhs_note_review")
        rid = source["run_id"]
        html = self.cli("export", rid, "--format", "html")
        self.assertIn("公开评论", Path(html["path"]).read_text(encoding="utf-8"))
        self.assertEqual(len(json.loads(Path(html["json"]).read_text(encoding="utf-8"))), 5)
        with patch("phoneflow.archive.write", side_effect=PermissionError) as write:
            err = self.cli("export", rid)
            self.assertEqual(write.call_count, 2)
            self.assertEqual((err["run_id"], err["error"]), (rid, "PermissionError"))
        with patch("phoneflow.archive.write", side_effect=[PermissionError, {"count": 1, "path": "ok"}]):
            self.assertEqual(self.cli("export", rid)["path"], "ok")

    def test_empty_history_bad_id_and_normal_json(self):
        self.assertEqual(self.cli("history")["runs"], [])
        self.assertEqual(self.cli("export", "absent")["error"], "LookupError")
        for path in ("review.yaml", "xhs-search.yaml", "douyin-browse.yaml"):
            original = entry.launch(self.root, workflow=entry.EXAMPLES / path)
            actual = self.cli("export", original["run_id"])
            self.assertEqual(Path(original["path"]).read_bytes(), Path(actual["path"]).read_bytes())
        self.assertEqual(len(self.cli("history", "--limit", "2")["runs"]), 2)

    def test_listing_does_not_require_a_comment_read(self):
        rid = entry.launch(self.root, preset="xhs_visible_posts")["run_id"]
        data = self.cli("export", rid, "--format", "xlsx")
        self.assertEqual((data["status"], data["rows"], data["gaps"]), ("completed", 0, 0))
        self.assertGreater(data["posts"], 0)
        self.assertEqual(self.cli("gaps", rid)["gaps"], 0)
        book = load_workbook(data["path"])
        try:
            self.assertEqual(book["作品明细"]["H5"].value, "仅选取作品")
        finally:
            book.close()

    def test_completed_comment_step_with_empty_text_is_still_a_read(self):
        flow = workflows.load(entry.EXAMPLES / "review.yaml")
        fixture = {"xhs": [{"ref": "empty", "title": "城市骑行", "likes": 1,
                            "author_ref": "demo", "comments_total": 0, "comments": []}], "douyin": []}
        result = runtime.execute(self.root, snapshot={"flow": flow, "fixture": fixture},
                                 build_actions=offline.registry)
        data = self.cli("export", result["run_id"])
        self.assertEqual((data["saved_posts"], data["gap_counts"]), (1, {}))
        self.assertEqual(self.cli("history")["runs"][0]["saved_posts"], 1)
