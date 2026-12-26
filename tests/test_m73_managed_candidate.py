"""Candidate-only managed integration, actual scheduler grant + child + fence fixture."""
import json,tempfile,unittest
from pathlib import Path
from contextlib import ExitStack
from unittest.mock import patch
from phoneflow import social_private_once as once,social_media_reply as media,social_followup_receipts as child
from phoneflow.assistant import scheduler
from phoneflow.adapters import social_identity as native
import test_m52_agent_dispatch as agent_tests
from test_m52_orchestrator import decision

class ManagedChildTests(unittest.TestCase):
    def case(self,root,stack,platform,independent,*,crash=False,max_sends=1):
        def hook(req,phone,items):
            if 'independent_latest' not in req['context']:return None
            self.assertIn('unverified',str(req['context']['conversation']))
            self.assertNotIn('video_attachment',str(req['context']['conversation']))
            return decision(req,('conversation.draft',{'text':'普通问候回复' if independent else '这段我还没核实', 'grounded':False,'auto_eligible':True,'independent_text':independent}))
        app,phone,items,calls,clock,sch,p,key=agent_tests.DispatchTests.fixture(self,root,stack,platform,hook=hook,max_sends=max_sends)
        h=phone.children[0];h.page='chat';h.rows[-1]={'actor':'customer','kind':'direct','text':'视频附件'}
        rows,_=media.observed_rows(h.layout(),h.name,native.SPECS[platform]);old=json.dumps(media.signature(rows),ensure_ascii=False,separators=(',',':'))
        media.remember_unread(root,items[0].scope,1,identity_verified=True);media.mark(root,items[0].scope,'media_review',old,json.dumps({'types':['video_attachment']}))
        h.rows.append({'actor':'customer','kind':'text','text':'你好 今天好吗' if independent else '这个可以吗'});h.page='inbox';h.unread=1
        if crash:h.fail_send=True
        return app,phone,items,clock,sch,p,old
    def test_real_scheduler_child_fence_candidate_two_platforms(self):
        for platform in ('douyin','xhs'):
            with self.subTest(platform=platform),tempfile.TemporaryDirectory() as d,ExitStack() as stack:
                root=Path(d);app,phone,items,clock,sch,p,old=self.case(root,stack,platform,True)
                result=sch.tick(lambda _:phone)
                self.assertEqual(phone.sends,1,result);self.assertEqual(sch.get(p['id'])['send_status'],{'submitted':1})
                held=media.get_pending(root,items[0].scope);self.assertEqual(held['status'],'media_review');self.assertEqual(held['source'],old)
                # Same red dot after confirmed child cannot reserve a second grant.
                phone.children[0].unread=1;clock[0]+=60;sch=scheduler.Scheduler(root,lambda:clock[0]);sch.tick(lambda _:phone)
                self.assertEqual(phone.sends,1);self.assertEqual(sch.get(p['id'])['send_status'],{'submitted':1})
    def test_local_audio_not_holding_ordinary_or_managed_phone_fence(self):
        from phoneflow import local_audio_review as audio
        from phoneflow.console import social_private
        from test_m75_local_audio import wav
        from test_social_scenario_stress import BIND
        from threading import Event
        import time
        for platform in ('douyin','xhs'):
            for managed in (False,True):
                with self.subTest(platform=platform,managed=managed),tempfile.TemporaryDirectory() as d,ExitStack() as stack:
                    root=Path(d);app,phone,items,clock,sch,p,old=self.case(root,stack,platform,True)
                    item=items[0];pending=media.get_pending(root,item.scope)
                    stack.enter_context(patch.object(social_private,'binding',return_value=BIND))
                    stack.enter_context(patch.object(audio,'runtime_root',return_value=Path('fixture')))
                    from phoneflow.device.queue import Foreground
                    stack.enter_context(patch.object(audio,'Foreground',side_effect=lambda identity:Foreground(identity,root/'.local'/'fixture-locks')))
                    entered=Event();release=Event()
                    def recognize(data,duration,aborted):entered.set();release.wait(5);return 'local uncertain speech'
                    stack.enter_context(patch.object(audio,'recognize',side_effect=recognize))
                    scope={'device':'lab','platform':platform,'account':item.account,'contact':item.contact}
                    job=audio.start(app,{**scope,'review_ref':audio.binding_ref(pending,item),'number':1,'confirmed':True,'audio':wav()})
                    try:
                        self.assertTrue(entered.wait(3))
                        if managed:sch.tick(lambda _:phone)
                        else:once.run(app,platform,'lab',send=True)
                        self.assertEqual(phone.sends,1)
                        self.assertEqual(media.get_pending(root,item.scope)['review_epoch'],pending['review_epoch'])
                        self.assertEqual(media.get_pending(root,item.scope)['source'],old)
                    finally:release.set()
                    end=time.monotonic()+5
                    while time.monotonic()<end:
                        result=audio.status(app,{**scope,'id':job['id']})
                        if result['state'] not in audio.ACTIVE:break
                        time.sleep(.02)
                    self.assertEqual(result['state'],'completed');self.assertEqual(result['result'],'local uncertain speech')
                    self.assertEqual(phone.sends,1)

    def test_two_independent_text_sends_same_old_attachment_with_clipped_history(self):
        for platform in ('douyin','xhs'):
            for managed in (False,True):
                with self.subTest(platform=platform,managed=managed),tempfile.TemporaryDirectory() as d,ExitStack() as stack:
                    root=Path(d);app,phone,items,clock,sch,p,old=self.case(root,stack,platform,True,max_sends=2)
                    if managed:sch.tick(lambda _:phone)
                    else:once.run(app,platform,'lab',send=True)
                    self.assertEqual(phone.sends,1)
                    held=media.get_pending(root,items[0].scope);anchor=json.loads(held['evidence'])['followup_source']
                    h=phone.children[0];h.rows=h.rows[-2:]+[{'actor':'customer','kind':'text','text':'后来又有一个独立问题'}];h.unread=1;h.page='inbox';phone.offset=0
                    if managed:clock[0]+=60;out=sch.tick(lambda _:phone)
                    else:out=once.run(app,platform,'lab',send=True)
                    self.assertEqual(phone.sends,2,out);parent=media.get_pending(root,items[0].scope)
                    self.assertEqual(parent['source'],old);self.assertEqual(parent['status'],'media_review')
                    self.assertEqual(json.loads(parent['evidence'])['followup_anchor'],anchor)
                    if managed:self.assertEqual(sch.get(p['id'])['send_status'],{'submitted':2})
                    h.unread=1
                    if managed:clock[0]+=60;sch.tick(lambda _:phone)
                    else:once.run(app,platform,'lab',send=True)
                    self.assertEqual(phone.sends,2)

    def test_actual_scheduler_restart_reconciles_child_without_second_output(self):
        for platform in ('douyin','xhs'):
            with self.subTest(platform=platform),tempfile.TemporaryDirectory() as d,ExitStack() as stack:
                root=Path(d);app,phone,items,clock,sch,p,old=self.case(root,stack,platform,True,crash=True)
                sch.tick(lambda _:phone);self.assertEqual(phone.sends,1);self.assertEqual(sch.get(p['id'])['send_status'],{'unknown':1})
                pending=child.active(root,items[0].scope);self.assertEqual(pending['state'],'unknown')
                clock[0]+=60;phone.offset=0;sch=scheduler.Scheduler(root,lambda:clock[0]);result=sch.tick(lambda _:phone)
                self.assertEqual(phone.sends,1,result);self.assertEqual(sch.get(p['id'])['send_status'],{'submitted':1})
                self.assertEqual(child.get(root,pending['request_id'])['state'],'confirmed')
                self.assertEqual(media.get_pending(root,items[0].scope)['source'],old)

    def test_explicit_ordinary_entry_independent_semantics_and_restart(self):
        for platform in ('douyin','xhs'):
            for independent in (True,False):
                with self.subTest(platform=platform,independent=independent),tempfile.TemporaryDirectory() as d,ExitStack() as stack:
                    root=Path(d);app,phone,items,clock,sch,p,old=self.case(root,stack,platform,independent,crash=independent)
                    outcome=once.run(app,platform,'lab',send=True)
                    self.assertEqual(phone.sends,int(independent),outcome)
                    self.assertEqual(sch.get(p['id'])['sent_attempts'],0)
                    if independent:
                        active=child.active(root,items[0].scope);self.assertEqual(active['state'],'unknown')
                        phone.offset=0;result=once.run(app,platform,'lab',send=True)
                        self.assertEqual(phone.sends,1,result);self.assertEqual(child.get(root,active['request_id'])['state'],'confirmed')
                    else:
                        self.assertIsNone(child.active(root,items[0].scope));self.assertFalse(json.loads(media.get_pending(root,items[0].scope)['evidence'])['followup_direct_preview']['auto_eligible'])
                    self.assertEqual(media.get_pending(root,items[0].scope)['source'],old)

    def test_later_text_can_only_draft_while_uncertain_child_sticky(self):
        for platform in ('douyin','xhs'):
            for dirty in (False,True):
                with self.subTest(platform=platform,dirty=dirty),tempfile.TemporaryDirectory() as d,ExitStack() as stack:
                    from test_m73_child_receipts import POLICY
                    root=Path(d);app,phone,items,clock,sch,p,old=self.case(root,stack,platform,True)
                    h=phone.children[0];item=items[0];h.page='chat'
                    rows,_=media.observed_rows(h.layout(),h.name,native.SPECS[platform]);src=json.dumps(media.signature(rows),ensure_ascii=False,separators=(',',':'))
                    pending=media.get_pending(root,item.scope);meta=json.loads(pending['evidence']);meta.update(followup_pending=False,followup_source=src,followup_anchor=old,followup_draft='prior draft');media.review_followup(root,item.scope,pending,meta)
                    row=child.prepare_record(root,item.scope,parent_source=old,source=src,reply_text='prior draft',consent_epoch=item.epoch,binding_revision=item.revision,policy_digest=POLICY)
                    row=child.record_submitting(root,row,consent_epoch=item.epoch,binding_revision=item.revision,policy_digest=POLICY);row=child.record_outcome(root,row,'unknown')
                    h.rows.append({'actor':'customer','kind':'text','text':'再一个独立的新问题'});h.page='inbox';h.unread=1
                    if dirty:h.draft='人工正在输入'
                    result=once.run(app,platform,'lab',send=True)
                    self.assertEqual(phone.sends,0,result);self.assertEqual(child.active(root,item.scope),row)
                    note=child.queued_note(root,row['request_id']);self.assertIsNotNone(note)
                    if dirty:self.assertEqual(h.draft,'人工正在输入');self.assertEqual(note['pending'],1);self.assertIsNone(note['draft'])
                    else:self.assertEqual(result['results'][0]['status'],'drafted');self.assertEqual(note['pending'],0);self.assertTrue(note['draft'])
                    self.assertEqual(media.get_pending(root,item.scope)['source'],old)

    def test_dependency_on_old_video_can_draft_but_never_grant(self):
        for platform in ('douyin','xhs'):
            with self.subTest(platform=platform),tempfile.TemporaryDirectory() as d,ExitStack() as stack:
                root=Path(d);app,phone,items,clock,sch,p,old=self.case(root,stack,platform,False)
                sch.tick(lambda _:phone);self.assertEqual(phone.sends,0);self.assertEqual(sch.get(p['id'])['sent_attempts'],0)
                held=media.get_pending(root,items[0].scope);data=json.loads(held['evidence']);self.assertEqual(held['source'],old)
                self.assertFalse(data['followup_agent_preview']['auto_eligible']);self.assertIn('还没核实',data['followup_draft'])
if __name__=='__main__':unittest.main()
