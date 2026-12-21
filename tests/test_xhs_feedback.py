"""End-to-end research from synthetic public notes, including offline reclassification."""
import json
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from openpyxl import load_workbook

from phoneflow import archive, entry, feedback, quality
from phoneflow.adapters.xhs_ranking import date_number, rank
from phoneflow.__main__ import dispatch, parse_args


class FeedbackTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.rules = feedback.load()

    def start(self, **params):
        return entry.launch(self.root, preset="xhs_feedback", params=params)

    def workbook(self, result):
        book = load_workbook(result["path"], read_only=True)
        self.addCleanup(book.close)
        return book

    def test_unread_post_keeps_original_thread_budget_for_repair(self):
        with patch("phoneflow.offline.review", side_effect=TimeoutError):
            for cap in (0, 3):
                result = self.start(threads=cap, posts=1)
                saved = archive.snapshot(self.root, result["run_id"])
                item = saved["data"]["items"][0]
                self.assertFalse(item["read"])
                offline = entry.review_target(item, device=None)
                self.assertEqual(offline["thread_limit"], cap)
                self.assertNotIn("previously_unread", offline)
                live = dict(item, keyword="topic", screen=1, search_screens=4)
                target = entry.review_target(live, device="lab")
                self.assertEqual((target["thread_limit"], target["previously_unread"]), (cap, True))
                live["read"] = True
                self.assertNotIn("previously_unread", entry.review_target(live, device="lab"))

    def test_negation_questions_and_attribution(self):
        for text in ("没有出现异响", "售后太差吗？", "听说价格太贵", "他说“电池掉电”"):
            self.assertEqual(feedback.analyse(text, self.rules)[0], feedback.PENDING)
        self.assertEqual(feedback.analyse("我不推荐", self.rules)[0], feedback.NEGATIVE)
        self.assertEqual(feedback.analyse("没有之前那么好看", self.rules)[0], feedback.NEGATIVE)
        self.assertEqual(feedback.analyse("回复 差评：太好看了", self.rules)[0], feedback.POSITIVE)
        self.assertEqual(feedback.analyse("请问好看吗", self.rules)[0], feedback.PENDING)
        self.assertIn("没有出现", feedback.analyse("没有出现异响", self.rules)[1][0]["negators"])
        state, topics = feedback.analyse("续航不错，售后等了两周", self.rules)
        self.assertEqual(state, feedback.MIXED)
        self.assertEqual([(t["topic"], t["state"]) for t in topics],
                         [("续航", feedback.POSITIVE), ("售后", feedback.NEGATIVE)])

    def test_unknowns_last_not_zero_exclude_and_filter(self):
        posts = [{"title": "通勤车" + str(i), "likes": value}
                 for i, value in enumerate([None, 0, 12, 99])]
        self.assertEqual([p["likes"] for p in rank(posts)], [99, 12, 0, None])
        self.assertTrue(rank(posts)[-1]["rank_missing"])
        self.assertEqual([p["likes"] for p in rank(posts, include="通勤,路程", exclude="3", min_likes=1)], [12])
        self.assertEqual([p["title"] for p in rank(posts, "visible")], [p["title"] for p in posts])
        with self.assertRaises(ValueError):
            rank(posts, "other")

    def test_sort_by_comments_and_dates_and_record_scope(self):
        now = datetime(2026, 1, 2)
        self.assertLess(date_number("12-31", now), date_number("昨天", now))
        self.assertLess(date_number("10分钟前", now), date_number("刚刚", now))
        self.assertIsNone(date_number("not shown", now))
        for sort, first in [("comments", "x-002"), ("published", "x-003"), ("likes", "x-001")]:
            r = self.start(sort=sort, screens=3)
            items = archive.snapshot(self.root, r["run_id"])["data"]["items"]
            self.assertEqual((len(items), items[0]["ref"]), (3, first))
            self.assertEqual(items[0]["ranked_by"], sort)
            self.assertEqual(items[0]["search_screens"], 3)

    def test_workbook_six_tabs_identity_parent_ids_and_unique_comment_totals(self):
        result = self.start()
        self.assertEqual((result["posts"], result["comments"], result["negative_comments"],
                          result["mixed_comments"], result["positive_comments"], result["pending_comments"]),
                         (4, 9, 3, 1, 2, 3))
        book = self.workbook(result)
        self.assertEqual(book.sheetnames, ["采集概览", "作品明细", "评论原文", "负面线索", "主题汇总", "采集缺口"])
        comments = list(book["评论原文"].iter_rows(min_row=5, values_only=True))
        self.assertEqual(len(comments), 9)
        self.assertEqual(comments[0][8:11], ("00031", "演示读者甲", "00098"))
        self.assertEqual(comments[1][11:14], ("演示读者甲", "c01", "c01"))
        clues = list(book["负面线索"].iter_rows(min_row=5, values_only=True))
        self.assertEqual(len({r[15] for r in clues}), 4)
        self.assertEqual([r[0] for r in clues if r[15] == "c01"], ["售后"])
        self.assertEqual({r[0] for r in clues if r[15] == "c06"}, {"续航", "价格"})
        self.assertNotIn("c03", [r[15] for r in clues])
        self.assertEqual(self.start(threads=0)["comments"], 8)

    def test_reclassify_with_new_words_preserve_source_and_merge_supplement(self):
        r = self.start()
        original = Path(r["path"]).read_bytes()
        rules = self.root / "local.toml"
        rules.write_text(feedback.DEFAULT.read_text(encoding="utf8").replace(
                         "negative = [", 'negative = ["颜色", '), encoding="utf8")
        extra = self.root / "extra.json"
        extra.write_text(json.dumps([{"ref": "x-001", "platform": "xhs", "comments": [
            {"id": "more", "text": "售后太慢", "commenter_name": "新增", "commenter_ref": "00009",
             "parent_id": "c01", "depth": 1, "reply_to": "甲", "thread_ref": "c01"}]}]), encoding="utf8")
        with patch("phoneflow.live.execute", side_effect=AssertionError):
            edited = dispatch(parse_args(["export", r["run_id"], "--work-dir", str(self.root),
                                          "--format", "feedback", "--rules", str(rules),
                                          "--supplement", str(extra)]))
        self.assertEqual(edited["negative_comments"], 5)
        self.assertEqual((edited["comments"], edited["added"]), (10, 1))
        book = self.workbook(edited)
        last = list(book["评论原文"].iter_rows(min_row=5, values_only=True))[-1]
        self.assertEqual(last[9:13], ("新增", "00009", "甲", "c01"))
        self.assertNotEqual(edited["path"], r["path"])
        self.assertEqual(Path(r["path"]).read_bytes(), original)

    def test_no_matching_posts_still_exports_and_old_reports_upgrade(self):
        empty = self.start(keyword="无此样例")
        self.assertEqual((empty["rows"], empty["posts"]), (0, 0))
        self.assertEqual(len(self.workbook(empty).sheetnames), 6)
        old = entry.launch(self.root, preset="xhs_note_review")
        up = archive.export(self.root, old["run_id"], fmt="feedback")
        self.assertEqual(len(self.workbook(up).sheetnames), 6)
        self.assertEqual(up["comments"], old["comments"])
        unmodified = archive.export(self.root, old["run_id"], fmt="xlsx")
        self.assertEqual(len(self.workbook(unmodified).sheetnames), 3)
