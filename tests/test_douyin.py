"""Douyin gestures and parsing use synthetic view trees only."""

import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from phoneflow.adapters.douyin_live import Douyin
from phoneflow.adapters.douyin_ui import caption
from phoneflow.device.android import Android
from phoneflow.device.commands import Control, Scripted


def session(*outputs):
    commands = Scripted(*outputs)
    phone = Android(commands, Control())
    phone.pause = Mock()
    return Douyin(phone, {"browse_limit": 4}), commands


class FeedTests(unittest.TestCase):
    def test_no_extra_commands_on_the_feed(self):
        app, trace = session()
        action = app.registry()["douyin.browse"]
        self.assertFalse(action.retry_safe)
        result = action.execute(None, count=30)
        self.assertEqual(result, {"items": [], "visited": 4, "unread": 0})
        self.assertEqual(len(trace.calls), 4)
        self.assertIn("snssdk1128://feed", trace.calls[0][-1])
        self.assertTrue(all("input swipe" in c[1] for c in trace.calls[1:]))

    def test_match_reads_only_one_screen_and_no_like_or_follow(self):
        data = b"""<hierarchy><node bounds="[0,0][1000,2000]">
           <node text="@demo" bounds="[40,1250][570,1320]"/>
           <node resource-id="app:id/desc" text="A city RIDE" bounds="[40,1360][770,1480]"/>
           <node content-desc="like" bounds="[900,1200][980,1300]"/>
        </node></hierarchy>"""
        app, trace = session(b"", b"", data)
        result = app.browse(None, count=1, match="Ride")
        self.assertEqual(result["items"][0]["author_name"], "demo")
        self.assertEqual(len(trace.calls), 3)
        self.assertEqual(trace.calls[1], ("shell", "input keyevent KEYCODE_MEDIA_PAUSE"))
        self.assertIn("uiautomator", trace.calls[2][-1])

    def test_zero_limit_does_not_launch(self):
        app, trace = session()
        self.assertEqual(app.browse(None, count=0)["visited"], 0)
        self.assertFalse(trace.calls)

    def test_missing_panel_preserves_match_and_does_not_tap(self):
        content = page('<node resource-id="app:id/desc" text="ride" bounds="[50,1160][500,1230]"/>')
        app, trace = session(b"", b"", content)
        result = app.browse(None, count=1, match="ride", comment_screens=2)
        self.assertEqual(result["items"][0]["gap"], "comment_panel_unavailable")
        self.assertEqual(result["unread"], 1)
        self.assertFalse(any("tap" in a[-1] for a in trace.calls))

    def test_unreadable_video_has_only_one_recovery_and_no_replayed_swipe(self):
        app, trace = session()
        app.phone.recover_text = Mock(return_value=[])
        result = app.browse(None, count=1, match="demo")
        self.assertEqual(result["unread"], 1)
        self.assertEqual(sum("uiautomator" in a[-1] for a in trace.calls), 1)
        app.phone.recover_text.assert_called_once()
        self.assertFalse(any("swipe" in a[-1] for a in trace.calls))
        self.assertFalse(any("tap" in a[-1] for a in trace.calls))

    def test_ocr_cannot_invent_buttons_or_interpret_live_chat_as_a_title(self):
        self.assertIsNone(caption(["直播间", "一条发言"]))
        app, trace = session()
        app.phone.recover_text = Mock(return_value=["@样例作者", "城市骑行", "相关搜索"])
        result = app.browse(None, count=1, match="骑行")
        self.assertEqual(result["items"][0]["title"], "城市骑行")
        self.assertEqual(result["items"][0]["source"], "ocr")
        self.assertFalse(any("tap" in c[-1] for c in trace.calls))

    def test_disabled_fallback_does_not_capture_a_screen(self):
        app, trace = session()
        app.settings["ocr_on_error"] = False
        result = app.browse(None, count=1, match="ride")
        self.assertEqual(result["unread"], 1)
        self.assertEqual(len(trace.calls), 3)
        self.assertFalse(any("screencap" in c for c in trace.calls))


