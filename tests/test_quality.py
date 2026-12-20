"""T13. Coverage is separate from execution state. Corrections never rewrite the source."""
import json
import tempfile
import unittest
from pathlib import Path

from openpyxl import load_workbook

from phoneflow import archive, entry, quality
from phoneflow.__main__ import dispatch, parse_args


class QualityTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.sample = json.loads((entry.EXAMPLES / "fixtures/review.json").read_text(encoding="utf-8"))

    def start(self, preset="xhs_note_review"):
        path = self.root / "sample.json"
        path.write_text(json.dumps(self.sample), encoding="utf-8")
        return entry.launch(self.root, preset=preset, fixture=path, params={"posts": 5})

    def test_single_and_joint_agree_on_coverage_and_identity(self):
        del self.sample["xhs"][2]["author_ref"]
        single, joint = self.start(), self.start("cross_platform_review")
        for r in (single, joint):
            self.assertEqual(r["status"], "completed")
            self.assertEqual(r["by_platform"]["xhs"], 4)
            self.assertEqual(r["requested"]["xhs"], 5)
            self.assertEqual(r["posts_by_platform"]["xhs"], 5)
            self.assertEqual(r["zero_comments"], 1)
            self.assertEqual(r["gap_counts"], {"author_id_unavailable": 1})
        self.assertEqual(single["comments"], 4)
        self.assertEqual(joint["comments"], 7)
        self.assertEqual(joint["posts_by_platform"]["douyin"], 2)

    def test_gap_list_distinguishes_empty_screen_and_missing_id(self):
        self.sample["xhs"][2].update(comments=[], comments_total=8, author_ref=None)
        rid = self.start()["run_id"]
        result = dispatch(parse_args(["gaps", rid, "--work-dir", str(self.root)]))
        records = json.loads(Path(result["path"]).read_text(encoding="utf-8"))
        self.assertEqual(result["gaps"], 1)
        self.assertEqual(records, [{"platform": "xhs", "ref": "xhs-03",
                                    "gaps": ["author_id_unavailable", "no_visible_text"]}])
        empty = entry.launch(self.root, preset="cross_platform_review", params={"keyword": "unmatched"})
        self.assertEqual(set(empty["empty_sources"]), {"xhs", "douyin"})
        self.assertEqual(empty["gaps"], 0)

    def test_unreliable_ids_preserve_distinct_records(self):
        for missing in ("platform", "post_ref", "id"):
            row = {"id": "a", "platform": "p", "post_ref": "post", "text": "same"}
            del row[missing]
            self.assertEqual(len(list(quality.unique_rows([row, row]))), 2)

    def test_unusable_supplement_rows_do_not_drop_other_changes(self):
        rid = self.start()["run_id"]
        delta = self.root / "extra.json"
        delta.write_text(json.dumps([None, {"platform": [], "ref": "xhs-03"},
                                     {"platform": "xhs", "ref": "xhs-03", "comments": [
                                         None, {"id": "extra", "text": "new"}]}]), encoding="utf-8")
        data = archive.export(self.root, rid, supplements=[delta])
        self.assertEqual((data["added"], data["unmatched"], data["comments"]), (1, 3, 5))
        delta.write_text("{}", encoding="utf-8")
        self.assertEqual(archive.export(self.root, rid, supplements=[delta]),
                         {"status": "failed", "run_id": rid, "error": "ValueError"})

    def test_twenty_plus_seven_twice_and_unknown_target(self):
        self.sample["xhs"] = [{"ref": "p", "title": "城市骑行", "likes": 12, "author_name": "sample",
                               "comments": [{"text": str(i), "id": str(i)} for i in range(20)]}]
        run = self.start()
        self.assertEqual((run["comments"], run["gaps"]), (20, 1))
        delta = self.root / "extra.json"
        delta.write_text(json.dumps([
            {"platform": "xhs", "ref": "p", "author_ref": "001", "title": "overwrite",
             "comments": [{"id": str(i), "text": "new"} for i in range(19, 27)]},
            {"platform": "douyin", "ref": "p", "author_ref": "wrong"}]), encoding="utf-8")
        result = dispatch(parse_args(["export", run["run_id"], "--work-dir", str(self.root),
                                      "--format", "xlsx", "--supplement", str(delta), "--supplement", str(delta)]))
        self.assertEqual((result["comments"], result["added"], result["gaps"]), (27, 7, 0))
        self.assertEqual(result["status"], "partial")
        book = load_workbook(result["path"])
        try:
            rows = list(book["评论原文"].iter_rows(min_row=5, values_only=True))
            self.assertEqual(sum(r[7] == "补采" for r in rows), 7)
            self.assertEqual(rows[19][1], "19")
            self.assertEqual(book["作品明细"]["B5"].value, "城市骑行")
            self.assertEqual(book["作品明细"]["D5"].value, "001")
        finally:
            book.close()
        original = archive.export(self.root, run["run_id"])
        self.assertEqual((original["comments"], original["gaps"]), (20, 1))
