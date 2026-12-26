"""Independent SQLite child-receipt contract only; synthetic, no native output."""
from concurrent.futures import ThreadPoolExecutor,ProcessPoolExecutor
import json,tempfile,unittest
from pathlib import Path
from threading import Barrier
from phoneflow import social_media_reply as media,social_followup_receipts as child,social_private_once as once
from phoneflow.publishing import TargetUnavailable

def source(*rows):return json.dumps(rows,ensure_ascii=False,separators=(',',':'))
OLD=('customer','file','unavailable','','',False);NEW=('customer','text','fresh','','',False);OUT=('operator','text','draft','','',False)
EPOCH='a'*32;POLICY='b'*64;REV='revision'

def process_prepare(work,scope,parent,src):
    try:
        row=child.prepare_record(Path(work),scope,parent_source=parent,source=src,reply_text='draft',consent_epoch=EPOCH,binding_revision=REV,policy_digest=POLICY)
        return row['request_id']
    except TargetUnavailable:return None

class ChildReceiptTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.work=Path(self.temp.name)
        self.scope=('douyin','device','account','contact');self.parent=source(OLD);self.src=source(OLD,NEW);self.out=source(OLD,NEW,OUT);self.hold(self.scope)
    def hold(self,scope):
        media.remember_unread(self.work,scope,1,identity_verified=True)
        media.mark(self.work,scope,'media_review',self.parent,json.dumps({'types':['file'],'followup_pending':False,'followup_source':self.src,'followup_draft':'draft'}))
    def make(self,scope=None,**changes):
        values={'parent_source':self.parent,'source':self.src,'reply_text':'draft','consent_epoch':EPOCH,'binding_revision':REV,'policy_digest':POLICY};values.update(changes)
        return child.prepare_record(self.work,scope or self.scope,**values)
    def submit(self,row,**changes):
        args={'consent_epoch':EPOCH,'binding_revision':REV,'policy_digest':POLICY};args.update(changes)
        return child.record_submitting(self.work,row,**args)
    def test_normal_independent_receipt_main_media_never_mutates(self):
        parent=media.get_pending(self.work,self.scope);row=self.make();self.assertEqual(row['request_id'],once.source_request_id(self.scope,self.src))
        self.assertEqual(child.active(self.work,self.scope),row)
        next=self.submit(row);self.assertEqual(next['state'],'submitting')
        submitted=child.record_outcome(self.work,next,'submitted');self.assertEqual(submitted['seq'],3)
        done=child.record_visible_receipt(self.work,submitted,self.out)
        self.assertEqual(done['state'],'confirmed');self.assertEqual(done['receipt_source'],self.out)
        self.assertIsNone(child.active(self.work,self.scope));self.assertEqual(child.get(self.work,row['request_id']),done)
        self.assertEqual(child.record_snapshot(self.work,[self.scope],active_only=False),{self.scope:done})
        self.assertEqual(media.get_pending(self.work,self.scope),parent)
        with self.assertRaises(TargetUnavailable):self.make()
        # Later old-attachment review remains an entirely separate record.
        media.mark(self.work,self.scope,'needs_review',self.parent,'{"reason":"original attachment inspected"}')
        self.assertEqual(child.get(self.work,row['request_id']),done)
    def test_unknown_sticky_reopen_and_manual_close_never_replay(self):
        initial=self.make();sub=self.submit(initial);unknown=child.record_outcome(self.work,sub,'unknown')
        self.assertEqual(child.active(self.work,self.scope),unknown)
        for bad in (source(OUT),source(OLD,OUT),source(OLD,NEW,('operator','text','different','','',False))):
            with self.assertRaises(TargetUnavailable):child.record_visible_receipt(self.work,unknown,bad)
        with self.assertRaises(TargetUnavailable):self.submit(unknown)
        with self.assertRaises(TargetUnavailable):child.manual_close(self.work,unknown,reviewed=1)
        closed=child.manual_close(self.work,unknown,reviewed=True)
        self.assertEqual(closed['state'],'manual_closed');self.assertIsNone(child.active(self.work,self.scope))
        with self.assertRaises(TargetUnavailable):self.make()
        with self.assertRaises(TargetUnavailable):child.record_visible_receipt(self.work,closed,self.out)
    def test_revocation_parent_receipt_and_policy_identity_independent(self):
        row=self.make()
        for changes in ({'consent_epoch':'c'*32},{'binding_revision':'later'},{'policy_digest':'c'*64}):
            with self.assertRaises(TargetUnavailable):self.submit(row,**changes)
        media.revoke_pending(self.work,self.scope)
        with self.assertRaises(TargetUnavailable):self.submit(row)
        cancelled=child.cancel_prepared(self.work,row,known_unsent=True);self.assertEqual(cancelled['state'],'cancelled')
        # A separate authorized scope can have a receipt; revoking its old
        # media after the durable submitting transition does not erase it.
        other=('xhs','other-device','account','contact');self.hold(other);sub=self.submit(self.make(other));media.revoke_pending(self.work,other)
        saved=child.record_visible_receipt(self.work,sub,self.out)
        self.assertEqual(saved['state'],'confirmed');self.assertEqual(media.get_pending(self.work,other)['status'],'revoked')
        self.assertEqual(child.get(self.work,row['request_id'])['state'],'cancelled')
    def test_two_workers_cannot_prepare_same_or_second_source_or_advance_stale(self):
        barrier=Barrier(2)
        def worker():
            barrier.wait()
            try:return self.make()
            except TargetUnavailable:return None
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures=[pool.submit(worker) for _ in range(2)];results=[f.result(timeout=4) for f in futures]
        accepted=[x for x in results if x];self.assertEqual(len(accepted),1);row=accepted[0]
        barrier2=Barrier(2)
        def advance():
            barrier2.wait()
            try:return self.submit(row)
            except TargetUnavailable:return None
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures=[pool.submit(advance) for _ in range(2)];results=[f.result(timeout=4) for f in futures]
        self.assertEqual(sum(x is not None for x in results),1)
        self.assertEqual(child.active(self.work,self.scope)['state'],'submitting')
        # A newer local draft cannot bypass the active ambiguous child.
        fresh=source(OLD,NEW,('customer','text','different','','',False));parent=media.get_pending(self.work,self.scope)
        meta=json.loads(parent['evidence']);meta['followup_anchor']=meta['followup_source'];meta['followup_source']=fresh;media.review_followup(self.work,self.scope,parent,meta)
        with self.assertRaises(TargetUnavailable):self.make(source=fresh)
        # Same display-name/account string, another physical device is scoped independently.
        other=('douyin','other-device','account','contact');self.hold(other);self.assertNotEqual(self.make(other)['request_id'],row['request_id'])
    def test_independent_process_connections_one_child_per_scope(self):
        with ProcessPoolExecutor(max_workers=2) as pool:
            futures=[pool.submit(process_prepare,str(self.work),self.scope,self.parent,self.src) for _ in range(2)]
            got=[f.result(timeout=30) for f in futures]
        self.assertEqual(sum(v is not None for v in got),1)
        self.assertEqual(child.active(self.work,self.scope)['request_id'],next(v for v in got if v is not None))

    def test_actual_ordinary_and_managed_entry_do_not_bypass_active_child_after_reenrollment(self):
        from contextlib import ExitStack,nullcontext
        from types import SimpleNamespace
        from unittest.mock import Mock,patch
        from phoneflow import live
        from phoneflow.adapters import social_identity as native
        from phoneflow.assistant import model,records
        from test_social_scenario_stress import Handset,BIND
        for platform in ('douyin','xhs'):
            with self.subTest(platform=platform),ExitStack() as stack:
                # Layer-2 compatibility: guard remains fail-closed when new dispatch/reconciliation is disabled.
                stack.enter_context(patch.object(once,'FOLLOWUP_DIRECT_DISPATCH',False));stack.enter_context(patch.object(once,'FOLLOWUP_MANAGED_DISPATCH',False))
                ph=Handset(platform);ph.awake=True;ph.locked=False;ph.unread=1
                proof=native.ContactProof(platform,ph.account,ph.contact,ph.name,(b'0',b'chat'))
                item=once.save_contact(self.work,platform,'lab',BIND,proof,authorized=True,test=True)
                self.hold(item.scope);row=self.make(item.scope,consent_epoch=item.epoch,binding_revision=item.revision)
                row=self.submit(row,consent_epoch=item.epoch,binding_revision=item.revision)
                row=child.record_outcome(self.work,row,'unknown')
                once.revoke(self.work,platform,BIND,item.account,item.contact)
                next_item=once.save_contact(self.work,platform,'lab',BIND,proof,authorized=True,test=True)
                self.assertNotEqual(next_item.epoch,item.epoch)
                app=SimpleNamespace(work=self.work,access=Mock());app.access.binding.return_value={'config':'fake'}
                cfg=model.Settings('local://harness','fixture',provider='harness',allow_private=True)
                if platform=='douyin':records.preferences(self.work,'save-profile',{'name':'lab','revision':0,'style':'short','use_by_default':True})
                provider=Mock()
                stack.enter_context(patch.object(once,'session',return_value=nullcontext((ph,BIND,Mock()))))
                stack.enter_context(patch.object(live,'binding',return_value=({'device':{},'_binding':BIND},'fake',None)))
                stack.enter_context(patch.object(model,'load_settings',return_value=cfg));stack.enter_context(patch.object(model,'create_provider',return_value=provider))
                for options in ({'send':True},{'send':False,'agent_draft':True}):
                    outcome=once.run(app,platform,'lab',**options)
                    self.assertEqual(outcome['remaining_review'],1);self.assertEqual(outcome['results'][0]['followup_receipt_state'],'unknown')
                    self.assertEqual(outcome['status'],'partial');provider.complete.assert_not_called()
                    self.assertEqual(ph.sent,[]);self.assertEqual(ph.unread,1)
                # Direct per-contact call exits before touching any native UI.
                phone=Mock();result=once.one(app,phone,BIND,Mock(),next_item,Mock(),provider,{},send=True,progress=Mock())
                self.assertEqual(result['followup_receipt_state'],'unknown');self.assertEqual(phone.mock_calls,[])
                self.assertEqual(child.active(self.work,item.scope),row)
                from phoneflow import ownership
                from phoneflow.publishing import Permit
                # Revoke again: the local user can explicitly close the old
                # child's exact uncertain ID without restoring contact permission.
                once.revoke(self.work,platform,BIND,item.account,item.contact)
                with patch.object(ownership,'authority_path',return_value=self.work/'authority.sqlite3'):
                    with self.assertRaises(TargetUnavailable):once.resolve_unknown(self.work,platform,BIND,item.account,item.contact,'wrong-id',reviewed=True)
                    self.assertEqual(once.resolve_unknown(self.work,platform,BIND,item.account,item.contact,row['request_id'],reviewed=True),{'status':'manual_closed','followup_receipt':True})
                    permit=Permit(row['request_id'],platform+'.media_reply',{},scope=ownership.enroll(self.work,BIND))
                    self.assertFalse(ownership.Fence(self.work,BIND,permit).available())
                self.assertEqual(child.get(self.work,row['request_id'])['state'],'manual_closed')
                self.assertEqual(media.get_pending(self.work,item.scope)['status'],'revoked')

    def test_ordinary_path_cannot_reserve_or_write_over_active_child(self):
        from unittest.mock import Mock,patch
        from phoneflow.publishing import Permit
        from phoneflow import ownership
        self.make()
        # Explicitly restoring the old review to an ordinary state cannot
        # silently erase the independent outstanding child.
        media.mark(self.work,self.scope,'needs_review',self.src,'{}')
        media.mark(self.work,self.scope,'understood',self.src,'{}')
        selected=media.Selected('contact',child.canonical(self.src),1,'text','fresh')
        args={'recipient':'contact','conversation_ref':'contact','account':'account','source':self.src,'text':'draft'}
        grant=Permit(once.source_request_id(self.scope,self.src),'douyin.media_reply',args,scope='scope')
        with patch.object(media,'prepare_reply') as prepare,patch.object(ownership,'Fence') as fence:
            with self.assertRaises(TargetUnavailable):media.dispatch_reply(self.work,self.scope,Mock(),{'stable':True,'device_id':'device'},selected,grant,verify_identity=Mock())
            prepare.assert_not_called();fence.assert_not_called()

    def test_explicit_prepared_quarantine_close_never_asserts_delivery(self):
        row=self.make();closed=child.manual_close(self.work,row,reviewed=True)
        self.assertEqual(closed['state'],'manual_closed');self.assertIsNone(closed['receipt_source']);self.assertIsNone(child.active(self.work,self.scope))
        with self.assertRaises(TargetUnavailable):self.make()

    def test_forged_identity_source_or_generation_rejected(self):
        for changes in ({'source':source(NEW)},{'reply_text':'tampered'},{'parent_source':source(NEW)},{'consent_epoch':'bad'},{'policy_digest':'bad'}):
            with self.assertRaises(TargetUnavailable):self.make(**changes)
        row=self.make()
        for mutation in ({'device':'foreign'},{'seq':2},{'source':source(NEW)},{'reply_text':'fake'}):
            with self.assertRaises(TargetUnavailable):self.submit({**row,**mutation})
        self.assertEqual(child.active(self.work,self.scope),row)
        sub=self.submit(row)
        with self.assertRaises(TargetUnavailable):child.cancel_prepared(self.work,sub,known_unsent=True)
        self.assertEqual(child.active(self.work,self.scope),sub)
if __name__=='__main__':unittest.main()