def page(parts):
    return ('<hierarchy><node bounds="[0,0][1000,2000]">' + parts + '</node></hierarchy>').encode()


class SearchTests(unittest.TestCase):
    def test_folded_only_first_screen_uses_at_most_one_more_requested_screen(self):
        folded = page('<node text="展开3条回复" clickable="true"/>')
        readable = page("""<node class="android.widget.FrameLayout" content-desc="demo">
            <node resource-id="app:id/avatar"/><node resource-id="app:id/title" text="a"/>
            <node resource-id="app:id/content" text="body"/></node>""")
        for screens, total, next_page, count, swipes in ((5, 8, folded, 0, 1), (2, 8, readable, 1, 1),
                                                         (1, 8, readable, 0, 0), (4, None, readable, 0, 0)):
            app, trace = session(b"", folded, b"", next_page)
            rows = app.read_comments({"ref": "a", "comments_total": total}, (901, 990), screens)
            self.assertEqual(len(rows), count)
            self.assertEqual(sum("swipe" in c[-1] for c in trace.calls), swipes)
            self.assertEqual([c[-1] for c in trace.calls if "tap" in c[-1]], ["input tap 901 990"])

    def test_search_and_read_collects_only_real_text_rows(self):
        card = """
        <node clickable="true" bounds="[10,420][480,1200]">
            <node resource-id="app:id/desc" text="A city ride" bounds="[20,840][470,930]"/>
            <node text="demo" bounds="[60,970][200,1050]"/>
            <node content-desc="未点赞，喜欢1.3万，按钮" bounds="[320,970][460,1050]"/>
        </node>"""
        detail = page("""
        <node resource-id="app:id/title" text="@demo" clickable="true" bounds="[50,1400][270,1500]"/>
        <node content-desc="未点赞，喜欢1.3万，按钮" clickable="true" bounds="[850,800][980,940]"/>
        <node content-desc="评论52，按钮" clickable="true" bounds="[850,1040][980,1160]"/>
        """)
        comments = page("""
        <node class="android.widget.FrameLayout" content-desc="demo comment">
          <node resource-id="app:id/avatar"/>
          <node resource-id="app:id/title" text="anonymous"/>
          <node resource-id="app:id/content" text="nice"/>
          <node content-desc="赞37,未选中"/>
        </node>
        <node text="展开3条回复"/>
        """)
        profile = page('<node text="抖音号：001demo"/>')
        stream = card.replace("A city ride", "stream").replace("<node text=\"demo\"",
                    '<node content-desc="正在直播"/><node text="demo"')
        app, trace = session(b"", page(card + card.replace("A city ride", "广告") + stream),
                             b"", b"", detail, b"", profile, b"", b"", comments, b"", comments)
        results = app.search(None, keyword="骑行", screens=1, limit=5)
        self.assertEqual(len(results["items"]), 1)
        item = results["items"][0]
        self.assertEqual(item["likes"], 13000)
        post = app.review(SimpleNamespace(item=item, attempt=1), target=item["ref"], screens=2)["notes"][0]
        self.assertEqual(post["author_ref"], "001demo")
        self.assertEqual(post["comments_total"], 52)
        self.assertEqual(len(post["comments"]), 1)
        self.assertEqual(app.phone.control.metrics["comment_overlap"], 1)
        self.assertEqual(app.phone.control.metrics["folded_labels"], 2)
        self.assertEqual(app.phone.control.metrics["ad_badges"], 1)
        self.assertEqual(app.phone.control.metrics["live_badges"], 1)
        self.assertEqual(post["comments"][0]["likes"], 37)
        self.assertIn(("shell", "input tap 915 1100"), trace.calls)
        self.assertNotIn(("shell", "input tap 915 870"), trace.calls)
        self.assertEqual(trace.calls.count(("shell", "input keyevent KEYCODE_BACK")), 3)
