"""Read-only discussions, explicit draft actions and one-shot reactions on synthetic UI."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch, call
from uuid import uuid4

from phoneflow import entry, runtime, workflows
from phoneflow.adapters import douyin_ui as ui
from phoneflow.adapters.douyin_live import Douyin, PACKAGE
from phoneflow.adapters.douyin_interactions import Interactions, address, reaction,verify_detail
from phoneflow.device.commands import Control, CommandTimeout
from phoneflow.publishing import Permit, TargetUnavailable
from test_douyin_strategy import screen


def block(name, text, nested=False):
    kind = "ViewGroup" if nested else "FrameLayout"
    left = 160 if nested else 40
    return (f'<node class="{kind}" resource-id="fkl" content-desc="评论">'
            f'<node resource-id="avatar" bounds="[{left},510][230,610]"/>'
            f'<node resource-id="title" text="{name}" content-desc="抖音号：demo001"/>'
            f'<node resource-id="content" text="{text}" bounds="[190,620][750,730]"/>'
            f'<node text="回复" clickable="true" bounds="[410,730][490,780]"/></node>')


FOLD = '<node resource-id="4qk" text="展开2条回复" clickable="false" bounds="[210,830][480,890]"/>'
ROOT = block("读者甲", "你好")
CHILD = block("读者乙", "回复 读者甲：收到", True)
TARGET = dict(platform="douyin", author_name="测试", title="公开作品", keyword="词", ref="sample", search_screens=1)


def detail(desc="未点赞，喜欢2.1万，按钮", title="公开作品"):
    return screen(f'<node resource-id="title" text="@测试" bounds="[100,950][300,1080]"/>'
                  f'<node resource-id="desc" text="{title}" bounds="[100,1200][700,1350]"/>'
                  f'<node package="{PACKAGE}" clickable="true" bounds="[820,400][960,520]" content-desc="{desc}"/>'
                  '<node clickable="true" bounds="[820,600][960,720]" content-desc="评论25，按钮"/>')


class DiscussionTests(unittest.TestCase):
    def test_nested_viewgroup_links_replies_without_reading_a_profile(self):
        entries, folds = ui.discussion(screen(ROOT + CHILD + FOLD), "sample")
        (root, name, _), (child, _, _) = entries
        self.assertEqual((child["thread_ref"], child["parent_id"], child["reply_to"]), (root["id"], root["id"], name))
        self.assertEqual(child["commenter_ref"], "demo001")
        self.assertEqual(folds, [(root["id"], (345, 860))])
        self.assertEqual(len(list(ui.comments(screen(ROOT + CHILD), "sample"))), 1)

    def test_never_tap_text_that_looks_like_a_fold_or_an_unaddressed_reply(self):
        entries, folds = ui.discussion(screen(block("读者甲", "展开2条回复")), "sample")
        self.assertFalse(folds)
        self.assertEqual(len(entries), 1)
        orphan, _ = ui.discussion(screen(CHILD), "sample")
        self.assertIsNone(orphan[0][0]["thread_ref"])
        self.assertIsNone(orphan[0][0]["parent_id"])

    def test_unknown_row_breaks_legacy_thread_and_fold(self):
        broken='<node class="android.widget.FrameLayout" content-desc="未知行"><node text="未确认"/></node>'
        entries, folds = ui.discussion(screen(ROOT + broken + CHILD + FOLD), "sample")
        self.assertEqual(len(entries),2)
        self.assertIsNone(entries[1][0]["thread_ref"])
        self.assertIsNone(entries[1][0]["parent_id"])
        self.assertEqual(folds,[])

    def test_duplicate_root_and_multi_comment_container_never_authorize_fold(self):
        rows,folds=ui.discussion(screen(ROOT+ROOT+FOLD),"sample")
        self.assertEqual(folds,[])
        wrapper='<node class="FrameLayout" content-desc="container">'+ROOT+block("另一个","正文")+'</node>'
        rows,folds=ui.discussion(screen(wrapper+FOLD),"sample")
        self.assertEqual(len(rows),2)
        self.assertEqual(folds,[])

    def test_only_dedicated_expanders_once_across_pages(self):
        phone = Mock(control=Control())
        app = Douyin(phone, {})
        phone.layout.side_effect = [screen(ROOT + FOLD), screen(ROOT + CHILD + FOLD), screen(CHILD)]
        rows = app.read_comments(TARGET, (910, 800), 2, 5)
        self.assertEqual(len(rows), 2)
        self.assertEqual([a.args for a in phone.tap.call_args_list], [(910, 800), (345, 860)])
        self.assertEqual(phone.control.metrics["thread_expansions"], 1)

    def test_identical_child_messages_under_separate_roots_are_distinct(self):
        rows, _ = ui.discussion(screen(ROOT + CHILD + block("读者甲", "再见") + CHILD), "sample")
        self.assertNotEqual(rows[1][0]["id"], rows[3][0]["id"])

    def test_exact_nested_reply_can_be_rediscovered(self):
        phone = Mock(control=Control())
        app = Douyin(phone, {})
        opened = screen(ROOT + CHILD)
        reply = ui.discussion(opened, "sample")[0][1][0]
        phone.layout.return_value = opened
        pair = Interactions(app, PACKAGE).find_reply(screen(ROOT + FOLD), "sample", reply)
        self.assertEqual(pair, ((450, 755), "读者乙"))
        phone.tap.assert_called_once_with(345, 860)
        with self.assertRaises(TargetUnavailable):
            Interactions(app, PACKAGE).find_reply(screen(ROOT + FOLD), "sample", {**reply, "thread_ref": "other"})
        phone.tap.assert_called_once()


class InteractionTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.phone = Mock(control=Control())
        self.app = Douyin(self.phone, {})
        self.app.address_post = Mock()
        self.app.pause_video = Mock()
        self.actions = self.app.registry()
        self.phone.layout.return_value = detail()

    def run_permit(self, operation, permit):
        path = entry.EXAMPLES / "publish" / ("douyin-" + operation.replace("_", "-") + ".yaml")
        return runtime.execute(self.root, snapshot={"flow": workflows.load(path)}, mode="test",
                               build_actions=lambda _: self.actions, permit=permit)

    def test_no_permission_no_effect_for_every_operation(self):
        for name in ("like", "favorite", "prepare_comment", "prepare_reply"):
            self.assertEqual(self.run_permit(name, None)["errors"], {"not_authorized": 1})
        self.app.address_post.assert_not_called()
        self.phone.tap.assert_not_called()

    def test_missing_ambiguous_or_selected_reactions_are_not_toggled(self):
        for desc in ("已点赞，喜欢2万，按钮", "未选中，收藏99，按钮", "喜欢1万", "赞", ""):
            with self.assertRaises(TargetUnavailable):
                reaction(detail(desc), PACKAGE, "like")
        duplicate = detail()
        duplicate.find("node").append(detail().find("node")[2])
        with self.assertRaises(TargetUnavailable):
            reaction(duplicate, PACKAGE, "like")
        with self.assertRaises(TargetUnavailable):
            reaction(detail("已选中，收藏5万，按钮"), PACKAGE, "favorite")
        self.assertEqual(reaction(detail("未选中，收藏5.6万，按钮"), PACKAGE, "favorite"), (890, 460))

    def test_known_and_unknown_dispatch_are_each_pressed_once(self):
        for name in ("like", "favorite"):
            self.phone.tap.reset_mock()
            self.phone.tap.side_effect = CommandTimeout if name == "favorite" else None
            self.phone.layout.return_value = detail("未选中，收藏12，按钮") if name == "favorite" else detail()
            grant = Permit(str(uuid4()), "douyin." + name, {"target": TARGET})
            first = self.run_permit(name, grant)
            self.assertEqual(first["unknown" if name == "favorite" else "submitted"], 1)
            self.assertEqual(self.run_permit(name, grant)["errors"], {"request_used": 1})
            self.phone.tap.assert_called_once_with(890, 460)

    def test_reaction_revalidates_post_and_state_at_dispatch(self):
        for changed in (detail(title="另一条"),detail("已点赞，喜欢2万，按钮")):
            self.phone.reset_mock();self.phone.layout.side_effect=[detail(),changed]
            dispatch=Interactions(self.app,PACKAGE).react(None,kind="like",target=TARGET)
            with self.assertRaises(TargetUnavailable):dispatch()
            self.phone.tap.assert_not_called()

    def test_collapsed_caption_verifies_full_author_and_text_before_reaction(self):
        expected="这是一段长度足够的完整公开作品标题以及唯一尾部"
        target={**TARGET,"title":expected}
        prefix=expected[:16]
        collapsed=detail(title=prefix+"... 展开")
        node=next(n for n in collapsed.iter("node") if ui.rid(n)=="desc")
        node.set("package",PACKAGE);node.set("clickable","true")
        def overlay(text):
            return screen(f'<node package="{PACKAGE}" resource-id="g6i" text="测试" bounds="[20,200][160,300]"/>'
                          f'<node package="{PACKAGE}" resource-id="g5k" text="{text}    10月06日" clickable="true" bounds="[20,400][800,500]"/>'
                          f'<node package="{PACKAGE}" text="相关推荐" bounds="[200,600][600,700]"/>')
        self.phone.layout.side_effect=[overlay(expected),collapsed]
        restored,panel=verify_detail(self.phone,PACKAGE,target,collapsed)
        self.assertIs(restored,collapsed)
        self.phone.tap.assert_called_once_with(400,1275)
        self.phone.key.assert_any_call("BACK")
        self.phone.tap.reset_mock();self.phone.key.reset_mock()
        self.phone.layout.side_effect=[overlay(prefix+"另一条不同作品"),collapsed]
        with self.assertRaises(TargetUnavailable):verify_detail(self.phone,PACKAGE,target,collapsed)
        self.phone.tap.assert_called_once_with(400,1275)  # only expand, never a reaction
        self.phone.key.assert_any_call("BACK")

    @patch("phoneflow.device.hid_control.controller",return_value=object())
    def test_pointer_avoids_hashtag_and_recovers_once_on_same_work(self,_controller):
        prefix="这是一段长度足够的公开标题 #标签"
        target={**TARGET,"title":prefix+" #示范"}
        collapsed=detail(title=prefix+" ... 展开")
        desc=next(n for n in collapsed.iter("node") if ui.rid(n)=="desc")
        desc.set("package",PACKAGE);desc.set("clickable","true")
        sheet=screen(f'<node package="{PACKAGE}" resource-id="glp" bounds="[0,600][1000,2000]">'
                     f'<node package="{PACKAGE}" resource-id="g5a" text="测试"/>'
                     f'<node package="{PACKAGE}" resource-id="g4d" text="{target["title"]}" clickable="true"/>'
                     f'<node package="{PACKAGE}" text="相关推荐"/></node>')
        def search(topic):
            return screen(f'<node package="{PACKAGE}" resource-id="et_search_kw" text="{topic}"/>'
                          f'<node package="{PACKAGE}" resource-id="b40" text="返回" '
                          'clickable="true" bounds="[48,123][120,195]"/>')
        self.phone.layout.side_effect=[sheet,collapsed]
        self.assertIs(verify_detail(self.phone,PACKAGE,target,collapsed)[0],collapsed)
        self.assertEqual(self.phone.tap.call_args_list,[call(653,1303),call(500,402)])
        self.phone.key.assert_not_called()
        self.phone.tap.reset_mock()
        self.phone.layout.side_effect=[search("#标签"),collapsed,sheet,collapsed]
        self.assertIs(verify_detail(self.phone,PACKAGE,target,collapsed)[0],collapsed)
        self.assertEqual(self.phone.tap.call_args_list,
                         [call(653,1303),call(84,159),call(150,1230),call(500,402)])
        for screens,n in (([search("#别的")],1),([search("#标签"),detail(title="新内容")],2),
                          ([search("#标签"),collapsed,search("#标签")],3)):
            self.phone.tap.reset_mock()
            self.phone.layout.side_effect=screens
            with self.assertRaises(TargetUnavailable):verify_detail(self.phone,PACKAGE,target,collapsed)
            self.assertEqual(self.phone.tap.call_count,n)

    def test_wrong_title_wrong_post_and_feed_are_never_replaced(self):
        self.phone.layout.return_value = detail(title="公开作品的另一条")
        with self.assertRaises(TargetUnavailable):
            self.actions["douyin.like"].execute(None, target=TARGET)
        with self.assertRaises(TargetUnavailable):
            self.actions["douyin.prepare_reply"].execute(None, target=TARGET, text="1",
                comment_ref={"id": "comment", "post_ref": "other", "text": "hello"})
        self.phone.tap.assert_not_called()
        rid = entry.launch(self.root, preset="douyin_interests")["run_id"]
        with self.assertRaises(TargetUnavailable):
            address(self.root, rid, "d-01")

    def test_address_from_report_respects_platform_and_comment_identity(self):
        rid = entry.launch(self.root, preset="cross_platform_feedback")["run_id"]
        args = address(self.root, rid, "d-01", "m1")
        self.assertEqual(args["target"]["author_name"], "演示骑手")
        self.assertEqual(args["comment_ref"]["commenter_name"], "演示车主")
        with self.assertRaises(TargetUnavailable):
            address(self.root, rid, "d-03", "m1")
        rid = entry.launch(self.root, preset="douyin_creator")["run_id"]
        self.assertEqual(address(self.root, rid, "d-01")["target"]["origin"], "creator")

    def test_preparation_returns_a_write_and_never_sends(self):
        for op in ("prepare_comment", "prepare_reply"):
            self.phone.reset_mock()
            panel = screen(ROOT + f'<node package="{PACKAGE}" class="EditText" clickable="true" '
                           'focused="false" bounds="[80,1720][910,1840]"/>')
            args = {"target": TARGET, "text": "1"}
            if op == "prepare_reply":
                args["comment_ref"] = ui.discussion(panel, "sample")[0][0][0]
            hint = "回复 @读者甲：" if op == "prepare_reply" else "说点什么"
            editor = screen(f'<node package="{PACKAGE}" class="EditText" focused="true" '
                            f'text="{hint}" bounds="[60,950][750,1040]"/>'
                            f'<node package="{PACKAGE}" class="Button" text="发送" enabled="false" '
                            'bounds="[800,960][990,1040]"/>')
            self.phone.layout.side_effect = [detail(), panel, editor]
            grant = Permit(str(uuid4()), "douyin." + op, args)
            result = self.run_permit(op, grant)
            self.assertEqual(result["drafted"], 1)
            self.assertNotIn("submitted", result)
            self.phone.text.assert_called_once_with("1")
            self.assertEqual(self.phone.tap.call_count, 2)
            self.assertNotIn((895, 1000), [a.args for a in self.phone.tap.call_args_list])
            self.assertEqual(self.run_permit(op, grant)["errors"], {"request_used": 1})
            self.phone.text.assert_called_once()
