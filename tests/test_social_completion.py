'''Offline coverage for persisted search depth and deliberate manual close.'''
import json,tempfile,unittest
from pathlib import Path
from contextlib import ExitStack
from unittest.mock import patch
from types import SimpleNamespace
from threading import Lock
from phoneflow import ownership,social_private_once as once,social_media_reply as media
from phoneflow.console import social_private
from phoneflow.console.catalog import RequestError
from phoneflow.publishing import Permit,TargetUnavailable
import test_social_paged_pressure as fixtures


class CompletionTests(unittest.TestCase):
    def test_deep_list_search_budget_continues_across_runs_and_app_reset(self):
        for platform in ('douyin','xhs'):
            with self.subTest(platform=platform),tempfile.TemporaryDirectory() as d,ExitStack() as st:
                root=Path(d);app,phone,items=fixtures.PagedPressure.setup_case(self,root,st,platform,180)
                phone.reorder=True
                for h in phone.children[:-1]:h.unread=0
                first=once.run(app,platform,'lab',send=True)
                self.assertTrue(first['continuation']);self.assertEqual(first['status'],'partial')
                self.assertGreater(first['unseen_contacts'],0);self.assertEqual(phone.sends,0)
                self.assertEqual(once.cursor_budget(root,platform,fixtures.BIND,phone.children[-1].account),64)
                # Reset the app's scroll position between runs: no stale page
                # index or coordinate is taken as proof of the target.
                phone.offset=0
                second=once.run(app,platform,'lab',send=True)
                self.assertEqual(second['results'][0]['name'],phone.children[-1].name)
                self.assertEqual(second['results'][0]['status'],'confirmed')
                self.assertEqual(phone.sends,1)
                self.assertEqual(once.cursor_budget(root,platform,fixtures.BIND,phone.children[-1].account),64)
                self.assertEqual(once.cursor_budget(root,platform,{**fixtures.BIND,'device_id':'another'},phone.children[-1].account),32)

    def test_manual_close_uncertain_even_before_reservation_then_new_turn(self):
        for platform in ('douyin','xhs'):
            with self.subTest(platform=platform),tempfile.TemporaryDirectory() as d,ExitStack() as st:
                root=Path(d);app,phone,items=fixtures.PagedPressure.setup_case(self,root,st,platform,5)
                for h in phone.children[1:]:h.unread=0
                item=items[0];h=phone.children[0]
                # A crash occurred before the reserve write; the original
                # pending send exists, but there is no spent ledger entry yet.
                source=json.dumps(media.signature(h.rows),ensure_ascii=False,separators=(',',':'))
                selected=media.Selected(item.name,media.signature(h.rows),1,'text',h.rows[-1]['text'])
                request_id=once.request_id(item,selected)
                evidence=json.dumps({'request_id':request_id,'outgoing_text':'old answer'})
                media.remember_unread(root,item.scope,1,identity_verified=True)
                media.mark(root,item.scope,'submitting',source,evidence)
                with self.assertRaises(TargetUnavailable):
                    once.resolve_unknown(root,platform,fixtures.BIND,item.account,item.contact,'stale',reviewed=True)
                with self.assertRaises(TargetUnavailable):
                    once.resolve_unknown(root,platform,fixtures.BIND,item.account,item.contact,request_id,reviewed=False)
                self.assertEqual(once.resolve_unknown(root,platform,fixtures.BIND,item.account,item.contact,request_id,reviewed=True),{'status':'manual_closed'})
                self.assertEqual(media.get_pending(root,item.scope)['status'],'manual_closed')
                grant=Permit(request_id,platform+'.media_reply',{},scope=ownership.enroll(root,fixtures.BIND))
                self.assertFalse(ownership.Fence(root,fixtures.BIND,grant).available())
                with self.assertRaises(TargetUnavailable):
                    once.resolve_unknown(root,platform,fixtures.BIND,item.account,item.contact,request_id,reviewed=True)
                # Platform retains the original red dot. No repeat send.
                self.assertEqual(once.run(app,platform,'lab',send=True)['results'][0]['status'],'manual_closed')
                self.assertEqual(phone.sends,0)
                # Fresh incoming content changes the snapshot. New turn only.
                h.rows.append({'actor':'customer','kind':'text','text':'fresh question'})
                h.unread=1
                self.assertEqual(once.run(app,platform,'lab',send=True)['results'][0]['status'],'confirmed')
                self.assertEqual(phone.sends,1)
                self.assertFalse(ownership.Fence(root,fixtures.BIND,grant).available())

    def test_console_manual_close_does_not_override_active_or_changed_request(self):
        with tempfile.TemporaryDirectory() as d,ExitStack() as st:
            root=Path(d);binding=fixtures.BIND
            st.enter_context(patch.object(ownership,'authority_path',return_value=root/'authority.sqlite3'))
            st.enter_context(patch.object(social_private,'binding',return_value=binding))
            item=once.save_contact(root,'douyin','lab',binding,fixtures.native.ContactProof('douyin','own','peer','test',()),authorized=True)
            media.remember_unread(root,item.scope,1,identity_verified=True)
            media.mark(root,item.scope,'unknown','synthetic',json.dumps({'request_id':'exact','outgoing_text':'synthetic'}))
            app=SimpleNamespace(work=root,lock=Lock(),busy={'lab':{}},social_last={},social_jobs={})
            body={'device':'lab','platform':'douyin','account':'own','contact':'peer','request_id':'exact','reviewed':True}
            self.assertEqual(social_private.view(app,{'device':'lab','platform':'douyin'})['contacts'][0]['resolution_request'],'exact')
            with self.assertRaises(RequestError):social_private.resolve(app,body)
            app.busy.clear()
            with self.assertRaises(RequestError):social_private.resolve(app,{**body,'request_id':'wrong'})
            self.assertEqual(social_private.resolve(app,body),{'status':'manual_closed'})
            self.assertIsNone(social_private.view(app,{'device':'lab','platform':'douyin'})['contacts'][0]['resolution_request'])

    def test_console_notification_link_only_latest_verified_account_and_revision(self):
        binding=fixtures.BIND
        app=SimpleNamespace(lock=Lock(),busy={},social_last={('lab','douyin','notice'):'fresh'},social_jobs={
            'fresh':{'status':'partial','result':{'status':'needs_review','requires_original_confirmation':True,
            'returned_to_inbox':True,'platform':'douyin','device':'lab','account_ref':'native-owner',
            'binding_revision':binding['revision'],'device_id':binding['device_id']}}})
        body={'device':'lab','platform':'douyin','job_id':'fresh','title':'title','author_name':'author',
              'commenter_name':'commenter','text':'comment','reviewed':True,'depth':0}
        with patch.object(social_private,'binding',return_value=binding),patch('phoneflow.social_notification_link.associate',return_value={'status':'linked_saved_original'}) as associate:
            with self.assertRaises(RequestError):social_private.link_notice(app,{**body,'job_id':'old'})
            with self.assertRaises(RequestError):social_private.link_notice(app,{**body,'reviewed':False})
            self.assertEqual(social_private.link_notice(app,body)['status'],'linked_saved_original')
            request=associate.call_args.args[1]
            self.assertEqual(request['account_ref'],'native-owner')
            self.assertEqual(request['binding_revision'],binding['revision'])
            self.assertTrue(request['original_confirmed'])
            app.social_jobs['fresh']['result']['binding_revision']='wrong'
            with self.assertRaises(RequestError):social_private.link_notice(app,body)
            associate.assert_called_once()

if __name__=='__main__':unittest.main()
