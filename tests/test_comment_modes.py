"""Offline pacing, resumption, template and workbook checks for per-post quotas."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from openpyxl import load_workbook

from phoneflow import archive, entry, quality, repair, runtime, templates, local, workflows
from phoneflow.adapters.douyin_live import Douyin
from phoneflow.adapters.xhs_live import Xiaohongshu
from phoneflow.comment_sampling import scan
from phoneflow.device.commands import BudgetExpired, Control, DeviceOffline, StopRequested
from phoneflow.runner import Action
from phoneflow.storage import open_store
from test_xhs_threads import tree, entry as comment, FOLD


def rows(n=12):
    return [{"id": str(i), "text": f"reply {i}", "screen": i + 1, "collapsed_under": str(i)}
            for i in range(n)]


class CollectionTests(unittest.TestCase):
    def setUp(self):
        self.temp = self.enterContext(tempfile.TemporaryDirectory())
        self.work = Path(self.temp)
        self.fixture = self.work / "samples.json"
        posts = [{"ref": f"p{idx}", "title": "topic search " + str(idx), "author_name": "a",
                  "likes": 9 - idx, "author_ref": "id", "comments": rows(1) + rows(n)}
                 for idx, n in enumerate((12, 5))]
        self.fixture.write_text(json.dumps({"xhs": posts, "douyin": posts}), encoding="utf8")

    def run_form(self, preset, limit, **kw):
        raw = dict(templates.DEFAULTS[preset], comment_limit=limit, **kw)
        if "keyword" in raw:
            raw.setdefault("keyword", "topic")
            if "keyword" not in kw:
                raw["keyword"] = "topic"
        form = templates.normalize({"preset": preset, "params": raw})
        result = entry.launch(self.work, fixture=self.fixture, **templates.launch_options(form))
        self.assertEqual(result["status"], "completed", result.get("errors"))
        with open_store(self.work) as store:
            snap = store.snapshot(result["run_id"])
        self.assertEqual(templates.copied(snap)["params"]["comment_limit"], limit)
        saved = archive.snapshot(self.work, result["run_id"])
        return quality.notes(saved["data"]), result

    def test_every_keyword_workflow_supports_both_choices(self):
        for name, params in templates.DEFAULTS.items():
            if "comment_limit" not in params or "keyword" not in params:
                continue
            for limit, expected in ((3, [3, 3]), (-1, [12, 5]), (50, [12, 5])):
                with self.subTest(name=name, limit=limit):
                    notes, result = self.run_form(name, limit)
                    self.assertTrue(notes)
                    self.assertEqual([len(n["comments"]) for n in notes], expected * (len(notes) // 2))
                    self.assertEqual(sum(len(n["comments"]) for n in notes), result["comments"])

    def test_interest_mode_and_template_keep_choice(self):
        for limit, sizes in ((2, [2, 2]), (-1, [12, 5])):
            notes, _ = self.run_form("douyin_interests", limit, include="topic", exclude="")
            self.assertEqual([len(n["comments"]) for n in notes], sizes)
            library = templates.Templates(self.work)
            created = library.update({"preset": "xhs_feedback", "params": {"comment_limit": limit},
                                      "title": "saved"})[0]
            self.assertEqual(library.get(created["id"])["params"]["comment_limit"], limit)

    def test_batch_and_supplement_cannot_double_quota(self):
        notes, result = self.run_form("cross_platform_review", 4, keyword="topic，search")
        self.assertEqual((len(notes), result["comments"]), (4, 16))
        data = archive.snapshot(self.work, result["run_id"])["data"]
        post = data["items"][0]
        changes = quality.merge_changes(data, [[{**post, "comments": rows(100)}]])
        self.assertEqual(changes["added"], 0)
        self.assertEqual(entry.review_target(post, device=None)["comment_limit"], 4)

    def test_sheet_reports_request_and_actual_counts_separately(self):
        notes, result = self.run_form("xhs_feedback", 7)
        with self.subTest():
            book = load_workbook(result["path"], read_only=True)
            self.addCleanup(book.close)
            works = list(book["作品明细"].iter_rows(min_row=5, values_only=True))
            self.assertEqual([r[6] for r in works], [7, 5])
            self.assertEqual([r[-1] for r in works], ["最多 7 条"] * 2)
            self.assertEqual(len(list(book["评论原文"].iter_rows(min_row=5))), 12)
            self.assertEqual([r[7] for r in works], ["已达到指定条数", "已到评论末尾"])

    def test_interrupted_supplement_is_visible_and_can_be_resumed(self):
        for status in ("reading", "deferred"):
            with self.subTest(status=status):
                post = dict(platform="xhs", ref="p", read=False, comment_limit=7)
                saved = dict(style="feedback", data=dict(items=[dict(post)], rows=[]))
                spec = dict(source="original", gaps=[dict(post, gaps=["not_read"])])
                note = dict(post, comments=rows(3), comment_stop="reading")
                step = Mock(status=status, output={"notes": [note]})
                result = repair.combine(saved, spec, {("xhs", "p"): step})
                self.assertEqual(result["repair"]["remaining_targets"], 1)
                self.assertEqual(len(result["data"]["rows"]), 3)
                self.assertEqual(result["detail"][0]["decision"], "pending")

    def test_bad_input_and_old_tasks(self):
        for value in (True, -2, None, "50", 1.5, 10001):
            with self.assertRaises(templates.RequestError):
                templates.normalize({"preset": "xhs_feedback", "params": {"comment_limit": value}})
        self.assertEqual(templates.copied({"flow": {"name": "xhs_feedback"}})["params"]["comment_limit"], 0)

    def test_mid_read_interrupt_preserves_rows_and_restarts_only_missing_work(self):
        for reason in (BudgetExpired, StopRequested, DeviceOffline):
            with self.subTest(reason=reason):
                app = Mock(phone=Mock(control=Control()))
                app.read_panel.side_effect = [rows(2), reason()]
                search = Mock(return_value={"visits": [{"ref": "p", "platform": "xhs"}],
                                           "items": [{"ref": "p", "platform": "xhs"}]})

                def review(ctx, **kwargs):
                    item = dict(ctx.item, author_ref="a", comment_limit=3)
                    sample = scan(app, item, scroll=lambda: None, parse=lambda data, _: (data, []), context=ctx)
                    return {"notes": [{**item, "comments": sample}]}

                def build(_):
                    return {**local.registry(), "xhs.search": Action(search),
                            "xhs.review": Action(review, "notes", device=True)}

                flow = workflows.load(entry.EXAMPLES / "xhs-feedback.yaml")
                flow["params"]["comment_limit"] = 3
                a = runtime.execute(self.work, snapshot={"flow": flow}, build_actions=build)
                self.assertEqual(a["status"], "interrupted")
                kept = quality.notes(archive.snapshot(self.work, a["run_id"])["data"])
                self.assertEqual(len(kept[0]["comments"]), 2)
                self.assertEqual(archive.history(self.work)["runs"][0]["saved_posts"], 1)
                self.assertEqual(archive.latest(self.work), a["run_id"])
                app.read_panel.side_effect = [rows(1), rows(2), [rows(3)[-1]]]
                b = runtime.execute(self.work, run_id=a["run_id"], build_actions=build)
                self.assertEqual((b["status"], b["comments"]), ("completed", 3))
                self.assertEqual(search.call_count, 1)


class PanelTests(unittest.TestCase):
    def test_exact_stop_absorbs_overlap_before_more_taps(self):
        first = tree(comment("A", "1"), comment("B", "2"), FOLD)
        after = tree(comment("B", "2"), comment("C", "3", True), comment("D", "4"), FOLD)
        for limit in (1, 2, 3, 4):
            phone = Mock(control=Control())
            phone.layout.side_effect = [first, after]
            app = Xiaohongshu(phone, {})
            app.width, app.height = 1216, 2688
            post = dict(ref="n", comment_limit=limit)
            got = app.read_comments(post, (100, 500), 18, False, 1, 0)
            self.assertEqual((len(got), post["comment_stop"]), (limit, "limit"))
            self.assertEqual(phone.tap.call_count, 1 + int(limit > 2))
            phone.swipe.assert_not_called()

    def test_unknown_total_stops_on_two_stale_pages_after_one_gap(self):
        phone = Mock(control=Control())
        a, b = tree(comment("A", "1")), tree(comment("B", "2"))
        phone.layout.side_effect = [a, a, b, b, b]
        app = Xiaohongshu(phone, {})
        app.width, app.height = 1216, 2688
        post = dict(ref="n", comment_limit=-1)
        got = app.read_comments(post, (100, 500), None, False, 1)
        self.assertEqual(([r["text"] for r in got], post["comment_stop"]), (["1", "2"], "stalled"))
        self.assertEqual(phone.swipe.call_count, 4)

    def test_changed_total_on_resume_does_not_erase_the_previous_observation(self):
        for platform, cls in (("xhs", Xiaohongshu), ("douyin", Douyin)):
            phone = Mock(control=Control())
            post = dict(ref="same", platform=platform, comment_limit=-1, comments_total=0)
            previous = dict(post, author_ref="author", comments=rows(3))
            ctx = Mock(previous={"notes": [previous]})
            args = (post, None, 0, False, 1) if platform == "xhs" else (post, None, 1)
            got = cls(phone, {}).read_comments(*args, context=ctx)
            self.assertEqual(got, previous["comments"])
            self.assertEqual(post["author_ref"], "author")
            self.assertEqual(post["comment_stop"], "changed")
            phone.tap.assert_not_called()

    def test_expand_another_batch_only_when_that_reply_thread_made_progress(self):
        root = comment("甲", "想了解下")
        first = tree(root, FOLD)
        more = tree(root, comment("乙", "一", True), FOLD)
        last = tree(root, comment("乙", "一", True), comment("丙", "二", True), FOLD)
        for limit, taps in [(3, 2), (-1, 3)]:
            phone = Mock(control=Control())
            app = Xiaohongshu(phone, {})
            app.width, app.height = 1216, 2688
            phone.layout.side_effect = [first, more, last, last, last, last]
            post = dict(ref="n", comment_limit=limit)
            got = app.read_comments(post, (100, 500), None, False, 1)
            self.assertEqual([r["text"] for r in got], ["想了解下", "一", "二"])
            self.assertEqual(phone.control.metrics["thread_expansions"], taps)
            self.assertEqual(phone.tap.call_count, taps + 1)

    def test_expansions_remain_bounded_when_replies_keep_appearing(self):
        phone = Mock(control=Control())
        app = Xiaohongshu(phone, {})
        app.width, app.height = 1216, 2688
        root = comment("甲", "想了解下")
        second = tree(root, comment("乙", "一", True), FOLD)
        phone.layout.side_effect = [tree(root, FOLD), second, second, second]
        with patch("phoneflow.comment_sampling.MAX_EXPANSIONS", 1):
            items = app.read_comments(dict(ref="p", comment_limit=-1), (100, 500), None, False, 1)
        self.assertEqual(len(items), 2)
        self.assertEqual(phone.control.metrics["thread_expansions"], 1)

    def test_panel_footer_ends_sampling_without_scrolling_into_recommendations(self):
        first = tree(comment("A", "没有更多评论了"), '<node text="已经到底了" bounds="[30,1600][280,1690]"/>')
        last = tree(comment("B", "好"), '<node text="- 没有更多评论了 -" bounds="[430,1780][790,1860]"/>')
        app = Xiaohongshu(Mock(control=Control()), {})
        app.width, app.height = 1216, 2688
        app.phone.layout.side_effect = [first, last]
        post = dict(ref="n", comment_limit=-1)
        got = app.read_comments(post, (100, 500), None, False, 1)
        self.assertEqual((len(got), post["comment_stop"]), (2, "end"))
        self.assertEqual(app.phone.swipe.call_count, 1)

    def test_douyin_new_modes_do_not_use_legacy_screen_count(self):
        for limit in (3, -1):
            app = Douyin(Mock(control=Control()), {})
            app.read_panel = Mock(side_effect=[tree(), tree()])
            post = dict(ref="n", comment_limit=limit, comments_total=4)
            def discussion(rs):
                return [(r, "", None) for r in rs], []
            with patch("phoneflow.adapters.douyin_live.ui.discussion",
                       side_effect=[discussion(rows(2)), discussion(rows(4))]):
                got = app.read_comments(post, (100, 600), 1, 0)
            self.assertEqual([r["id"] for r in got], ["0","1","2"] if limit == 3 else ["0","1","2","3"])
            self.assertEqual(app.phone.swipe.call_count, 1)

    def test_bound_and_zero_and_same_text_by_different_people(self):
        app = Xiaohongshu(Mock(control=Control()), {})
        app.width, app.height = 1216, 2688
        post = dict(ref="n", comment_limit=-1)
        self.assertEqual(app.read_comments(post, None, 0, False, 1), [])
        app.phone.tap.assert_not_called()
        app.phone.layout.return_value = tree(comment("A", "hello"), comment("B", "hello"))
        with patch("phoneflow.comment_sampling.MAX_PAGES",1):
            got = app.read_comments(post, (100, 500), 500, False, 1)
        self.assertEqual((len(got), post["comment_stop"]), (2,"pages"))
