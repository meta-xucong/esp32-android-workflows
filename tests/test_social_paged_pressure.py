'''Stateful offline pagination / congestion / process interruption.'''
import json,tempfile,unittest
from contextlib import ExitStack,nullcontext,closing
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock,patch
import sqlite3
import subprocess,sys,threading
from concurrent.futures import ThreadPoolExecutor
from phoneflow.publishing import Permit
from phoneflow import live,ownership,social_private_once as once,social_media_reply as media
from phoneflow.adapters import social_identity as native
from phoneflow.adapters.social_private_native import inbox_parts
from phoneflow.assistant import model,records
from phoneflow.console.access import Access
from phoneflow.device.commands import DeviceOffline,PhoneOwnerActive,PhoneCallActive
from phoneflow.publishing import TargetUnavailable
from test_social_multi_contact import MultiHandset
from test_social_scenario_stress import BIND
from test_social_private_native import native_inbox,n,TARGET
from phoneflow.adapters.social_private_view import inbox_rows,inbox_scroll_region


class PagedHandset(MultiHandset):
    def __init__(self,platform,count=36):
        super().__init__(platform,count);self.offset=0;self.swipes=0;self.page_size=5;self.step=4;self.reorder=False
    def layout(self,**kw):
        if self.active.page!='inbox':return super().layout(**kw)
        all_children=self.children
        try:
            self.children=all_children[self.offset:self.offset+self.page_size]
            tree=super().layout(**kw)
        finally:self.children=all_children
        container,_,_,_=inbox_parts(tree,native.SPECS[self.platform])
        container.set('scrollable','true')
        return tree
    def swipe(self,x1,y1,x2,y2,duration_ms=350):
        assert self.active.page=='inbox' and x1==x2 and y1!=y2
        self.swipes+=1
        self.offset=max(0,min(self.offset+(self.step if y1>y2 else -self.step),max(0,len(self.children)-self.page_size)))
    def tap(self,x,y):
        # Returning to Messages from own profile may reset list scroll.
        previous=self.active.page
        super().tap(x,y)
        if previous=='own' and self.active.page=='inbox' and self.reorder:self.offset=0


