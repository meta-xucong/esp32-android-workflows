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

    def test_unknown_visible_block_breaks_root_and_never_links_orphan_chain(self):
        unknown='<node><node text="未知的新布局"/></node>'
        panel=tree(entry("甲","根评论"), unknown, entry("乙","同意",True),
                   entry("丙","回复 乙：可以",True), FOLD)
        rows,folds=discussion(panel,"p")
        self.assertEqual(len(rows),3)
        for row in rows[1:]:
            self.assertIsNone(row["thread_ref"]);self.assertIsNone(row["parent_id"])
        self.assertEqual(folds,[])

    def test_duplicate_root_or_ambiguous_footer_not_a_fold_parent(self):
        rows,folds=discussion(tree(entry("甲","相同"),entry("甲","相同"),FOLD),"p")
        self.assertEqual(folds,[])
        bad=entry("乙","正文 回复")
        self.assertEqual(discussion(tree(entry("甲","正常"),bad,FOLD),"p")[1],[])

    def test_nested_recycler_owners_do_not_duplicate_or_attach_orphan(self):
        inner='<node><node class="RecyclerView">'+entry("乙","孤立回复",True)+'</node></node>'
        panel=tree(entry("甲","根评论"),inner,FOLD)
        rows,folds=discussion(panel,"p")
        self.assertEqual(len(rows),2)
        self.assertEqual(rows[1]["depth"],1)
        self.assertIsNone(rows[1]["thread_ref"]);self.assertIsNone(rows[1]["parent_id"])
        self.assertEqual(folds,[])

    def test_orphan_public_reply_never_prepares_editor(self):
        from phoneflow.adapters.composer import Composer
        from phoneflow.publishing import TargetUnavailable
        target={"platform":"xhs","ref":"p"}
        c=Composer(Mock(),"xhs","com.xingin.xhs",None)
        c.prepare=Mock()
        for row in ({"id":"r","text":"body","depth":1,"thread_ref":None},
                    {"id":"r","text":"body","depth":0,"thread_ref":None},
                    {"id":"r","text":"body","post_ref":"other"},
                    {"id":"r","text":"body","read_scope":"visible_top_level"}):
            with self.subTest(row=row), self.assertRaises(TargetUnavailable):
                c.reply(None,target=target,text="test",comment_ref=row)
        c.prepare.assert_not_called()

    def test_same_short_reply_in_two_threads_is_not_lost(self):
        rows, _ = discussion(tree(entry("甲", "一"), entry("丙", "是", True),
                                  entry("乙", "二"), entry("丙", "是", True)), "p")
        self.assertNotEqual(rows[1]["id"], rows[3]["id"])
