"""Actual existing publisher and global Fence exercised on simulated native chats only."""
import json,tempfile,unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch
from phoneflow import ownership,social_media_reply as media,social_private_once as once,social_followup_receipts as child,social_followup_dispatch as publisher
from phoneflow.adapters import social_identity as native
from phoneflow.publishing import Permit,TargetUnavailable
from test_social_scenario_stress import Handset,BIND
from test_m73_child_receipts import POLICY

class Crash(BaseException):pass
class ChildDispatchTests(unittest.TestCase):
    def fixture(self,root,platform,stack):
        h=Handset(platform);h.reset_round('held-video','text');h.awake=True;h.locked=False;h.page='chat'
        h.rows[-1]={'actor':'customer','kind':'direct','text':'视频附件'}
        proof,tree=native.contact_from_chat(h,platform,h.name,h.account,expected=h.contact)
        item=once.save_contact(root,platform,'lab',BIND,proof,authorized=True,test=True)
        old_rows,_=media.observed_rows(tree,h.name,native.SPECS[platform]);old=json.dumps(media.signature(old_rows),ensure_ascii=False,separators=(',',':'))
        h.rows.append({'actor':'customer','kind':'text','text':'你好 今天还好吗'})
        proof,tree=native.contact_from_chat(h,platform,h.name,h.account,expected=h.contact)
        rows,_=media.observed_rows(tree,h.name,native.SPECS[platform]);snap=media.signature(rows);src=json.dumps(snap,ensure_ascii=False,separators=(',',':'))
        selected=media.Selected(h.name,snap,len(snap)-1,'text','你好 今天还好吗')
        media.remember_unread(root,item.scope,1,identity_verified=True)
        text='挺好的 ESP32芯片测试';media.mark(root,item.scope,'media_review',old,json.dumps({'types':['video_attachment'],'followup_pending':False,'followup_source':src,'followup_draft':text}))
        stack.enter_context(patch.object(ownership,'authority_path',return_value=root/'fence.sqlite3'))
        stack.enter_context(patch('phoneflow.device.text_input.prepare_text',side_effect=lambda ph,pkg,text,**kw:lambda:h.write(text)))
        row=child.prepare_record(root,item.scope,parent_source=old,source=src,reply_text=text,consent_epoch=item.epoch,binding_revision=item.revision,policy_digest=POLICY)
        grant=Permit(row['request_id'],platform+'.media_reply',{'recipient':h.name,'conversation_ref':h.contact,'account':h.account,'source':src,'text':text},scope=ownership.enroll(root,BIND))
        def authority():
            if not once.still_allowed(root,item):raise TargetUnavailable
            return item.epoch,item.revision,POLICY
        identity=lambda t:proof.resolver(h,t)
        go=lambda expected=row:publisher.dispatch(root,item.scope,h,BIND,selected,grant,expected,verify_identity=identity,check_authority=authority)
        reconcile=lambda expected:publisher.reconcile(root,item.scope,h,BIND,grant,expected,verify_identity=identity,check_read_access=lambda:once.still_allowed(root,item))
        return h,item,row,grant,go,reconcile,old
    def test_both_platforms_new_independent_text_one_simulated_outgoing_old_attachment_remains(self):
        for platform in ('douyin','xhs'):
            with self.subTest(platform=platform),tempfile.TemporaryDirectory() as d,ExitStack() as stack:
                root=Path(d);h,item,row,grant,go,reconcile,old=self.fixture(root,platform,stack)
                done=go();self.assertEqual(done['state'],'confirmed');self.assertEqual(h.sent,[row['reply_text']]);self.assertEqual(h.opens,0)
                parent=media.get_pending(root,item.scope);self.assertEqual(parent['source'],old);self.assertEqual(parent['status'],'media_review')
                self.assertEqual(json.loads(parent['evidence'])['types'],['video_attachment'])
                self.assertEqual(child.get(root,row['request_id']),done);self.assertFalse(ownership.Fence(root,BIND,grant).available())
                with self.assertRaises(TargetUnavailable):go()
                self.assertEqual(h.sent,[row['reply_text']])
    def test_both_platforms_crash_before_and_after_click_no_replay_and_exact_readback_only(self):
        for platform in ('douyin','xhs'):
            for after in (False,True):
                with self.subTest(platform=platform,after=after),tempfile.TemporaryDirectory() as d,ExitStack() as stack:
                    root=Path(d);h,item,row,grant,go,reconcile,old=self.fixture(root,platform,stack);tap=h.tap
                    def crash(x,y):
                        if h.draft and x>950 and y>2500:
                            if after:tap(x,y)
                            raise Crash()
                        return tap(x,y)
                    h.tap=crash
                    with self.assertRaises(Crash):go()
                    unresolved=child.active(root,item.scope);self.assertEqual(unresolved['state'],'submitting');self.assertFalse(ownership.Fence(root,BIND,grant).available())
                    self.assertEqual(len(h.sent),int(after));h.tap=tap
                    with self.assertRaises(TargetUnavailable):go(row)
                    if after:self.assertEqual(reconcile(unresolved)['state'],'confirmed')
                    else:
                        # An older identical outgoing bubble cannot settle the new source.
                        h.rows.insert(0,{'actor':'operator','kind':'text','text':row['reply_text']})
                        with self.assertRaises(TargetUnavailable):reconcile(unresolved)
                        self.assertEqual(child.active(root,item.scope),unresolved)
                    self.assertEqual(len(h.sent),int(after));self.assertEqual(media.get_pending(root,item.scope)['source'],old)
    def test_policy_or_authorization_withdrawn_before_native_editor(self):
        with tempfile.TemporaryDirectory() as d,ExitStack() as stack:
            root=Path(d);h,item,row,grant,go,_,old=self.fixture(root,'douyin',stack)
            once.set_hold(root,item.platform,BIND,item.account,item.contact,True)
            with self.assertRaises(TargetUnavailable):go()
            self.assertEqual(h.sent,[]);self.assertEqual(h.draft,'');self.assertEqual(media.get_pending(root,item.scope)['source'],old)
            self.assertTrue(ownership.Fence(root,BIND,grant).available())
if __name__=='__main__':unittest.main()