class PagedPressure(unittest.TestCase):
    def setup_case(self,root,st,platform,count):
        st.enter_context(patch.object(ownership,'authority_path',return_value=root/'authority.sqlite3'))
        st.enter_context(patch.object(live,'binding',return_value=({'_binding':BIND,'_lock_key':'synthetic','device':{}},'fake',None)))
        records.preferences(root,'save-profile',{'name':'offline persona','revision':0,'style':'short casual','use_by_default':True})
        cfg=model.Settings('local://harness','synthetic',provider='harness',allow_private=True)
        st.enter_context(patch.object(model,'load_settings',return_value=cfg))
        phone=PagedHandset(platform,count)
        app=SimpleNamespace(work=root,access=Access({'lab':(root/'fake.toml',None)}))
        items=[]
        for h in phone.children:
            items.append(once.save_contact(root,platform,'lab',BIND,native.ContactProof(platform,h.account,h.contact,h.name,()),authorized=True,test=True))
        st.enter_context(patch.object(once,'session',side_effect=lambda *a,**kw:nullcontext((phone,BIND,Mock()))))
        st.enter_context(patch.object(model,'create_provider',return_value=phone))
        st.enter_context(patch('phoneflow.device.text_input.prepare_text',side_effect=lambda ph,pkg,text,**kw:lambda:phone.write(text)))
        return app,phone,items

    def test_two_devices_identical_contacts_failure_isolation(self):
        with tempfile.TemporaryDirectory() as d,ExitStack() as st:
            root=Path(d)
            st.enter_context(patch.object(ownership,'authority_path',return_value=root/'authority.sqlite3'))
            bindings={key:{**BIND,'device_id':'simulated-'+key} for key in ('A','B')}
            phones={key:PagedHandset('douyin',5) for key in bindings}
            st.enter_context(patch.object(live,'binding',side_effect=lambda config,alias:({'_binding':bindings[alias],'_lock_key':alias,'device':{}},'fake',None)))
            records.preferences(root,'save-profile',{'name':'offline persona','revision':0,'style':'short casual','use_by_default':True})
            cfg=model.Settings('local://harness','synthetic',provider='harness',allow_private=True)
            st.enter_context(patch.object(model,'load_settings',return_value=cfg))
            app=SimpleNamespace(work=root,access=Access({key:(root/(key+'.toml'),None) for key in bindings}))
            for alias,phone in phones.items():
                for h in phone.children:
                    once.save_contact(root,'douyin',alias,bindings[alias],native.ContactProof('douyin',h.account,h.contact,h.name,()),authorized=True,test=True)
            st.enter_context(patch.object(once,'session',side_effect=lambda app,alias,*a,**kw:nullcontext((phones[alias],bindings[alias],Mock()))))
            selected=threading.local()
            st.enter_context(patch.object(model,'create_provider',side_effect=lambda *a,**kw:phones[selected.alias]))
            st.enter_context(patch('phoneflow.device.text_input.prepare_text',side_effect=lambda ph,pkg,text,**kw:lambda:ph.write(text)))
            failed=phones['A'];original=failed.tap
            def drop_after_send(x,y):
                before=failed.sends;original(x,y)
                if failed.sends>before:raise DeviceOffline()
            rendezvous=threading.Barrier(2)
            def batch(alias,sync=False):
                selected.alias=alias
                if sync:rendezvous.wait(timeout=10)
                return once.run(app,'douyin',alias,send=True)
            with patch.object(failed,'tap',side_effect=drop_after_send),ThreadPoolExecutor(max_workers=2) as pool:
                a=pool.submit(batch,'A',True);b=pool.submit(batch,'B',True)
                with self.assertRaises(DeviceOffline):a.result(timeout=40)
                healthy=b.result(timeout=40)
            self.assertEqual(phones['A'].sends,1);self.assertEqual(phones['B'].sends,3)
            self.assertTrue(all(r['status']=='confirmed' for r in healthy['results']))
            for alias in ('A','B'):
                for _ in range(3):
                    if phones[alias].sends>=5:break
                    batch(alias)
            self.assertEqual(phones['A'].sends,5);self.assertEqual(phones['B'].sends,5)
            with closing(sqlite3.connect(root/'authority.sqlite3')) as db:
                self.assertEqual(db.execute('SELECT count(*) FROM used').fetchone()[0],10)

    def test_real_child_exit_keeps_spent_reservation_and_atomic_followup(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);scope=('douyin','offline-device','own','peer')
            source='synthetic-original';evidence='synthetic-receipt'
            request_id='11111111-2222-4333-8444-555555555555'
            script="""
import os,sys
from pathlib import Path
from unittest.mock import patch
from phoneflow import social_media_reply as media,ownership
from phoneflow.publishing import Permit
root=Path(sys.argv[1]);phase=sys.argv[2]
binding={'stable':True,'device_id':'offline-device','revision':'offline-rev'}
scope=('douyin','offline-device','own','peer')
source='synthetic-original';evidence='synthetic-receipt'
with patch.object(ownership,'authority_path',return_value=root/'authority.sqlite3'):
    if phase=='reserve':
        grant=Permit('11111111-2222-4333-8444-555555555555','test',{},scope=ownership.enroll(root,binding))
        media.remember_unread(root,scope,1,identity_verified=True)
        media.mark(root,scope,'submitting',source,evidence)
        assert ownership.Fence(root,binding,grant).available(reserve=True)
    else:
        media.finish_receipt(root,scope,source,evidence,2)
    os._exit(91)
"""
            for phase in ('reserve','receipt'):
                result=subprocess.run([sys.executable,'-c',script,str(root),phase],capture_output=True,timeout=20)
                self.assertEqual(result.returncode,91,result.stderr.decode(errors='replace'))
                pending=media.get_pending(root,scope)
                self.assertEqual(pending['status'],'submitting' if phase=='reserve' else 'pending')
                if phase=='receipt':
                    self.assertEqual(pending['unread'],2);self.assertEqual(pending['evidence'],evidence)
                with patch.object(ownership,'authority_path',return_value=root/'authority.sqlite3'):
                    grant=Permit(request_id,'test',{},scope=ownership.enroll(root,BIND))
                    self.assertFalse(ownership.Fence(root,BIND,grant).available())
                    self.assertFalse(ownership.Fence(root,BIND,grant).available(reserve=True))

    def test_invalid_or_clipped_bounds_cannot_break_inbox_scan(self):
        for platform in ('douyin','xhs'):
            spec=native.SPECS[platform];tree,_,pool,row=native_inbox(spec.package)
            pool.set('scrollable','true')
            parent=row if platform=='douyin' else row.find('node')
            n(parent,spec.package,'android.widget.ImageView','',desc='malformed',click=True)
            self.assertEqual(inbox_rows(tree,[TARGET],spec)[0].name,TARGET)
            self.assertIsNotNone(inbox_scroll_region(tree,[TARGET],spec))
            row.set('bounds','[0,-100][1216,500]')
            self.assertEqual(inbox_rows(tree,[TARGET],spec),[])
            self.assertIsNone(inbox_scroll_region(tree,[TARGET],spec))

    def test_many_contacts_batch_pagination_and_reordering(self):
        for platform in ('douyin','xhs'):
            with self.subTest(platform=platform),tempfile.TemporaryDirectory() as d,ExitStack() as st:
                root=Path(d);app,phone,items=self.setup_case(root,st,platform,36)
                phone.reorder=True
                served=set()
                for _ in range(12):
                    result=once.run(app,platform,'lab',send=True)
                    self.assertEqual(result['coverage'],'all_registered')
                    self.assertEqual(len(result['results']),3)
                    self.assertTrue(all(x['status']=='confirmed' for x in result['results']),result)
                    batch={x['name'] for x in result['results']}
                    self.assertFalse(batch&served)
                    served|=batch
                self.assertEqual(len(served),36)
                self.assertEqual(phone.sends,36)
                self.assertTrue(all(len(h.sent)==1 for h in phone.children))
                # A second wave arrives in several distinct pages. Old badge
                # clearance and page resets must not drop or duplicate it.
                for i in (0,15,35):
                    h=phone.children[i];h.reset_round(f'wave-{i}','text');h.locked=False;h.awake=True;h.control=phone.control
                result=once.run(app,platform,'lab',send=True)
                self.assertEqual(len(result['results']),3)
                self.assertTrue(all(x['status']=='confirmed' for x in result['results']))
                self.assertEqual(phone.sends,39)
                self.assertEqual(once.run(app,platform,'lab',send=True)['status'],'no_unread')
                with closing(sqlite3.connect(root/'authority.sqlite3')) as db:
                    self.assertEqual(db.execute('SELECT count(*) FROM used').fetchone()[0],39)
                print(platform,'36 simultaneous contacts + 3 second-wave replies, 39 exact sends,',phone.swipes,'bounded simulated swipes')

    def test_call_interrupts_pagination_then_resumes_correct_account(self):
        for platform in ('douyin','xhs'):
            with self.subTest(platform=platform),tempfile.TemporaryDirectory() as d,ExitStack() as st:
                root=Path(d);app,phone,items=self.setup_case(root,st,platform,12)
                for h in phone.children[:-1]:h.unread=0
                swipe=phone.swipe;attempts=[]
                def interrupted(*args,**kw):
                    attempts.append(1)
                    if len(attempts)==1:raise PhoneCallActive()
                    return swipe(*args,**kw)
                phases=[]
                with patch.object(phone,'swipe',side_effect=interrupted):
                    result=once.run(app,platform,'lab',send=True,progress=phases.append)
                self.assertTrue(any('通话中' in s for s in phases))
                self.assertEqual(result['results'][0]['name'],phone.children[-1].name)
                self.assertEqual(result['results'][0]['status'],'confirmed')
                self.assertEqual(phone.sends,1)

    def test_missing_contact_bounded_scan_without_false_coverage(self):
        for platform in ('douyin','xhs'):
            with self.subTest(platform=platform),tempfile.TemporaryDirectory() as d,ExitStack() as st:
                root=Path(d);app,phone,items=self.setup_case(root,st,platform,12)
                hidden=phone.children[10];phone.hidden.add(hidden.name)
                for h in phone.children:h.unread=0
                result=once.run(app,platform,'lab',send=True)
                # No unread is observed, but a hidden authorized contact's
                # unread state cannot be inferred from this bounded scan.
                self.assertEqual(result['status'],'partial')
                self.assertEqual(result['coverage'],'bounded_visible')
                self.assertEqual(result['unseen_contacts'],1)
                self.assertEqual(result['remaining_unseen'],0)
                self.assertLessEqual(phone.swipes,once.MAX_INBOX_SWIPES)
                self.assertEqual(phone.sends,0)

    def test_hundred_contact_registry_and_deep_unread(self):
        for platform in ('douyin','xhs'):
            with self.subTest(platform=platform),tempfile.TemporaryDirectory() as d,ExitStack() as st:
                root=Path(d);app,phone,items=self.setup_case(root,st,platform,100)
                for h in phone.children[:-2]:h.unread=0
                result=once.run(app,platform,'lab',send=True)
                self.assertEqual(result['coverage'],'all_registered')
                self.assertEqual({r['name'] for r in result['results']},{h.name for h in phone.children[-2:]})
                self.assertTrue(all(r['status']=='confirmed' for r in result['results']))
                self.assertEqual(phone.sends,2)
                self.assertEqual(once.run(app,platform,'lab',send=True)['status'],'no_unread')

    def test_crash_before_dispatch_and_recovery_of_owned_composer(self):
        for platform in ('douyin','xhs'):
            with self.subTest(platform=platform),tempfile.TemporaryDirectory() as d,ExitStack() as st:
                root=Path(d);app,phone,items=self.setup_case(root,st,platform,5)
                for h in phone.children[1:]:h.unread=0
                item=items[0];h=phone.children[0]
                ordinary_write=phone.write
                def killed_after_write(text):
                    ordinary_write(text)
                    raise KeyboardInterrupt()
                with patch.object(phone,'write',side_effect=killed_after_write):
                    with self.assertRaises(KeyboardInterrupt):once.run(app,platform,'lab',send=True,limit=1)
                self.assertEqual(media.get_pending(root,item.scope)['status'],'understood')
                self.assertEqual(phone.sends,0);self.assertTrue(h.draft)
                self.assertEqual(once.run(app,platform,'lab',send=True,limit=1)['results'][0]['status'],'confirmed')
                self.assertEqual(phone.sends,1)
                h.reset_round('another-crash','text');h.locked=False;h.awake=True;h.control=phone.control
                original=phone.tap
                def before_actual_tap(x,y):
                    if phone.active.page=='chat' and y>2450 and x>950:
                        raise KeyboardInterrupt()
                    original(x,y)
                with patch.object(phone,'tap',side_effect=before_actual_tap):
                    with self.assertRaises(KeyboardInterrupt):once.run(app,platform,'lab',send=True,limit=1)
                self.assertEqual(media.get_pending(root,item.scope)['status'],'submitting')
                self.assertEqual(phone.sends,1)
                # Uncertain dispatch is intentionally not retried. A real
                # owner may clear the untouched composer; other work proceeds.
                try:once.run(app,platform,'lab',send=True,limit=1)
                except (PhoneOwnerActive,TargetUnavailable):pass
                self.assertEqual(phone.sends,1)
                h.draft='';h.focused=False;h.keyboard=False;h.page='inbox'
                other=phone.children[1];other.unread=1
                result=once.run(app,platform,'lab',send=True)
                self.assertIn('needs_review',{r['status'] for r in result['results']})
                self.assertEqual(len(other.sent),1)
                self.assertEqual(len(h.sent),1)
                self.assertEqual(media.get_pending(root,item.scope)['status'],'submitting')

    def test_lost_transport_and_abrupt_exit_after_send_before_receipt(self):
        for platform in ('douyin','xhs'):
            for failure in (DeviceOffline,KeyboardInterrupt):
                with self.subTest(platform=platform,failure=failure.__name__),tempfile.TemporaryDirectory() as d,ExitStack() as st:
                    root=Path(d);app,phone,items=self.setup_case(root,st,platform,5)
                    for h in phone.children[1:]:h.unread=0
                    item=items[0];h=phone.children[0]
                    original=phone.tap
                    def interrupted(x,y):
                        before=phone.sends;original(x,y)
                        if phone.sends>before:
                            h.rows.append({'actor':'customer','kind':'text','text':'new query after send'})
                            raise failure()
                    with patch.object(phone,'tap',side_effect=interrupted):
                        with self.assertRaises(failure):once.run(app,platform,'lab',send=True,limit=1)
                    expected='submitting' if failure is KeyboardInterrupt else 'unknown'
                    self.assertEqual(media.get_pending(root,item.scope)['status'],expected)
                    self.assertEqual(phone.sends,1)
                    # A reboot preserves handset data, resets process-local task
                    # state and can reopen inbox without its old unread marker.
                    fresh=SimpleNamespace(work=root,access=Access({'lab':(root/'fake.toml',None)}))
                    result=once.run(fresh,platform,'lab',send=True,limit=1)
                    self.assertEqual(result['results'][0]['status'],'confirmed')
                    self.assertEqual(media.get_pending(root,item.scope)['status'],'pending')
                    self.assertEqual(phone.sends,1)
                    self.assertEqual(once.run(fresh,platform,'lab',send=True,limit=1)['results'][0]['status'],'confirmed')
                    self.assertEqual(phone.sends,2)
                    self.assertEqual(once.run(fresh,platform,'lab',send=True)['status'],'no_unread')
                    with closing(sqlite3.connect(root/'authority.sqlite3')) as db:
                        self.assertEqual(db.execute('SELECT count(*) FROM used').fetchone()[0],2)


if __name__=='__main__':unittest.main()
