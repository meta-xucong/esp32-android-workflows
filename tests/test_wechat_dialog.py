"""M13 desktop examples and synthetic Android UI trees. No ADB connection."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, call, patch
from xml.etree import ElementTree as ET

from phoneflow import archive, entry, summary, tasks
from phoneflow.adapters.wechat import registry
from phoneflow.adapters.wechat_dialog import Handset, prepend, select
from phoneflow.adapters.wechat_views import PACKAGE, Candidate, message_page, search_results
from phoneflow.catalog import presets_for
from phoneflow.device.android import LayoutUnavailable
from phoneflow.runner import Context
from phoneflow.storage import open_store


def node(parent, text="", top=0, *, x=100, width=180, height=64, cls="TextView", desc="", package=PACKAGE):
    return ET.SubElement(parent, "node", {"text": text, "content-desc": desc, "package": package,
                         "bounds": f"[{x},{top}][{x+width},{top+height}]", "class": "android.widget." + cls})


def tree():
    root = ET.Element("hierarchy")
    node(root, x=0, width=1080, height=2200, cls="FrameLayout")
    return root


def results(name, *, second=False):
    root = tree()
    node(root[0], name, 80, cls="EditText")
    node(root[0], "联系人", 230)
    node(root[0], name, 330)
    node(root[0], "群聊", 490)
    node(root[0], name + "(5)", 600)
    if second:
        node(root[0], name + "（20）", 740)
    node(root[0], "聊天记录", 930)
    node(root[0], name, 1040)
    return root


def chat(title="测试组(5)"):
    root = tree()
    node(root[0], title, 70)
    messages = node(root[0], top=210, height=1750, width=1080, x=0, cls="ListView")
    row = node(messages, top=320, cls="RelativeLayout")
    node(row, "昨天 09:30", 330)
    node(row, desc="小王的头像", top=395, x=12, width=75)
    node(row, "小王", 396)
    node(row, "会议时间", 480)
    row = node(messages, top=580, cls="RelativeLayout")
    node(row, desc="我的头像", top=600, x=953, width=75)
    node(row, "知道了", 610, x=715)
    row = node(messages, top=765, cls="RelativeLayout")
    node(row, desc="小王的头像", top=789, x=12, width=75)
    node(row, desc="图片", top=815, cls="ImageView")
    node(root[0], top=2070, cls="EditText")
    return root


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def run_chat(self, preset="wechat_recent", **params):
        result = entry.launch(self.root, preset=preset, params={"target": "项目讨论组", **params})
        return result, json.loads(Path(result["path"]).read_text(encoding="utf8"))

    def test_recent_before_filter_across_two_pages(self):
        result, data = self.run_chat(keyword="交期", kind="group")
        self.assertEqual((result["messages_read"], result["messages_matched"]), (10, 3))
        self.assertEqual([m["position"] for m in data["messages"]], [3, 7, 10])
        self.assertNotIn("旧消息", str(data))
        self.assertNotIn("收到", str(data))
        brief = tasks.status(self.root, result["run_id"], brief=True)
        self.assertEqual(brief["messages_read"], 10)
        self.assertEqual(summary.compact(result)["path"], result["path"])
        for item in (brief, result):
            self.assertNotIn("交期", str(item))
            self.assertNotIn("小陈", str(item))
        with open_store(self.root) as store:
            _, saved = store.load(result["run_id"])
            self.assertNotIn("交期", str(saved))
        self.assertEqual(entry.launch(self.root, run_id=result["run_id"]), result)

    def test_filter_sender_and_keep_real_repetitions(self):
        result, data = self.run_chat(sender="小陈", keyword="交期")
        self.assertEqual(result["rows"], 2)
        result, data = self.run_chat()
        self.assertEqual([row["text"] for row in data["messages"]].count("收到"), 2)
        self.assertEqual([r["type"] for r in data["messages"] if r["text"] is None],
                         ["image", "voice", "file"])

    def test_bounded_reader_reports_shortfall_not_misses(self):
        result, data = self.run_chat(screens=1, keyword="未命中")
        self.assertEqual((result["messages_read"], result["unread"], result["rows"]), (5, 5, 0))
        self.assertEqual((data["state"], result["status"]), ("read", "partial"))
        result, _ = self.run_chat(limit=3, keyword="未命中")
        self.assertEqual((result["status"], result["rows"]), ("completed", 0))

    def test_group_contact_partial_and_missing(self):
        result, data = self.run_chat("wechat_search", target="同名")
        self.assertEqual((result["candidate_count"], result["opened"]), (2, 0))
        for name, state in (("同名小组", "ambiguous"), ("空白目标", "not_found"), ("演示目标", "ambiguous")):
            result, data = self.run_chat(target=name)
            self.assertEqual((result["opened"], data["state"]), (0, state))
            self.assertNotIn("messages", data)
        result, data = self.run_chat("wechat_open_chat", target="演示目标", kind="group")
        self.assertEqual((result["opened"], data["conversation"]["kind"]), (1, "group"))

    def test_bad_arguments_no_fallback(self):
        for params in ({"account": "other", "target": "项目讨论组"}, {"target": "项目讨论组", "limit": 0},
                       {"target": "x", "screens": 13}, {"target": ""}, {"kind": "typo", "target": "x"}):
            r = entry.launch(self.root, preset="wechat_recent", params=params)
            self.assertEqual((r["skipped"], r["path"]), (1, None))

    def test_demo_defaults_never_fill_real_target(self):
        config = self.root / "sample.toml"
        config.write_text("", encoding="utf8")
        for name in ("wechat_recent", "wechat_open_chat", "wechat_search"):
            self.assertEqual(entry.launch(self.root, preset=name)["status"], "completed")
            with patch("phoneflow.entry.live.execute") as live:
                entry.launch(self.root, preset=name, config=config, device="demo")
                params = live.call_args.kwargs["snapshot"]["flow"]["params"]
                self.assertEqual(params["target"], "")
                self.assertEqual(params["kind"], "any")

    def test_private_actions_are_only_for_explicit_cli_or_skill_requests(self):
        for channel in ("windows", "esp32", "fleet"):
            self.assertNotIn("wechat_recent", presets_for(channel))
        for channel in ("skill", "cli"):
            self.assertIn("wechat_recent", presets_for(channel))
            self.assertNotIn("wechat_send", presets_for(channel))

    def test_dialog_search_is_not_a_public_observation_or_console_result(self):
        from phoneflow.console.catalog import RequestError
        from phoneflow.console.service import Console
        from console_device import fixture_actions, fixture_phone
        app, actions = fixture_phone(self, self.root)
        actions.return_value = fixture_actions("cross_platform_review")
        public = entry.launch(self.root, preset="cross_platform_review", **app.access.binding("test"))
        private, _ = self.run_chat("wechat_search")
        console = Console(self.root)
        self.assertEqual([r["run_id"] for r in console.history()["runs"]], [public["run_id"]])
        with self.assertRaises(RequestError):
            console.detail(private["run_id"])
        with self.assertRaises(archive.NoObservations):
            archive.snapshot(self.root, private["run_id"])
        self.assertEqual(archive.latest(self.root), public["run_id"])

    def test_failed_target_skips_dependent_branch_only(self):
        flow = {"name": "demo", "version": 1, "steps": [
            {"id": "lookup", "action": "wechat.open_chat", "args": {"target": "missing", "account": "main"}},
            {"id": "dependent", "action": "android.back", "when": {"nonempty": "$lookup.opened"}},
            {"id": "other", "action": "android.home"}]}
        result = entry.launch(self.root, frozen={"flow": flow})
        self.assertEqual(result["conditional_skips"], 1)
        with open_store(self.root) as store:
            _, saved = store.load(result["run_id"])
        self.assertIn(("other", "-"), saved)
        self.assertNotIn(("dependent", "-"), saved)

    def test_loop_reports_are_distinct_and_only_collect_metadata(self):
        flow = {"name": "loop", "version": 1, "params": {"targets": [
            {"ref": "one", "name": "同名小组"}, {"ref": "two", "name": "项目讨论组"}]},
            "steps": [{"id": "read", "action": "wechat.recent", "foreach": "$params.targets",
                       "args": {"account": "main", "target": "$item.name"}}]}
        result = entry.launch(self.root, frozen={"flow": flow}, fixture=entry.EXAMPLES / "fixtures/wechat.json")
        self.assertEqual(result["skipped"], 0)
        with open_store(self.root) as store:
            _, saved = store.load(result["run_id"])
        reports = [saved["read", key].output["reports"][0] for key in ("one", "two")]
        self.assertEqual([r["opened"] for r in reports], [0, 1])
        self.assertEqual(len({r["path"] for r in reports}), 2)
        self.assertTrue(all(Path(r["path"]).is_file() for r in reports))
        self.assertNotIn("交期", str(reports))


class ScreenTests(unittest.TestCase):
    def test_unrelated_edit_field_is_never_cleared(self):
        page = tree()
        node(page[0], "原有备注", 85, cls="EditText")
        node(page[0], "清除", 85, x=850)
        phone = Mock()
        phone.layout.return_value = page
        with patch("phoneflow.device.text_input.helper_input", return_value=b"jar\n"):
            with self.assertRaises(LayoutUnavailable):
                Handset(phone, Mock()).search(None, "main", "demo")
        phone.tap.assert_not_called()
        phone.write_editor.assert_not_called()

    def test_sections_and_truncated_results(self):
        rows, hidden = search_results(results("demo"))
        self.assertEqual([(r.name, r.kind) for r in rows], [("demo", "contact"), ("demo", "group")])
        self.assertIsNone(select(rows, hidden, "demo", "any")[1])
        self.assertIsNone(select(rows, {"group"}, "demo", "group")[1])
        self.assertEqual(select(rows, {"group"}, "demo", "contact")[1].kind, "contact")
        self.assertEqual(select(rows, hidden, "dem", "group")[2], "not_found")

    def test_message_row_scoping_sender_clock_and_media(self):
        candidate = Candidate("group", "测试组")
        rows, _ = message_page(chat(), candidate)
        self.assertEqual([r["sender"] for r in rows], ["小王", "我", "小王"])
        self.assertEqual([r["time"] for r in rows], ["昨天 09:30", None, None])
        self.assertEqual([r["text"] for r in rows], ["会议时间", "知道了", None])
        self.assertEqual(rows[2]["type"], "image")
        with self.assertRaises(LayoutUnavailable):
            message_page(chat("另一个组(5)"), candidate)

    def test_group_sender_uses_outer_avatar_not_first_line_or_quoted_avatar(self):
        root=chat()
        listing=root[0][1]
        row=node(listing,top=1000,cls="RelativeLayout")
        node(row,desc="\u5c0f\u738b\u7684\u5934\u50cf",top=1010,x=12,width=75)
        node(row,desc="\u5c0f\u674e\u7684\u5934\u50cf",top=1040,x=250,width=75)
        node(row,"first line",top=1050)
        node(row,"second line",top=1100)
        rows,_=message_page(root,Candidate("group","\u6d4b\u8bd5\u7ec4"))
        self.assertEqual(rows[-1]["sender"],"\u5c0f\u738b")
        self.assertEqual(rows[-1]["text"],"first line\nsecond line")
        node(row,desc="other\u5934\u50cf",top=1110,x=960,width=75)
        rows,_=message_page(root,Candidate("group","\u6d4b\u8bd5\u7ec4"))
        self.assertIsNone(rows[-1]["sender"])

    def test_observed_pagination_never_guesses_continuity(self):
        from phoneflow.adapters.wechat_dialog import prepend_observed
        t=lambda value:{"sender":"a","type":"text","text":value}
        media={"sender":"a","type":"image","text":None}
        self.assertEqual(prepend_observed([media,t("a"),t("b")],[t("a"),t("b"),media]),[media,t("a"),t("b"),media])
        self.assertIsNone(prepend_observed([t("a"),media],[media,t("b")]))
        self.assertIsNone(prepend_observed([t("a"),t("b")],[t("c"),t("d")]))
        self.assertIsNone(prepend_observed([t("a"),t("b"),t("a"),t("b")],[t("a"),t("b"),t("a"),t("b"),t("c")]))

    def test_message_text_is_never_a_chat_header(self):
        wrong = chat("其他群(5)")
        node(wrong[0][1], "测试组", 235)
        with self.assertRaises(LayoutUnavailable):
            message_page(wrong, Candidate("group", "测试组"))

    def test_visible_timestamp_on_separate_row_is_not_counted_as_a_message(self):
        page = chat()
        listing = page[0][1]
        node(listing, "09:32", top=1080, x=470)
        row = node(listing, top=1300)
        node(row, desc="小王的头像", top=1300, x=12, width=75)
        node(row, "下次见", 1400)
        rows, _ = message_page(page, Candidate("group", "测试组"))
        self.assertEqual(len(rows), 4)
        self.assertEqual(rows[-1]["time"], "09:32")

    def test_later_unreadable_page_keeps_first_page(self):
        phone = Mock()
        phone.layout.side_effect = [chat(), LayoutUnavailable()]
        rows = Handset(phone, None).recent(Candidate("group", "测试组"), 10, 8)
        self.assertEqual(len(rows), 3)
        self.assertEqual(phone.swipe.call_count, 1)

    def test_exactly_one_tap_after_target_selection_no_extra_layout(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch("phoneflow.device.text_input.helper_input", return_value=b"jar\n"))
        for duplicate in (True, False):
            start = tree()
            node(start[0], desc="搜索", top=80, x=850)
            phone = Mock()
            phone.layout.side_effect = [start, results("测试组", second=duplicate), chat()]
            action = registry(phone, {})["wechat.recent"]
            result = action.execute(Context(folder, "-", 1, None), account="main", target="测试组",
                                    kind="group", limit=3)
            self.assertEqual(result["opened"], int(not duplicate))
            self.assertEqual(phone.layout.call_count, 2 if duplicate else 3)
            self.assertEqual(phone.tap.call_args_list, [call(940, 112)] + ([] if duplicate else [call(190, 632)]))
            phone.swipe.assert_not_called()

    def test_no_progress_stops_and_overlap_is_not_global_dedup(self):
        self.assertEqual(prepend(["a", "b", "b"], ["b", "b", "c"]), ["a", "b", "b", "c"])
        phone = Mock()
        phone.layout.return_value = chat()
        rows = Handset(phone, None).recent(Candidate("group", "测试组"), 10, 8)
        self.assertEqual(len(rows), 3)
        self.assertEqual(phone.swipe.call_count, 1)
