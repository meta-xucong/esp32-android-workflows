import unittest
from unittest.mock import Mock
from xml.etree import ElementTree

from phoneflow.adapters import douyin_ui, xhs_ui
from phoneflow.adapters.composer import Composer, reply_target, title_matches
from phoneflow.adapters.douyin_live import Douyin
from phoneflow.adapters.xhs_live import Xiaohongshu
from phoneflow.publishing import TargetUnavailable


def screen(xml):
    return ElementTree.fromstring('<hierarchy><node bounds="[0,0][1000,2000]">' + xml +
                                  '</node></hierarchy>')


def editor(value, package="demo"):
    return screen(f'<node package="{package}" class="android.widget.EditText" focused="true" '
                  f'text="{value}" bounds="[50,800][900,1000]"/>'
                  f'<node package="{package}" class="android.widget.TextView" text="发送" '
                  'enabled="true" bounds="[800,1050][900,1150]"/>')


class ComposerTests(unittest.TestCase):
    def setUp(self):
        self.app = Mock()
        self.app.comment_entry.return_value = ((100, 200), None)
        self.phone = self.app.phone
        self.composer = Composer(self.app, "xhs", "demo", {"说点什么..."})
        self.post = dict(ref="p", author_name="demo", title="demo work", platform="xhs",
                         keyword="demo", search_screens=2)

    def test_does_not_press_until_runner_dispatches(self):
        self.phone.layout.side_effect = [editor("说点什么..."), editor("1")]
        submit = self.composer.comment(None, target=self.post, text="1")
        self.phone.tap.assert_called_once_with(100, 200)
        self.phone.text.assert_called_once_with("1")
        submit()
        self.phone.tap.assert_called_with(850, 1100)
        self.assertEqual(self.phone.layout.call_count, 2)

    def test_existing_draft_wrong_thread_and_wrong_app_are_not_modified(self):
        for form in (editor("old draft"), editor("回复other"), editor("说点什么...", "different")):
            self.phone.layout.return_value = form
            with self.assertRaises(TargetUnavailable):
                self.composer.comment(None, target=self.post, text="1")
        self.phone.text.assert_not_called()

    def test_changed_draft_never_dispatches(self):
        self.phone.layout.side_effect = [editor("说点什么..."), editor("11")]
        with self.assertRaises(TargetUnavailable):
            self.composer.comment(None, target=self.post, text="1")
        self.phone.tap.assert_called_once_with(100, 200)

    def test_rotating_prompts_require_an_initially_disabled_send_control(self):
        composer = Composer(self.app, "douyin", "demo", None)
        self.post["platform"] = "douyin"
        self.phone.layout.return_value = editor("draft")
        with self.assertRaises(TargetUnavailable):
            composer.comment(None, target=self.post, text="1")
        self.phone.text.assert_not_called()
        blank = editor("a fresh hint")
        blank.find(".//node[@text='发送']").set("enabled", "false")
        self.phone.layout.side_effect = [blank, editor("1")]
        composer.comment(None, target=self.post, text="1")()
        self.phone.tap.assert_called_with(850, 1100)

    def test_reply_requires_comment_and_exact_name_in_editor(self):
        with self.assertRaises(TargetUnavailable):
            self.composer.reply(None, target=self.post, text="1", comment_ref=None)
        self.app.address_post.assert_not_called()
        ref = {"id": "test", "text": "original"}
        self.app.comment_entry.return_value = ((55, 80), "demo")
        for hint in ("说点什么...", "回复demox"):
            self.phone.layout.return_value = editor(hint)
            with self.assertRaises(TargetUnavailable):
                self.composer.reply(None, target=self.post, text="1", comment_ref=ref)
        self.phone.text.assert_not_called()
        self.phone.layout.side_effect = [editor("回复 @demo："), editor("1")]
        dispatch = self.composer.reply(None, target=self.post, text="1", comment_ref=ref)
        dispatch()
        self.phone.tap.assert_called_with(850, 1100)

    def test_no_bare_reference_cross_platform_or_control_character(self):
        for target in ("ref", {**self.post, "platform": "douyin"}):
            with self.assertRaises(TargetUnavailable):
                self.composer.comment(None, target=target, text="1")
        for text in ("", "%s", "a\nb"):
            with self.assertRaises(ValueError):
                self.composer.comment(None, target=self.post, text=text)
        self.app.address_post.assert_not_called()

    def test_target_caption_short_partial_and_wrong(self):
        self.assertTrue(title_matches("demo title", "demo title and details"))
        self.assertTrue(title_matches("abcdefghijklm", "abcdefghijkl…"))
        self.assertFalse(title_matches("demo title", "demo"))
        self.assertFalse(title_matches("demo", "unrelated"))

    def test_reply_targets_use_exact_anchors_and_reject_duplicate_comments(self):
        dy = screen('<node class="FrameLayout" content-desc="row">'
                    '<node resource-id="id/avatar"/><node resource-id="id/title" text="user"/>'
                    '<node resource-id="id/content" text="body"/>'
                    '<node text="回复" clickable="true" bounds="[50,60][70,80]"/></node>')
        xhs = screen('<node class="RecyclerView"><node><node clickable="true" text="user"/>'
                     '<node text="body"/><node text="day 回复" bounds="[50,60][70,80]"/></node></node>')
        for ui, tree in ((douyin_ui, dy), (xhs_ui, xhs)):
            rows = list(ui.comment_targets(tree, "p"))
            ref = list(ui.comments(tree, "p"))[0]
            self.assertEqual(reply_target(rows, ref), ((60, 70), "user"))
            with self.assertRaises(TargetUnavailable):
                reply_target(rows * 2, ref)
            with self.assertRaises(TargetUnavailable):
                reply_target(rows, {**ref, "text": "other"})

    def test_missing_work_is_bounded_and_never_taps(self):
        for app in (Xiaohongshu(self.phone, {}), Douyin(self.phone, {})):
            self.phone.reset_mock()
            self.phone.layout.return_value = screen("")
            with self.assertRaises(TargetUnavailable):
                app.address_post(self.post)
            self.assertEqual(self.phone.start.call_count, 2)
            self.assertEqual(self.phone.layout.call_count, 4)
            self.phone.tap.assert_not_called()
