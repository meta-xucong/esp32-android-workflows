import tempfile
import unittest
from pathlib import Path
from threading import Lock
from types import SimpleNamespace
from unittest.mock import Mock,patch
from phoneflow.console import social_private,remote_status
from phoneflow.console.catalog import RequestError
from phoneflow.storage import open_store
from phoneflow import social_private_once as once
from phoneflow.adapters.social_identity import ContactProof

BIND={'stable':True,'device_id':'device1','revision':'r1'}
class PrivateConsoleTests(unittest.TestCase):
    def setUp(self):
        self.work=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.app=SimpleNamespace(work=self.work,devices={'A':None,'B':None},device_labels={'A':'A'},busy={},lock=Lock(),social_jobs={},social_last={},access=Mock())
        self.app.access.ready.return_value=BIND
        with open_store(self.work):pass
    @patch('phoneflow.console.social_private.binding',return_value=BIND)
    @patch('phoneflow.console.social_private.Thread')
    def test_explicit_bind_and_remote_stop_only_exact_device(self,thread,binding):
        body={'device':'A','platform':'xhs','name':'known','authorized':False,'test':True}
        with self.assertRaises(RequestError):social_private.start(self.app,body,'bind')
        body['authorized']=True;result=social_private.start(self.app,body,'bind');rid=result['run_id']
        rows=remote_status.view(self.app)['active'];self.assertEqual(rows[0]['platform'],'xhs');self.assertTrue(rows[0]['can_stop']);self.assertFalse(rows[0]['detail_available'])
        with self.assertRaises(RequestError):remote_status.stop(self.app,{'device':'B','run_id':rid})
        self.assertEqual(remote_status.stop(self.app,{'device':'A','run_id':rid})['status'],'stop_requested');self.assertTrue(self.app.social_jobs[rid]['stop'].is_set())
        self.assertEqual(remote_status.view(self.app)['active'][0]['status'],'stop_requested')
    @patch('phoneflow.console.social_private.binding',return_value=BIND)
    @patch('phoneflow.console.social_private.once.run',return_value={'status':'completed','results':[]})
    @patch('phoneflow.console.social_private.Thread')
    def test_authorized_once_worker_and_no_contact_guard(self,thread,run,binding):
        body={'device':'A','platform':'douyin','send':True}
        with self.assertRaises(RequestError):social_private.start(self.app,body,'once')
        once.save_contact(self.work,'douyin','A',BIND,ContactProof('douyin','own','contact','known',()),authorized=True,test=True)
        def immediate(**kw):
            return Mock(start=kw['target'])
        thread.side_effect=immediate
        result=social_private.start(self.app,body,'once');run.assert_called_once();self.assertTrue(run.call_args.kwargs['send']);self.assertFalse(self.app.busy)
        status=social_private.view(self.app,{'device':'A','platform':'douyin'});self.assertEqual(status['job']['status'],'completed');self.assertEqual(status['job']['run_id'],result['run_id'])
        self.assertNotIn('stop',status['job'])
    @patch('phoneflow.console.social_private.binding',return_value=BIND)
    @patch('phoneflow.console.social_private.Thread')
    def test_busy_exclusion_and_no_hidden_contacts(self,thread,binding):
        self.app.busy['A']={'run_id':'old','device':'A'}
        with self.assertRaises(RequestError):social_private.start(self.app,{'device':'A','platform':'xhs','name':'known','authorized':True,'test':False},'bind')
        thread.assert_not_called()
        once.save_contact(self.work,'douyin','A',BIND,ContactProof('douyin','own','contact','known',()),authorized=True)
        self.assertFalse(social_private.view(self.app,{'device':'A','platform':'xhs'})['contacts'])
        self.assertEqual(social_private.revoke(self.app,{'device':'A','platform':'douyin','account':'own','contact':'contact'})['revoked'],1)
        self.assertFalse(social_private.view(self.app,{'device':'A','platform':'douyin'})['contacts'][0]['enabled'])


    @patch('phoneflow.console.social_private.binding',return_value=BIND)
    def test_contact_hold_is_independent_and_resume_requires_idle(self,binding):
        from phoneflow import social_media_reply as media
        dy=once.save_contact(self.work,'douyin','A',BIND,ContactProof('douyin','own','contact','known',()),authorized=True)
        xhs=once.save_contact(self.work,'xhs','A',BIND,ContactProof('xhs','own','contact','known',()),authorized=True)
        body={'device':'A','platform':'douyin','account':'own','contact':'contact','held':True}
        self.app.busy['A']={'run_id':'active','device':'A'}
        self.assertEqual(social_private.hold(self.app,body),{'held':True})
        self.assertFalse(once.still_allowed(self.work,dy));self.assertTrue(once.still_allowed(self.work,xhs))
        with self.assertRaises(RequestError):social_private.hold(self.app,{**body,'held':False})
        self.app.busy.clear()
        media.remember_unread(self.work,dy.scope,1,identity_verified=True)
        media.mark(self.work,dy.scope,'media_review','[]','{"types":["voice","file"]}')
        row=social_private.view(self.app,{'device':'A','platform':'douyin'})['contacts'][0]
        self.assertEqual(row['review_types'],['voice','file'])
        self.assertEqual(social_private.hold(self.app,{**body,'held':False}),{'held':False})
        self.assertEqual(media.get_pending(self.work,dy.scope)['status'],'needs_review')
        self.assertFalse(once.still_allowed(self.work,dy))
        self.assertTrue(once.still_allowed(self.work,once.contacts(self.work,'douyin',BIND)[0]))
        with self.assertRaises(RequestError):social_private.hold(self.app,{**body,'contact':'unknown'})

    @patch('phoneflow.console.social_private.binding',return_value=BIND)
    @patch('phoneflow.console.social_private.Thread')
    def test_confirmed_attachment_material_has_exact_revision_and_no_send(self,thread,binding):
        from phoneflow import social_media_reply as media,social_attachment_review as attachment
        import json
        item=once.save_contact(self.work,'xhs','A',BIND,ContactProof('xhs','own','contact','known',()),authorized=True)
        source=json.dumps([['operator','text','earlier','','',False],['customer','voice','语音','','',False]])
        media.remember_unread(self.work,item.scope,1,identity_verified=True)
        media.mark(self.work,item.scope,'media_review',source,'{"types":["voice"]}')
        row=social_private.view(self.app,{'device':'A','platform':'xhs'})['contacts'][0]
        self.assertEqual(row['review_choices'],[{'number':1,'kind':'voice','source':'manual_transcript'}])
        self.assertEqual(row['review_ref'],attachment.review_ref(source,item.scope,media.get_pending(self.work,item.scope)['updated']))
        thread.side_effect=lambda **kw:Mock(start=kw['target'])
        supplied=[{'number':1,'kind':'voice','source':'manual_transcript','text':'已试听的内容','confirmed':True}]
        with patch.object(attachment,'draft_confirmed_attachments',return_value={'status':'drafted','text':'draft','coverage':'confirmed_manual_only','unresolved_types':['file']}) as draft:
            social_private.start(self.app,{'device':'A','platform':'xhs','account':'own','contact':'contact','supplied':supplied,'review_ref':row['review_ref']},'preview')
            self.assertEqual(draft.call_args.kwargs['expected_source'],row['review_ref'])
        job=social_private.view(self.app,{'device':'A','platform':'xhs'})['preview_job']
        self.assertEqual(job['status'],'partial')
        self.assertEqual(job['result']['text'],'draft')

    @patch('phoneflow.console.social_private.binding',return_value=BIND)
    @patch('phoneflow.console.social_private.Thread')
    def test_wrong_work_directory_reports_ownership_not_offline(self,thread,binding):
        from phoneflow.ownership import OwnershipConflict
        thread.side_effect=lambda **kw:Mock(start=kw['target'])
        with patch.object(once,'bind',side_effect=OwnershipConflict):
            social_private.start(self.app,{'device':'A','platform':'xhs','name':'known','authorized':True,'test':True},'bind')
        job=social_private.view(self.app,{'device':'A','platform':'xhs'})['job']
        self.assertEqual(job['status'],'failed')
        self.assertEqual(job['result']['cause'],'ownership_conflict')
        self.assertFalse(self.app.busy)

    @patch('phoneflow.console.social_private.binding',return_value=BIND)
    @patch('phoneflow.console.social_private.Thread')
    def test_manual_owner_interference_returns_readable_pause(self,thread,binding):
        from phoneflow.device.commands import PhoneOwnerActive
        once.save_contact(self.work,'douyin','A',BIND,ContactProof('douyin','own','contact','known',()),authorized=True)
        thread.side_effect=lambda **kw:Mock(start=kw['target'])
        with patch('phoneflow.console.social_private.once.run',side_effect=PhoneOwnerActive):
            social_private.start(self.app,{'device':'A','platform':'douyin','send':True},'once')
        job=social_private.view(self.app,{'device':'A','platform':'douyin'})['job']
        self.assertEqual(job['status'],'interrupted')
        self.assertIn('人工操作',job['result']['reason'])
        self.assertFalse(self.app.busy)

    @patch('phoneflow.console.social_private.binding',return_value=BIND)
    @patch('phoneflow.console.social_private.Thread')
    def test_notice_and_image_preview_are_separate_read_only_jobs(self,thread,binding):
        thread.side_effect=lambda **kw:Mock(start=kw['target'])
        body={'device':'A','platform':'xhs'}
        with patch('phoneflow.social_notifications.scan',return_value={'status':'empty','count':0,'returned_to_inbox':True}) as notice:
            with self.assertRaises(RequestError):social_private.start(self.app,{**body,'send':True},'notice')
            social_private.start(self.app,body,'notice');notice.assert_called_once()
        data=social_private.view(self.app,body)
        self.assertIsNone(data['job']);self.assertEqual(data['notice_job']['result']['count'],0)
        once.save_contact(self.work,'xhs','A',BIND,ContactProof('xhs','own','contact','known',()),authorized=True)
        with patch('phoneflow.social_attachment_review.draft_image',return_value={'status':'drafted','text':'fixture'}) as preview:
            with self.assertRaises(RequestError):social_private.start(self.app,{**body,'account':'own','contact':'other'},'preview')
            with self.assertRaises(RequestError):social_private.start(self.app,{**body,'account':'own','contact':'contact','send':True},'preview')
            social_private.start(self.app,{**body,'account':'own','contact':'contact'},'preview')
            preview.assert_called_once()
        data=social_private.view(self.app,body)
        self.assertIsNone(data['job']);self.assertEqual(data['preview_job']['result']['text'],'fixture')


    def test_readonly_notice_reconnects_once_on_same_device(self):
        from phoneflow.device.commands import DeviceOffline
        from threading import Event
        self.app.access.status.side_effect=['offline','ready']
        stop=Mock(spec=Event);stop.wait.return_value=False
        progress=Mock()
        with patch('phoneflow.social_notifications.scan',side_effect=[DeviceOffline,{'status':'empty'}]) as scan:
            result=social_private.scan_notice_with_reconnect(self.app,'xhs','A',stop=stop,progress=progress,expected_binding=BIND)
        self.assertEqual(result['status'],'empty');self.assertEqual(scan.call_count,2)
        self.app.access.ready.assert_called_once_with('A',original=BIND,stop=stop)
        self.assertEqual(scan.call_args.kwargs['expected_binding'],BIND)

    def test_readonly_notice_does_not_retry_different_device_or_stop(self):
        from phoneflow.device.commands import DeviceOffline,StopRequested
        from threading import Event
        stop=Mock(spec=Event);stop.wait.return_value=True
        with patch('phoneflow.social_notifications.scan',side_effect=DeviceOffline) as scan:
            with self.assertRaises(StopRequested):social_private.scan_notice_with_reconnect(self.app,'xhs','A',stop=stop,progress=Mock(),expected_binding=BIND)
            scan.assert_called_once()
        stop.wait.return_value=False;self.app.access.status.return_value='ready';self.app.access.ready.return_value={'stable':True,'device_id':'other','revision':'r2'}
        with patch('phoneflow.social_notifications.scan',side_effect=DeviceOffline) as scan:
            with self.assertRaises(RequestError):social_private.scan_notice_with_reconnect(self.app,'xhs','A',stop=stop,progress=Mock(),expected_binding=BIND)
            scan.assert_called_once()

    def test_interrupted_reason_reports_connection_or_call_without_replay(self):
        from phoneflow.device.commands import DeviceOffline,PhoneCallActive,StopRequested,BudgetExpired
        from phoneflow.console.access import AccessError
        for exc,cause,text in [(DeviceOffline(),'offline','连接已断开'),(PhoneCallActive(),'call','通话'),(StopRequested(),'cancelled','已停止'),(BudgetExpired(),'budget','时限'),(AccessError('manual','test'),'manual','解锁')]:
            result=social_private.interrupted_reason(exc)
            self.assertEqual(result['cause'],cause);self.assertIn(text,result['reason']);self.assertIn('不会重发',result['reason'])

    def test_permanent_disconnect_waits_only_six_times_and_never_replays_write(self):
        from phoneflow.device.commands import DeviceOffline
        from threading import Event
        stop=Mock(spec=Event);stop.wait.return_value=False;self.app.access.status.return_value='offline'
        with patch('phoneflow.social_notifications.scan',side_effect=DeviceOffline) as scan:
            with self.assertRaises(DeviceOffline):social_private.scan_notice_with_reconnect(self.app,'xhs','A',stop=stop,progress=Mock(),expected_binding=BIND)
            scan.assert_called_once();self.assertEqual(stop.wait.call_count,6)
        once.save_contact(self.work,'douyin','A',BIND,ContactProof('douyin','own','contact','known',()),authorized=True)
        with patch('phoneflow.console.social_private.binding',return_value=BIND),patch('phoneflow.console.social_private.Thread',side_effect=lambda **kw:Mock(start=kw['target'])),patch('phoneflow.console.social_private.once.run',side_effect=DeviceOffline) as run:
            social_private.start(self.app,{'device':'A','platform':'douyin','send':True},'once')
            run.assert_called_once();self.assertFalse(self.app.busy)
            job=social_private.view(self.app,{'device':'A','platform':'douyin'})['job'];self.assertEqual(job['result']['cause'],'offline')
