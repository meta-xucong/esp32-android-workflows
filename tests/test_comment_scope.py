"""Scope stays distinct from bounded success and full collection."""
import unittest
from unittest.mock import Mock, patch
from phoneflow import local, quality, notes, repair
from phoneflow.comment_sampling import scan, stop_label
from phoneflow.device.commands import Control


class CommentScopeTests(unittest.TestCase):
    def setUp(self):
        self.post=dict(platform='douyin',ref='p',title='Synthetic public post',author_ref='a',read=True,comments_total=1)
        self.row=dict(platform='douyin',post_ref='p',id='r',text='Synthetic comment',read_scope='visible_top_level')

    def test_bounded_success_shows_scope_but_full_has_unverified_gap(self):
        for limit in (0,1,-1):
            post=dict(self.post,comment_limit=limit,comment_stop='visible')
            note=quality.notes({'items':[post],'rows':[self.row]})[0]
            self.assertEqual(note['comment_scope'],'visible_top_level')
            self.assertEqual(note['gaps'],['thread_layout_unverified'] if limit == -1 else [])
            self.assertIn('楼中楼未验证',stop_label(note,1))
            self.assertIn('楼中楼未验证',notes.render([note]))
            self.assertNotIn('已读到页面显示的数量',stop_label(note,1) if limit == -1 else '')

    def test_unsupported_only_gap_does_not_offer_redundant_repair(self):
        post=dict(self.post,comment_limit=-1,comment_scope='visible_top_level')
        self.assertEqual(quality.repairable_issues(quality.issues(post,1)),[])
        self.assertEqual(local.gap_targets(None,items=[post],rows=[self.row],platform='douyin',limit=1),{'items':[]})
        post.pop('author_ref')
        self.assertEqual(quality.repairable_issues(quality.issues(post,1)),['author_id_unavailable'])

    def test_repair_records_unsupported_without_new_device_run(self):
        post=dict(self.post,comment_limit=-1,comment_scope="visible_top_level")
        data={"items":[post],"rows":[self.row],"platforms":["douyin"]}
        saved={"data":data,"style":"notes"}
        store=Mock(); store.snapshot.return_value={"mode":"adb","device":"lab"}
        handle=Mock(); handle.__enter__=Mock(return_value=store); handle.__exit__=Mock(return_value=False)
        with patch("phoneflow.repair.open_store",return_value=handle), patch("phoneflow.repair.archive.snapshot",return_value=saved), patch("phoneflow.repair.archive.export",side_effect=lambda *a,**k:k["prepared"]), patch("phoneflow.repair.live.execute") as live:
            result=repair.start("synthetic","old",device="lab")
        live.assert_not_called()
        self.assertEqual(result["detail"][0]["decision"],"unsupported")
        self.assertEqual(result["repair"]["remaining_targets"],0)
        self.assertEqual(len(result["data"]["rows"]),1)

    def test_confirmed_nested_scope_does_not_repeat_unverified_fold_or_claim_all(self):
        app=Mock(phone=Mock(control=Control()))
        app.read_panel.side_effect=["root","expanded","expanded","expanded"]
        root=dict(self.row,depth=0,thread_ref="r")
        child=dict(self.row,id="nested",depth=1,thread_ref="r",read_scope="visible_compose_threads")
        post=dict(self.post,comment_limit=-1,comments_total=None)
        def parse(data,page):
            return ([root] if data=="root" else [root,child]), [("r",(3,4))]
        rows=scan(app,post,scroll=lambda:None,parse=parse)
        self.assertEqual(len(rows),2)
        self.assertEqual(app.phone.tap.call_count,1)
        self.assertEqual(post["comment_scope"],"visible_compose_threads")
        self.assertIn("未确认采全",stop_label(post,2))
        self.assertIn("thread_layout_unverified",quality.issues(post,2))

    def test_partial_scope_survives_checkpoint_and_supplement(self):
        app=Mock(phone=Mock(control=Control()))
        app.read_panel.return_value = None
        post=dict(self.post,comment_limit=-1)
        got=scan(app,post,scroll=lambda: None,parse=lambda *_: ([self.row],[]))
        self.assertEqual(got,[self.row]);self.assertEqual(post['comment_scope'],'visible_top_level')
        data={'items':[dict(self.post,comment_limit=-1)],'rows':[]}
        quality.merge_changes(data,[[dict(post,comments=got)]])
        quality.merge_changes(data,[[dict(self.post,comments=[dict(self.row,id='other',read_scope=None)])]])
        note=quality.notes(data)[0]
        self.assertIn('thread_layout_unverified',note['gaps'])
        self.assertEqual(note['comment_scope'],'visible_top_level')
        self.assertEqual(len(note['comments']),2)

if __name__ == '__main__':unittest.main()
