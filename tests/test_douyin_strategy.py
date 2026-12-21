"""M15 samples, time limits and read-only entry points. No phone or waiting."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from xml.etree import ElementTree

from openpyxl import load_workbook

from phoneflow import archive, entry
from phoneflow.adapters import douyin, douyin_ui as ui
from phoneflow.adapters.douyin_discovery import Discovery
from phoneflow.adapters.douyin_live import Douyin
from phoneflow.device.commands import BudgetExpired, Control, StopRequested
from phoneflow.storage import open_store
from phoneflow.summary import compact


def screen(body):
    return ElementTree.fromstring('<hierarchy><node bounds="[0,0][1000,2000]">' + body + '</node></hierarchy>')


def post(ref, title="City 骑行", **values):
    return dict(ref=ref, title=title, author_name="测试", author_ref="demo", likes=2,
                comments=[{"id": "1", "text": "赞"}]) | values


def options(**overrides):
    return dict(count=6, seconds=0, hit_ms=1400, miss_ms=300, include="city，路线", exclude="广告、付费",
                collect_limit=1, comment_screens=1, threads=0) | overrides


class StrategyTests(unittest.TestCase):
    def test_hit_budget_counts_distinct_first_matches_and_keeps_browsing(self):
        data = [post("a"), post("b", "City 付费"), post("a"), post("c", "路线"), post("d", "散步"), post("e")]
        r = douyin.interests(None, posts=data, **options(collect_limit=2))
        self.assertEqual([r[k] for k in ("visited", "matched", "passed", "excluded", "collected", "with_comments")],
                         [6, 4, 2, 1, 2, 2])
        self.assertEqual([p["ref"] for p in r["notes"]], ["a", "c"])
        self.assertEqual([p["sample_requested"] for p in r["items"]], [True, True, False])

    def test_either_limit_finishes_and_disabled_collection_never_creates_gaps(self):
        data = [post("a", "other"), post("b"), post("c")]
        for count, seconds, visits in ((1, 10, 1), (0, 1, 2), (3, 0, 3), (3, 1, 2)):
            r = douyin.interests(None, posts=data, **options(count=count, seconds=seconds, collect_limit=0))
            self.assertEqual(r["visited"], visits)
            self.assertFalse(r["notes"])
        for args in (dict(count=0), dict(threads=13), dict(miss_ms=-1)):
            with self.assertRaises(ValueError):
                douyin.interests(None, posts=data, **options(**args))

    def test_missing_panel_spends_one_slot_and_does_not_replay(self):
        app = Douyin(Mock(control=Control()), {})
        app.read_feed = Mock(side_effect=[(post("a"), None), (post("b"), (950, 300))])
        result = Discovery(app).interests(None, **options(count=2))
        self.assertEqual([result[k] for k in ("visited", "matched", "unread", "collected")], [2, 2, 1, 0])
        app.phone.tap.assert_not_called()
        self.assertEqual(app.phone.swipe.call_count, 1)

    def test_budget_stops_inside_a_read_and_restores_the_parent_deadline(self):
        control = Control()
        app = Douyin(Mock(control=control), {})
        old = control.deadline
        clock = [old - 60]
        def read(end):
            clock[0] += 1.2
            control.remaining()
            return post(str(clock[0])), None
        app.read_feed = Mock(side_effect=read)
        with patch("time.monotonic", side_effect=lambda: clock[0]):
            outcome = Discovery(app).interests(None, **options(seconds=2, collect_limit=0))
        self.assertEqual(outcome["visited"], 1)
        self.assertEqual(control.deadline, old)
        for error in (StopRequested, BudgetExpired):
            app.read_feed = Mock(side_effect=error())
            with self.assertRaises(error):
                Discovery(app).interests(None, **options(seconds=2))
            self.assertEqual(control.deadline, old)

    def test_local_viewing_time_ends_inside_an_interest_video_with_comments(self):
        control = Control()
        app = Douyin(Mock(control=control), {})
        original = control.deadline
        clock = [original - 60]
        app.read_feed = Mock(return_value=(post("a"), (900, 600)))

        def read(*args, on_progress):
            on_progress([{"id": "1", "text": "第一条"}])
            on_progress([{"id": "1", "text": "第一条"}, {"id": "2", "text": "第二条"}])
            clock[0] += 3
            control.remaining()

        app.read_comments = Mock(side_effect=read)
        with patch("time.monotonic", side_effect=lambda: clock[0]):
            result = Discovery(app).interests(None, **options(seconds=2, comment_limit=-1))
        self.assertEqual([r["id"] for r in result["notes"][0]["comments"]], ["1", "2"])
        self.assertEqual(result["notes"][0]["comment_stop"], "time")
        self.assertEqual(control.deadline, original)
        app.phone.swipe.assert_not_called()

    def test_real_swipe_count_and_stays(self):
        app = Douyin(Mock(control=Control()), {"browse_limit": 2})
        app.read_feed = Mock(side_effect=[(post("a"), (920, 410)), (post("b", "other"), None)])
        app.read_comments = Mock(return_value=[])
        r = Discovery(app).interests(None, **options())
        self.assertEqual([r["collected"], r["with_comments"]], [1, 0])
        self.assertEqual([args[0][0] for args in app.phone.pause.call_args_list][-2:], [1.4, .3])
        app.read_comments.assert_called_once()
        app.phone.swipe.assert_called_once()

    def test_creator_selects_works_within_one_public_account(self):
        posts = [post("1", pinned=True), post("1"), post("2", likes=28), post("3", author_ref="other")]
        for sort, order in (("visible", ["1", "2"]), ("likes", ["2", "1"])):
            args = dict(posts=posts, creator="测试", limit=2, screens=1, sort=sort)
            r = douyin.creator(None, account="demo", **args)
            self.assertEqual([p["ref"] for p in r["items"]], order)
            self.assertTrue(next(p for p in r["items"] if p["ref"] == "1")["pinned"])
            self.assertEqual(douyin.creator(None, account="", **args)["gap"], "ambiguous_creator")
            self.assertEqual(douyin.creator(None, account="missing", **args)["shortfall"], 2)

    def test_grid_skips_partial_or_advertised_tiles(self):
        tile = ('<node resource-id="container" bounds="[0,480][330,910]">'
                '<node clickable="true" bounds="[0,480][330,910]"/><node resource-id="cover"/>'
                '<node text="置顶"/><node text="1.2万" bounds="[20,860][200,893]"/></node>')
        tree = screen(tile + tile.replace("置顶", "直播") + tile.replace("480", "760"))
        self.assertEqual(list(ui.tiles(tree)), [{"point": (165, 695), "pinned": True, "likes": 12000}])

    def test_popular_scan_reaches_later_pages_even_after_a_weak_page(self):
        app = Douyin(Mock(control=Control()), {})
        app.phone.layout.return_value = screen("")
        app.read_feed = Mock(side_effect=[(post("a", "一"), None), (post("c", "三"), None)])
        pages = [[dict(likes=n, point=(200, 700), pinned=False)] for n in (21, 8, 54)]
        with patch.object(ui, "tiles", side_effect=pages):
            posts = Discovery(app).works(screen(""), "测试", "demo", 3, 1, "likes")
        self.assertEqual([p["likes"] for p in posts], [21, 54])
        self.assertEqual(app.phone.tap.call_count, 2)

    def test_missing_or_conflicting_profile_ends_without_trying_other_users(self):
        phone = Mock(control=Control())
        app = Douyin(phone, {})
        page = screen('<node resource-id="text1" text="用户" bounds="[310,250][430,320]"/>')
        phone.layout.side_effect = [page, page, screen('<node text="抖音号：other"/>')]
        discovery = Discovery(app)
        discovery.names = Mock(return_value=[(450, 400)])
        discovery.works = Mock()
        r = discovery.creator(None, creator="测试", account="demo", screens=2, limit=1, sort="likes")
        self.assertEqual(r["gap"], "account_mismatch")
        discovery.works.assert_not_called()
        self.assertEqual(phone.tap.call_count, 2)

    def test_names_are_only_taken_from_the_name_column(self):
        page = screen('<node class="RecyclerView"><node bounds="[0,400][1000,600]">'
                      '<node text="Demo" bounds="[270,410][400,470]"/>'
                      '<node text="Demo" bounds="[760,410][970,470]"/>'
                      '<node text="Demo" bounds="[270,540][400,570]"/></node></node>')
        app = Douyin(Mock(control=Control()), {})
        self.assertEqual(Discovery(app).names(page, "Demo"), [(335, 440)])
        app.phone.capture.assert_not_called()


class IntegratedTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def test_interest_summary_archive_and_reexport(self):
        r = compact(entry.launch(self.root, preset="douyin_interests"))
        self.assertEqual((r["visited"], r["matched"], r["passed"], r["collected"], r["with_comments"]),
                         (6, 4, 2, 3, 2))
        saved = archive.snapshot(self.root, r["run_id"])
        self.assertEqual(saved["style"], "feedback")
        self.assertEqual(len(saved["data"]["items"]), 4)
        self.assertFalse(saved["data"]["items"][-1]["sample_requested"])
        self.assertEqual(r["gaps"], 0)
        for report in (r, archive.export(self.root, r["run_id"])):
            book = load_workbook(report["path"], read_only=True)
            self.addCleanup(book.close)
            self.assertIn("命中 4", book["采集概览"]["A2"].value)
            self.assertNotIn("目标 20", str(list(book["采集缺口"].values)))

    def test_joint_workbook_does_not_merge_equal_ids_from_different_platforms(self):
        r = entry.launch(self.root, preset="cross_platform_feedback")
        data = archive.snapshot(self.root, r["run_id"])["data"]
        self.assertEqual({row["platform"] for row in data["rows"] if row["id"] == "m1"}, {"xhs", "douyin"})
        self.assertEqual(r["by_platform"], {"xhs": 1, "douyin": 4})
        wb = load_workbook(r["path"], read_only=True)
        self.addCleanup(wb.close)
        self.assertEqual(len(wb.sheetnames), 6)
        values = list(wb["评论原文"].iter_rows(min_row=5, values_only=True))
        self.assertEqual(len(values), 5)
        self.assertIn("reader_demo", values[1] + values[2] + values[3] + values[4])

    def test_expand_limit_zero_survives_recollection(self):
        r = entry.launch(self.root, preset="douyin_feedback", params={"threads": 0})
        self.assertEqual(r["comments"], 3)
        again = entry.recollect(self.root, r["run_id"], "douyin", "d-01")
        self.assertEqual(again["comments"], 2)

    def test_missing_creator_is_reported_and_does_not_fall_through(self):
        result = entry.launch(self.root, preset="douyin_creator", params={"creator": "没有此人"})
        self.assertEqual((result["status"], result["posts"], result["shortfall"]), ("partial", 0, 2))
        self.assertEqual(compact(result)["errors"], {"creator_not_found": 1})
        self.assertEqual(archive.snapshot(self.root, result["run_id"])["data"]["overview"]["shortfall"], 2)
        with open_store(self.root) as store:
            row = store.outcomes(result["run_id"])["works", "-"]
            self.assertEqual(row.output["gap"], "creator_not_found")
