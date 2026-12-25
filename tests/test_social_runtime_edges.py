import tempfile
import json
import unittest
from pathlib import Path
from types import SimpleNamespace
from contextlib import ExitStack,nullcontext
from unittest.mock import Mock,patch

from phoneflow import live,ownership,social_private_once as once,social_media_reply as media
from phoneflow.adapters import social_identity as native
from phoneflow.assistant import model,records
from phoneflow.console.access import Access
from phoneflow.device.commands import PhoneOwnerActive
from test_social_scenario_stress import Handset,BIND,TARGET


def row(actor,text):
    return {'actor':actor,'kind':'text','text':text}


class RuntimeEdges(unittest.TestCase):
    def test_receipt_requires_new_anchored_bubble_not_old_text(self):
        previous=media.signature([row('customer','earlier'),row('operator','ok'),row('customer','now')])
        visible=media.signature([row('operator','ok'),row('customer','now'),row('operator','ok'),row('customer','new')])
        self.assertEqual(media.receipt_index(visible,previous,'ok'),2)
        self.assertIsNone(media.receipt_index(previous,previous,'ok'))
        self.assertIsNone(media.receipt_index(media.signature([row('customer','wrong'),row('operator','ok')]),previous,'ok'))
        old=media.signature([row('customer','same'),row('operator','ok'),row('customer','same')])
        self.assertIsNone(media.receipt_index(media.signature([row('customer','same'),row('operator','ok')]),old,'ok'))

    def test_large_registry_same_name_other_account_repeated_reply_and_immediate_followup(self):
        for platform in ('douyin','xhs'):
            with self.subTest(platform=platform),tempfile.TemporaryDirectory() as d,ExitStack() as st:
                root=Path(d)
                st.enter_context(patch.object(ownership,'authority_path',return_value=root/'authority.sqlite3'))
                st.enter_context(patch.object(live,'binding',return_value=({'_binding':BIND,'_lock_key':'synthetic','device':{}},'fake',None)))
                records.preferences(root,'save-profile',{'name':'offline persona','revision':0,'style':'short casual','use_by_default':True})
                cfg=model.Settings('local://harness','synthetic',provider='harness',allow_private=True)
                active=[cfg]
                st.enter_context(patch.object(model,'load_settings',side_effect=lambda _:active[0]))
                phone=Handset(platform);phone.reset_round('first','text');phone.locked=False;phone.awake=True
                app=SimpleNamespace(work=root,access=Access({'lab':(root/'fake.toml',None)}))
                # Lookup scope cannot silently omit the 61st registered name.
                item=once.save_contact(root,platform,'lab',BIND,native.ContactProof(platform,phone.account,phone.contact,TARGET,()),authorized=True,test=True)
                for i in range(60):
                    once.save_contact(root,platform,'lab',BIND,native.ContactProof(platform,phone.account,'offline'+str(i),'offline '+str(i),()),authorized=True)
                once.save_contact(root,platform,'lab',BIND,native.ContactProof(platform,'other-account','other-peer',TARGET,()),authorized=True)
                # Force the target to the tail of the durable fairness order.
                with once.db(root,True) as db:
                    db.execute('UPDATE consent SET last_attempt=100 WHERE platform=? AND account=? AND contact=?',(platform,phone.account,phone.contact))
                st.enter_context(patch.object(once,'session',side_effect=lambda *a,**kw:nullcontext((phone,BIND,Mock()))))
                st.enter_context(patch('phoneflow.device.text_input.prepare_text',side_effect=lambda ph,pkg,text,**kw:lambda:phone.write(text)))
                calls=[]
                def complete(request,deadline):
                    calls.append(request['phase'])
                    return {'items':[{'number':1,'text':'okay'}]}
                provider=Mock();provider.complete.side_effect=complete
                st.enter_context(patch.object(model,'create_provider',return_value=provider))
                self.assertEqual(once.run(app,platform,'lab',send=True)['results'][0]['status'],'confirmed')
                self.assertEqual(len(phone.sent),1)
                phone.reset_round('second','text');phone.locked=False;phone.awake=True
                old_tap=phone.tap
                def tap(x,y):
                    count=len(phone.sent);old_tap(x,y)
                    if len(phone.sent)>count:
                        phone.rows.append(row('customer','instant followup'))
                with patch.object(phone,'tap',side_effect=tap):
                    second=once.run(app,platform,'lab',send=True)
                self.assertEqual(second['results'][0]['status'],'confirmed')
                self.assertEqual(second['status'],'partial');self.assertEqual(second['remaining_count'],1)
                self.assertEqual(phone.page,'inbox')
                self.assertEqual(phone.sent,['okay '+once.TEST_MARKER]*2)
                self.assertEqual(media.get_pending(root,item.scope)['status'],'pending')
                self.assertEqual(phone.unread,0)
                third=once.run(app,platform,'lab',send=True)
                self.assertEqual(third['results'][0]['status'],'confirmed')
                self.assertEqual(len(phone.sent),3)
                # A setting/authorization change during AI thinking must never
                # use the old response to touch the send button.
                phone.reset_round('policy-change','text');phone.locked=False;phone.awake=True
                def changed(request,deadline):
                    active[0]=model.Settings('local://harness','synthetic',provider='harness',allow_private=False)
                    return {'items':[{'number':1,'text':'stale answer'}]}
                provider.complete.side_effect=changed
                result=once.run(app,platform,'lab',send=True)
                self.assertEqual(result['status'],'partial')
                self.assertEqual(len(phone.sent),3)
                self.assertEqual(media.get_pending(root,item.scope)['status'],'needs_review')
                active[0]=cfg;provider.complete.side_effect=complete
                self.assertEqual(once.run(app,platform,'lab',send=True)['results'][0]['status'],'confirmed')
                self.assertEqual(len(phone.sent),4)
                # Old prepared text exists only locally. A new message after
                # reconnect should regenerate rather than trap this contact.
                phone.reset_round('stale-local-draft','text');phone.locked=False;phone.awake=True
                old_source=json.dumps(media.signature(phone.rows),ensure_ascii=False,separators=(',',':'))
                media.remember_unread(root,item.scope,1,identity_verified=True)
                media.mark(root,item.scope,'needs_review',old_source,json.dumps({'prepared_text':'stale text '+once.TEST_MARKER}))
                phone.rows.append(row('customer','different new question'))
                self.assertEqual(once.run(app,platform,'lab',send=True)['results'][0]['status'],'confirmed')
                self.assertEqual(phone.sent[-1],'okay '+once.TEST_MARKER)
                self.assertEqual(len(phone.sent),5)
                phone.reset_round('stale-persona','text');phone.locked=False;phone.awake=True
                same_source=json.dumps(media.signature(phone.rows),ensure_ascii=False,separators=(',',':'))
                media.remember_unread(root,item.scope,1,identity_verified=True)
                stale_text='old persona '+once.TEST_MARKER
                media.mark(root,item.scope,'needs_review',same_source,json.dumps({'prepared_text':stale_text,
                    'prepared_context':{'epoch':'another-enrollment','policy':{}}}))
                # Identical message source but a different policy/consent epoch.
                # If the old draft is only local, regenerate for current policy.
                self.assertEqual(once.run(app,platform,'lab',send=True)['results'][0]['status'],'confirmed')
                self.assertEqual(len(phone.sent),6);self.assertEqual(phone.sent[-1],'okay '+once.TEST_MARKER)
                phone.reset_round('stale-written-draft','text');phone.locked=False;phone.awake=True
                same_source=json.dumps(media.signature(phone.rows),ensure_ascii=False,separators=(',',':'))
                media.remember_unread(root,item.scope,1,identity_verified=True)
                media.mark(root,item.scope,'needs_review',same_source,json.dumps({'prepared_text':stale_text,
                    'prepared_context':{'epoch':'another-enrollment','policy':{}}}))
                phone.page='chat';phone.draft=stale_text;phone.focused=True;phone.keyboard=True
                # Same nickname in another account makes ownership of an
                # existing composer ambiguous: leave it to the operator.
                with self.assertRaises(PhoneOwnerActive):once.run(app,platform,'lab',send=True)
                self.assertEqual(phone.draft,stale_text);self.assertEqual(len(phone.sent),6)

if __name__=='__main__':unittest.main()
