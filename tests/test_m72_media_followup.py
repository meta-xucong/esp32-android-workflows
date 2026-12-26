"""Media hold must not swallow a later independently observed text."""
import json,tempfile,unittest
from contextlib import ExitStack,nullcontext
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock,patch
from phoneflow import social_private_once as once,social_media_reply as media,live
from phoneflow.adapters import social_identity as native
from phoneflow.assistant import model,records
from test_social_scenario_stress import Handset,BIND

class HeldMediaFollowupTests(unittest.TestCase):
    def test_new_text_after_attachment_is_not_blocked_in_actual_batch_entry(self):
        for platform in ('douyin','xhs'):
            with self.subTest(platform=platform),tempfile.TemporaryDirectory() as td,ExitStack() as stack:
                stack.enter_context(patch.object(once,'FOLLOWUP_DIRECT_DISPATCH',False));stack.enter_context(patch.object(once,'FOLLOWUP_MANAGED_DISPATCH',False))
                work=Path(td);ph=Handset(platform);ph.reset_round('old','text');ph.awake=True;ph.locked=False
                ph.rows[-1]={'actor':'customer','kind':'direct','text':'文件消息：unreadable.pdf'}
                proof=native.ContactProof(platform,ph.account,ph.contact,ph.name,(b'0',b'chat'))
                item=once.save_contact(work,platform,'lab',BIND,proof,authorized=True,test=True)
                ph.page='chat';rows,_=media.observed_rows(ph.layout(),ph.name,native.SPECS[platform]);source=json.dumps(media.signature(rows),ensure_ascii=False,separators=(',',':'))
                media.remember_unread(work,item.scope,1,identity_verified=True)
                media.mark(work,item.scope,'media_review',source,json.dumps({'reason':'unverified_content','types':['file']}))
                ph.page='inbox';ph.rows.append({'actor':'customer','kind':'text','text':'早上好 今天忙吗'});ph.unread=1
                app=SimpleNamespace(work=work,access=Mock());app.access.binding.return_value={'config':'fake'}
                records.preferences(work,'save-profile',{'name':'offline persona','revision':0,'style':'short','use_by_default':True})
                cfg=model.Settings('local://harness','fixture',provider='harness',allow_private=True)
                provider=Mock();provider.complete.return_value={'items':[{'number':1,'text':'早上好 今天还行'}]}
                stack.enter_context(patch.object(once,'session',return_value=nullcontext((ph,BIND,Mock()))))
                stack.enter_context(patch.object(live,'binding',return_value=({'device':{},'_binding':BIND},'fake',None)))
                stack.enter_context(patch.object(model,'load_settings',return_value=cfg));stack.enter_context(patch.object(model,'create_provider',return_value=provider))
                result=once.run(app,platform,'lab',send=True)
                self.assertEqual([r['status'] for r in result['results']],['drafted'])
                self.assertEqual(result['remaining_review'],1)
                self.assertEqual(result['results'][0]['text'],'早上好 今天还行 '+once.TEST_MARKER)
                pending=media.get_pending(work,item.scope)
                self.assertEqual(pending['status'],'media_review');self.assertEqual(pending['source'],source)
                self.assertEqual(json.loads(pending['evidence'])['types'],['file']);self.assertEqual(ph.sent,[])
                self.assertEqual(ph.page,'inbox');self.assertEqual(provider.complete.call_count,1)
                self.assertNotIn('unreadable.pdf',str(provider.complete.call_args.args[0]))
                self.assertIn('早上好 今天忙吗',str(provider.complete.call_args.args[0]))
                self.assertEqual(json.loads(pending['evidence'])['followup_draft'],result['results'][0]['text'])
                self.assertFalse(json.loads(pending['evidence'])['followup_pending'])
                # Stale badge and old-only rounds don't run the model again.
                ph.unread=1
                stale=once.run(app,platform,'lab',send=True)
                self.assertEqual(stale['remaining_review'],1);self.assertEqual(provider.complete.call_count,1)
                # Failure after opening clears the badge. The separate durable
                # follow-up marker survives, and a later call can retry the draft.
                ph.rows.append({'actor':'customer','kind':'text','text':'晚点有空吗'});ph.unread=1
                provider.complete.side_effect=model.ModelTimeout()
                failed=once.run(app,platform,'lab',send=True)
                self.assertEqual(failed['status'],'partial');self.assertEqual(ph.unread,0)
                held=media.get_pending(work,item.scope);self.assertEqual(held['status'],'media_review')
                self.assertTrue(json.loads(held['evidence'])['followup_pending'])
                provider.complete.side_effect=None
                resumed=once.run(app,platform,'lab',send=True)
                self.assertEqual(resumed['results'][0]['status'],'drafted');self.assertEqual(resumed['remaining_review'],1)
                self.assertEqual(ph.sent,[]);self.assertEqual(ph.page,'inbox')
                # The AI-directed entry uses the real commander decision protocol,
                # never a publication tool or automatic eligibility.
                from test_m52_orchestrator import decision
                ph.rows=ph.rows[:2]+[{'actor':'customer','kind':'text','text':'新的普通问候'}];ph.unread=1
                media.mark(work,item.scope,'media_review',source,json.dumps({'reason':'unverified_content','types':['file']}))
                def propose(req,deadline):
                    self.assertEqual(req['phase'],'agent')
                    self.assertNotIn('unreadable.pdf',str(req))
                    self.assertIn('新的普通问候',str(req))
                    self.assertNotIn('automatic_reply_policy',req['context'])
                    return decision(req,('conversation.draft',{'text':'你好','grounded':False}))
                provider.complete.side_effect=propose
                agent=once.run(app,platform,'lab',send=False,agent_draft=True)
                self.assertEqual(agent['results'][0]['status'],'drafted');self.assertEqual(agent['remaining_review'],1)
                self.assertEqual(agent['results'][0]['model_calls'],1);self.assertEqual(ph.sent,[])
                # A new message or human composer while the model thinks
                # cannot publish, overwrite or persist the stale proposed text.
                ph.rows=ph.rows[:2]+[{'actor':'customer','kind':'text','text':'另一个问题'}];ph.unread=1
                media.mark(work,item.scope,'media_review',source,json.dumps({'reason':'unverified_content','types':['file']}))
                def race(req,deadline):
                    ph.rows.append({'actor':'customer','kind':'text','text':'刚来的更新'})
                    return {'items':[{'number':1,'text':'旧草稿'}]}
                provider.complete.side_effect=race
                stale=once.run(app,platform,'lab',send=True)
                self.assertEqual(stale['status'],'partial');self.assertEqual(ph.sent,[])
                held=media.get_pending(work,item.scope);data=json.loads(held['evidence'])
                self.assertEqual(held['source'],source);self.assertEqual(held['status'],'media_review')
                self.assertTrue(data['followup_pending']);self.assertNotIn('followup_draft',data)


    def test_no_forged_new_text_or_unreadable_suffix(self):
        old=(('operator','text','old','','',False),('customer','file','unknown','','',False))
        old_json=json.dumps(old)
        new=('customer','text','new','','',False)
        for visible in (old, (new,), old+(('customer','text','truncated','','',True),),old+(('customer','video_attachment','unknown','','',False),new),old+(('operator','text','already handled','','',False),new)):
            with self.subTest(visible=visible):self.assertEqual(once.appended_review_text(old_json,visible),())
        self.assertEqual(once.appended_review_text(old_json,old+(new,)),(new,))
        self.assertEqual(once.appended_review_text(old_json,old[1:]+(new,)),(new,))
        duplicate=(old[-1],old[-1]);self.assertEqual(once.appended_review_text(json.dumps(duplicate),duplicate+(new,)),())

    def test_stale_review_cas_cannot_change_other_state_or_receipt(self):
        from phoneflow.publishing import TargetUnavailable
        with tempfile.TemporaryDirectory() as td:
            work=Path(td);scope=('douyin','device','owner','peer')
            media.remember_unread(work,scope,1,identity_verified=True)
            media.mark(work,scope,'media_review','old','{"types":["file"]}')
            first=media.get_pending(work,scope)
            media.review_followup(work,scope,first,{'types':['file'],'followup_pending':True})
            with self.assertRaises(TargetUnavailable):media.review_followup(work,scope,first,{'types':[]})
            second=media.get_pending(work,scope)
            with self.assertRaises(TargetUnavailable):media.review_followup(work,scope,second,{'types':[],'followup_pending':False})
            self.assertEqual(media.get_pending(work,scope),second)
            media.revoke_pending(work,scope)
            with self.assertRaises(TargetUnavailable):media.review_followup(work,scope,second,{'types':['file'],'followup_draft':'stale'})
            self.assertEqual(media.get_pending(work,scope)['status'],'revoked')
if __name__=='__main__':unittest.main()
