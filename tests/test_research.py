"""M4 end-to-end workflow and Excel round trips, without an attached device."""

import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from openpyxl import load_workbook

from phoneflow import excel, offline, workflows

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


class ResearchTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.fixture = json.loads((EXAMPLES / "fixtures/review.json").read_text(encoding="utf-8"))

    def run_workflow(self, name, failures=None, **params):
        flow = workflows.load(EXAMPLES / name)
        flow["params"].update(params)
        return offline.execute(self.root, snapshot={
            "flow": flow, "fixture": self.fixture, "failures": failures or {}})

    def test_joint_deduplication_and_workbook_layout(self):
        result = self.run_workflow("joint-review.yaml", posts=5)
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["by_platform"], {"douyin": 3, "xhs": 4})
        self.assertEqual((result["posts"], result["rows"]), (7, 7))
        book = load_workbook(result["path"])
        self.addCleanup(book.close)
        self.assertEqual(book.sheetnames, ["采集概览", "作品明细", "评论原文"])
        self.assertEqual(book["评论原文"].max_row, 11)
        self.assertEqual(book["评论原文"].freeze_panes, "B5")
        self.assertEqual(book["作品明细"].auto_filter.ref, "A4:I11")
        self.assertEqual(sum(row[6] for row in book["作品明细"].iter_rows(min_row=5, values_only=True)), 7)
        self.assertEqual(offline.execute(self.root, run_id=result["run_id"]), result)

    def test_search_failure_does_not_suppress_the_other_platform(self):
        result = self.run_workflow("joint-review.yaml", {"douyin.search/-": 5}, posts=5)
        self.assertEqual(result["status"], "partial")
        self.assertEqual(result["by_platform"], {"douyin": 0, "xhs": 4})
        self.assertEqual(result["posts"], 5)

    def test_record_missing_without_losing_other_notes(self):
        result = self.run_workflow("joint-review.yaml",
                                   {"douyin.review/dy-01": 2, "xhs.review/xhs-03": 1})
        self.assertEqual((result["recovered"], result["skipped"], result["gaps"]), (1, 1, 1))
        self.assertEqual(result["posts"], 4)
        self.assertEqual(result["rows"], 2)

    def test_standalone_adapters_and_empty_search(self):
        result = self.run_workflow("douyin-review.yaml")
        self.assertEqual(result["by_platform"], {"douyin": 3})
        result = self.run_workflow("joint-review.yaml", keyword="absent")
        self.assertEqual((result["posts"], result["rows"], result["skipped"]), (0, 0, 0))
        result = self.run_workflow("douyin-browse.yaml", count=10, seconds=2, dwell_ms=1500)
        self.assertEqual((result["visited"], result["rows"]), (2, 0))
        result = self.run_workflow("douyin-browse.yaml", count=3, match="骑行")
        self.assertEqual(result["rows"], 2)

    def test_untrusted_text_and_long_ids_survive_as_literal_cells(self):
        author = "0001234567890123456789"
        result = excel.export(SimpleNamespace(output_dir=self.root), rows=[{
            "platform": "xhs", "post_ref": "p", "author_ref": author,
            "text": "=1+1\x01\n换行", "id": "001", "post_title": "#REF!"}])
        book = load_workbook(result["path"])
        self.addCleanup(book.close)
        self.assertEqual(book["作品明细"]["D5"].value, author)
        self.assertEqual(book["评论原文"]["B5"].value, "=1+1\n换行")
        self.assertEqual(book["评论原文"]["B5"].data_type, "s")
        self.assertEqual(book["评论原文"]["G5"].value, "001")
        self.assertEqual(book["评论原文"]["E5"].data_type, "s")
