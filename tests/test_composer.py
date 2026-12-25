import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from uuid import uuid4
from xml.etree import ElementTree

from phoneflow import runtime, workflows
from phoneflow.adapters import douyin_live, douyin_ui, xhs_live, xhs_ui
from phoneflow.adapters.composer import Composer, reply_target, title_matches
from phoneflow.adapters.douyin_live import Douyin
from phoneflow.adapters.xhs_live import Xiaohongshu
from phoneflow.device.android import Android
from phoneflow.device.commands import CommandTimeout, Control, Scripted
from phoneflow.publishing import Permit, TargetUnavailable
from phoneflow.runner import Action
from phoneflow.storage import open_store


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
        self.phone.layout.side_effect = [editor("说点什么..."), editor("1"),editor("1")]
        submit = self.composer.comment(None, target=self.post, text="1")
        self.phone.tap.assert_called_once_with(100, 200)
        self.phone.text.assert_called_once_with("1")
        submit()
        self.phone.tap.assert_called_with(850, 1100)
        self.assertEqual(self.phone.layout.call_count, 3)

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

    def test_editor_changed_after_prepare_never_uses_old_send_point(self):
        for changed in (editor("new human draft"),editor("1","other")):
            self.phone.reset_mock()
            self.phone.layout.side_effect=[editor("说点什么..."),editor("1"),changed]
            dispatch=self.composer.comment(None,target=self.post,text="1")
            with self.assertRaises(TargetUnavailable):dispatch()
            self.phone.tap.assert_called_once_with(100,200)

    def test_rotating_prompts_require_an_initially_disabled_send_control(self):
        composer = Composer(self.app, "douyin", "demo", None)
        self.post["platform"] = "douyin"
        self.phone.layout.return_value = editor("draft")
        with self.assertRaises(TargetUnavailable):
            composer.comment(None, target=self.post, text="1")
        self.phone.text.assert_not_called()
        blank = editor("a fresh hint")
        blank.find(".//node[@text='发送']").set("enabled", "false")
        self.phone.layout.side_effect = [blank, editor("1"),editor("1")]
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
        self.phone.layout.side_effect = [editor("回复 @demo："), editor("1"),editor("1")]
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
        self.assertFalse(title_matches("abcdefghijklm", "abcdefghijkl…"))
        self.assertFalse(title_matches("abcdefghijkl-original", "abcdefghijkl-OTHER"))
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
            self.assertEqual(self.phone.start.call_count, 1)
            self.assertEqual(self.phone.layout.call_count, 2)
            self.phone.tap.assert_not_called()


class ChineseWorkflowTests(unittest.TestCase):
    """Exercise real adapters and the submission ledger over synthetic device I/O."""

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.jar = self.root / "test.jar"
        self.jar.write_bytes(b"stub")
        self.enterContext(patch("phoneflow.device.text_input.HELPER", self.jar))
        self.enterContext(patch.object(Control, "pause"))

    def exercise(self, platform, operation, *, ack=b"OK (1 test)", authorized=True, changed=False):
        cls, package = {"xhs": (Xiaohongshu, xhs_live.PACKAGE),
                        "douyin": (Douyin, douyin_live.PACKAGE)}[platform]
        text = "骑行，真好！ ESP32"
        target = dict(ref="p", author_name="demo", title="demo work", platform=platform,
                      keyword="demo", search_screens=2)
        args = {"target": target, "text": text}
        hint = "说点什么..."
        if operation == "reply":
            hint = "回复 @示例："
            args["comment_ref"] = {"id": "c1", "text": "原文"}
        form = editor(hint, package)
        form.find(".//node[@text='发送']").set("enabled", "false")
        filled = editor("其他文字" if changed else text, package)
        fake = Scripted(b"", ElementTree.tostring(form, encoding="utf-8"), ack,
                        ElementTree.tostring(filled, encoding="utf-8"), (f"mCurrentFocus=Window{{abc u0 {package}/.Activity}}").encode(),
                        ElementTree.tostring(filled, encoding="utf-8"), b"")
        phone = Android(fake, Control())
        app = cls(phone, {})
        app.address_post = Mock()
        app.comment_entry = Mock(return_value=((100, 200), "示例"))
        flow = workflows.load(Path(__file__).resolve().parents[1] /
                              f"examples/publish/{platform}-{operation}.yaml")
        flow["steps"].append({"id": "next", "action": "other"})
        rest = Mock(return_value={})
        permit = Permit(str(uuid4()), f"{platform}.{operation}", args) if authorized else None
        result = runtime.execute(self.root, snapshot={"flow": flow}, permit=permit,
                                 control=phone.control,
                                 build_actions=lambda _: {**app.registry(), "other": Action(rest)})
        rest.assert_called_once()
        with open_store(self.root) as store:
            snapshot, steps = store.load(result["run_id"])
            self.assertNotIn(text, str(snapshot))
            self.assertNotIn(text, str(steps))
        return result, fake, package

    def test_both_platforms_comment_and_reply_use_one_write(self):
        for platform in ("xhs", "douyin"):
            for op in ("comment", "reply"):
                with self.subTest(platform=platform, operation=op):
                    result, fake, package = self.exercise(platform, op)
                    self.assertEqual(result["status"], "completed")
                    self.assertEqual(len(fake.calls), 7)
                    self.assertEqual(fake.calls[2][:2], ("shell", "-T"))
                    self.assertNotIn("-e local", fake.calls[2][-1])
                    self.assertEqual(fake.inputs[2].decode().splitlines()[1:], [package, "骑行，真好！ ESP32"])
                    self.assertEqual(fake.calls[-1], ("shell", "input tap 850 1100"))

    def test_missing_consent_or_helper_causes_no_phone_traffic(self):
        result, fake, _ = self.exercise("xhs", "comment", authorized=False)
        self.assertEqual(result["errors"], {"not_authorized": 1})
        self.assertFalse(fake.calls)
        self.jar.unlink()
        result, fake, _ = self.exercise("douyin", "reply")
        self.assertEqual(result["errors"], {"InputHelperUnavailable": 1})
        self.assertFalse(fake.calls)

    def test_write_failure_or_changed_text_skips_submission_and_allows_other_work(self):
        for error, options in (("CommandTimeout", {"ack": CommandTimeout()}),
                               ("EditorUnavailable", {"ack": b"FAILURES!!!"}),
                               ("TargetUnavailable", {"changed": True})):
            result, fake, _ = self.exercise("xhs", "reply", **options)
            self.assertEqual(result["errors"], {error: 1})
            self.assertEqual(sum(bool(s) for s in fake.inputs), 1)
            self.assertNotIn(("shell", "input tap 850 1100"), fake.calls)
