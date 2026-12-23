"""Narrow WeChat permissions and synthetic UI tests, independent of Android."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, call, patch
from uuid import uuid4

from phoneflow import entry, runtime, workflows
from phoneflow.adapters.wechat import ProfileUnavailable, registry
from phoneflow.adapters.wechat_compose import AttachmentUnavailable, MemberUnavailable, member_point
from phoneflow.adapters.wechat_dialog import Handset
from phoneflow.adapters.wechat_views import Candidate
from phoneflow.device.commands import CommandTimeout
from phoneflow.device.text_input import DraftInUse
from phoneflow.publishing import Permit, TargetUnavailable
from phoneflow.storage import open_store
if __package__:
    from .test_wechat_dialog import chat, node, tree
else:
    from test_wechat_dialog import chat, node, tree


def picker(*names):
    screen = tree()
    node(screen[0], "选择提醒的人", 70)
    node(screen[0], "所有人", 300)
    for index, name in enumerate(names):
        node(screen[0], name, 450 + index * 100)
    return screen


class ComposeTests(unittest.TestCase):
    def setUp(self):
        self.work = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.phone = Mock()
        self.phone.focused_component.return_value=(b"0",b"com.tencent.mm.ui.transmit.SelectConversationUI")
        self.actions = registry(self.phone, {"allowed_recipients": ["测试组"]})
        self.args = dict(account="main", target="测试组", kind="group", text="合成样例", member="小王")
        self.search = self.enterContext(patch.object(Handset, "search", return_value=(
            [Candidate("group", "测试组", (123, 456))], set())))
        self.enterContext(patch("phoneflow.device.text_input.helper_input", return_value=b"code\n"))
        self.id = str(uuid4())

    def execute(self, action, **changes):
        return self.actions["wechat." + action].execute(None, **{**self.args, **changes})

    def workflow(self, action, permission=None, prior=None, **changes):
        flow = workflows.load(entry.EXAMPLES / "publish" / ("wechat-" + action.replace("_", "-") + ".yaml"))
        permit = Permit(self.id, "wechat." + (permission or action), {**self.args, **changes})
        return runtime.execute(self.work, snapshot={"flow": flow}, build_actions=lambda _: self.actions,
                               mode="test", permit=permit, run_id=prior)

    def test_draft_is_not_submission_and_cannot_be_reused(self):
        self.phone.layout.side_effect = [chat(), picker("小王")]
        result = self.workflow("draft")
        self.assertEqual((result["drafted"], result["status"]), (1, "completed"))
        self.assertNotIn("submitted", result)
        self.assertEqual(self.phone.tap.call_args_list, [call(123, 456), call(190, 2102), call(190, 482)])
        self.phone.text.assert_called_once_with("@")
        self.phone.write_editor.assert_called_once()
        self.assertNotIn("合成样例", str(result))
        with open_store(self.work) as store:
            snapshot, steps = store.load(result["run_id"])
            self.assertNotIn("合成样例", json.dumps(snapshot, ensure_ascii=False))
            self.assertNotIn("小王", str(steps))
        self.assertEqual(self.workflow("draft")["errors"], {"request_used": 1})
        self.assertEqual(self.workflow("send_draft")["errors"], {"request_used": 1})
        self.assertEqual(self.search.call_count, 1)

    def test_missing_member_partial_without_any_submit(self):
        self.phone.layout.side_effect = [chat(), picker("小王", "小王")]
        result = self.workflow("draft")
        self.assertEqual((result["status"], result["errors"]), ("partial", {"MemberUnavailable": 1}))
        self.assertNotIn("drafted", result)
        self.assertNotIn("submitted", result)
        self.assertEqual(self.phone.tap.call_args_list, [call(123, 456), call(190, 2102)])
        self.assertEqual(self.workflow("draft", prior=result["run_id"])["errors"], result["errors"])
        self.phone.write_editor.assert_called_once()

    def test_no_downgrade_to_all_or_wrong_person(self):
        for value in ("所有人", "@所有人", "全体成员", "＠全员", "  ", "小王"):
            with self.assertRaises(MemberUnavailable):
                member_point(picker("小张"), value)
        for change in ({"target": "其他目标"}, {"kind": "contact"}, {"kind": "any"}, {"member": "全体成员"}):
            with self.assertRaises(TargetUnavailable):
                self.execute("draft", **change)
        with self.assertRaises(ProfileUnavailable):
            self.execute("draft", account="other")
        self.search.assert_not_called()
        self.phone.tap.assert_not_called()

    def test_no_overwrite_or_implicit_send(self):
        page = chat()
        page[0][-1].set("text", "已有草稿")
        self.phone.layout.return_value = page
        with self.assertRaises(DraftInUse):
            self.execute("draft")
        with self.assertRaises(TargetUnavailable):
            self.execute("send_draft")
        self.phone.write_editor.assert_not_called()
        self.assertEqual(self.phone.tap.call_args_list, [call(123, 456)] * 2)
        self.assertEqual(self.workflow("send_draft", permission="draft")["errors"], {"not_authorized": 1})
        with self.assertRaises(TypeError):
            self.execute("draft", send=True)

    def test_exact_draft_and_member_only_single_commit_after_reservation(self):
        page = chat()
        field = page[0][-1]
        node(page[0], "发送", 650, x=920)
        node(page[0], "发送", 2070, x=920)
        self.phone.layout.return_value = page
        for text in ("合成样例", "合成样例@小王", "合成样例@小张\u2005"):
            field.set("text", text)
            with self.assertRaises(TargetUnavailable):
                self.execute("send_draft")
        field.set("text", "合成样例@小王\u2005")
        r = self.workflow("send_draft")
        self.assertEqual(r["submitted"], 1)
        self.assertEqual(self.workflow("send_draft", prior=r["run_id"]), r)
        self.assertEqual(self.phone.tap.call_args_list.count(call(1010, 2102)), 1)
        self.phone.write_editor.assert_not_called()

    def test_contact_draft_without_mention(self):
        self.search.return_value = ([Candidate("contact", "测试组", (12, 34))], set())
        self.phone.layout.return_value = chat("测试组")
        self.execute("draft", kind="contact", member="")()
        self.phone.text.assert_not_called()
        self.phone.write_editor.assert_called_once()
        self.assertEqual(self.phone.tap.call_count, 2)

    def test_ambiguous_group_never_enters_editor(self):
        self.search.return_value = ([Candidate("group", "测试组", (1, 2))] * 2, set())
        with self.assertRaises(TargetUnavailable):
            self.execute("draft")
        self.phone.tap.assert_not_called()

    def test_attachments_use_only_content_stream_and_exact_type(self):
        for action, mime, collection in (("share_image", "image/png", "images/media"),
                                         ("share_file", "application/pdf", "file")):
            self.phone.reset_mock()
            self.phone.shell.return_value = f"Row: 0 _id=8, mime_type={mime}, _size=256\n".encode()
            uri = "content://media/external/" + collection + "/8"
            with patch("phoneflow.adapters.wechat.share_picker", side_effect=[(1, 2), (3, 4),(3,4)]):
                button = self.actions["wechat." + action].execute(
                    None, account="main", target="测试组", uri=uri, mime=mime)
                args = self.phone.start.call_args.args
                self.assertIn("android.intent.extra.STREAM", args)
                self.assertIn("--grant-read-uri-permission", args)
                self.assertNotIn("android.intent.extra.TEXT", args)
                self.assertEqual(args.count(uri), 1)
                self.phone.tap.assert_called_once_with(1, 2)
                button()
                self.phone.tap.assert_called_with(3, 4)

    def test_invalid_or_missing_attachment_never_falls_back_to_text(self):
        self.phone.shell.return_value = b"Row: 0 _id=8, mime_type=image/png, _size=0"
        for uri in ("file:///x", "content://example/8", "content://media/external/file/8?x",
                    "content://media/external/file/8", "content://media/external/file/9"):
            with self.assertRaises(AttachmentUnavailable):
                self.actions["wechat.share_image"].execute(None, account="main", target="测试组",
                                                            uri=uri, mime="image/png")
        self.phone.start.assert_not_called()
        self.phone.tap.assert_not_called()

    def test_interrupted_attachment_is_never_replayed(self):
        self.args = dict(account="main", target="测试组", uri="content://media/external/file/8",
                         mime="application/pdf")
        self.phone.shell.return_value = b"Row: 0 _id=8, mime_type=application/pdf, _size=10"
        self.phone.tap.side_effect = [None, CommandTimeout()]
        with patch("phoneflow.adapters.wechat.share_picker", side_effect=[(1, 2), (3, 4),(3,4)]):
            result = self.workflow("share_file")
            self.assertEqual(result["unknown"], 1)
            self.assertEqual(self.workflow("share_file", prior=result["run_id"])["unknown"], 1)
            self.assertEqual(self.phone.tap.call_count, 2)
            self.assertEqual(self.workflow("share_file")["errors"], {"request_used": 1})
