import unittest
from unittest.mock import Mock
from xml.etree import ElementTree

from phoneflow.adapters.xhs_threads import discussion
from phoneflow.adapters.xhs_live import Xiaohongshu
from phoneflow.device.commands import Control


def entry(name, text, nested=False):
    left = 165 if nested else 0
    return f"""<node bounds="[{left},700][1216,900]">
    <node clickable="true" text="{name}" content-desc="小红书号：001"/>
    <node text="{text}"/><node text="昨天 上海 回复"/></node>"""


def tree(*rows):
    return ElementTree.fromstring('<hierarchy><node bounds="[0,0][1216,2688]">'
            '<node class="RecyclerView">' + "".join(rows) + '</node></node></hierarchy>')


FOLD = '<node><node text="展开 4 条回复" bounds="[279,1120][500,1200]"/></node>'


class ThreadTests(unittest.TestCase):
    def test_explicit_and_implicit_parent_are_distinct(self):
        panel = tree(entry("甲", "根评论"), entry("乙", "同意", True),
                     entry("丙", "回复 乙：可以", True), FOLD)
        rows, folds = discussion(panel, "post", "old")
        self.assertEqual(rows[2]["reply_to"], "乙")
        self.assertEqual(rows[1]["commenter_ref"], "001")
        self.assertEqual(rows[1]["parent_id"], rows[0]["id"])
        self.assertEqual(rows[2]["parent_id"], rows[1]["id"])
        self.assertEqual(rows[2]["thread_ref"], rows[0]["id"])
        self.assertEqual(folds, [(rows[0]["id"], (389, 1160))])

    def test_orphans_never_bind_to_unseen_parent_and_plain_reply_is_not_expand(self):
        panel = tree(entry("甲", "回复 乙：谢谢", True), '<node><node text="回复"/></node>')
        rows, folds = discussion(panel, "post")
        self.assertIsNone(rows[0]["parent_id"])
        self.assertIsNone(rows[0]["thread_ref"])
        self.assertEqual(folds, [])

    def test_expansion_cap_and_no_unintended_click(self):
        first = tree(entry("甲", "正文"), FOLD)
        second = tree(entry("甲", "正文"), entry("乙", "认同", True), FOLD, entry("丙", "另一条"), FOLD)
        for cap in (0, 1):
            phone = Mock(control=Control())
            phone.layout.side_effect = [first, second]
            app = Xiaohongshu(phone, {})
            rows = app.read_comments({"ref": "p"}, (400, 1900), 50, False, 1, cap)
            self.assertEqual(len(rows), 3 if cap else 1)
            self.assertEqual(phone.tap.call_count, cap + 1)
            if cap:
                phone.tap.assert_called_with(389, 1160)

    def test_same_short_reply_in_two_threads_is_not_lost(self):
        rows, _ = discussion(tree(entry("甲", "一"), entry("丙", "是", True),
                                  entry("乙", "二"), entry("丙", "是", True)), "p")
        self.assertNotEqual(rows[1]["id"], rows[3]["id"])
