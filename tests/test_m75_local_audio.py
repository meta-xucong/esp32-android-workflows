"""M75 local-only audio queue: exact product HTTP entry, no native device."""
import base64,io,json,tempfile,time,unittest,wave
from pathlib import Path
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from threading import Event,Lock,Thread
from types import SimpleNamespace
from unittest.mock import Mock,patch
from phoneflow import local_audio_review as audio,social_private_once as once,social_media_reply as media,social_attachment_review as review
from phoneflow.adapters.social_identity import ContactProof
from phoneflow.console.__main__ import LocalHandler
from phoneflow.console import social_private
from phoneflow.publishing import TargetUnavailable

BIND={'stable':True,'device_id':'local-fixture','revision':'r1'}

def wav(value=101,rate=16000):
    b=io.BytesIO()
    with wave.open(b,'wb') as f:
        f.setparams((1,2,rate,0,'NONE','not compressed'));f.writeframes(value.to_bytes(2,'little',signed=True)*1600)
    return base64.b64encode(b.getvalue()).decode()

class AudioTests(unittest.TestCase):
    def setUp(self):
        self.work=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.app=SimpleNamespace(work=self.work,devices={'A':None},device_labels={'A':'A'},busy={'A':{'run_id':'phone-job'}},lock=Lock(),social_jobs={},social_last={},access=Mock())
        self.enterContext(patch.object(social_private,'binding',return_value=BIND))
        self.enterContext(patch.object(audio,'runtime_root',return_value=Path('test-runtime')))
        from phoneflow.device.queue import Foreground
        self.enterContext(patch.object(audio,'Foreground',side_effect=lambda identity:Foreground(identity,self.work/'.local'/'fixture-locks')))
        self.server=ThreadingHTTPServer(('127.0.0.1',0),LocalHandler);self.server.local=self.app
        self.thread=Thread(target=self.server.serve_forever,daemon=True);self.thread.start()
        self.addCleanup(self.server.server_close);self.addCleanup(self.server.shutdown)
        self.items={}
        for platform in ('xhs','douyin'):
            item=once.save_contact(self.work,platform,'A',BIND,ContactProof(platform,'own','peer','fixture',()),authorized=True)
            self.items[platform]=item
            p=json.dumps([['operator','text','old','','',False],['customer','voice','voice','','',False]])
            media.remember_unread(self.work,item.scope,1,identity_verified=True)
            media.mark(self.work,item.scope,'media_review',p,json.dumps({'types':['voice']}))
    def call(self,action,body=None,query=None):
        from urllib.parse import urlencode
        c=HTTPConnection('127.0.0.1',self.server.server_port,timeout=4)
        try:
            c.request('POST' if body is not None else 'GET','/api/'+action+('?' + urlencode(query) if query else ''),json.dumps(body).encode() if body is not None else None,{'X-PhoneFlow':'console','Content-Type':'application/json'})
            r=c.getresponse();return r.status,json.loads(r.read())
        finally:c.close()
    def body(self,platform='xhs',**kw):
        item=self.items[platform];p=media.get_pending(self.work,item.scope)
        return {'device':'A','platform':platform,'account':item.account,'contact':item.contact,'review_ref':audio.binding_ref(p,item),'number':1,'confirmed':True,'audio':wav(),**kw}
    def scope(self,rid,platform='xhs'):
        item=self.items[platform];return {'device':'A','platform':platform,'account':item.account,'contact':item.contact,'id':rid}
    def wait(self,rid,platform='xhs'):
        stop=time.monotonic()+5
        while time.monotonic()<stop:
            code,row=self.call('social-local-audio-status',query=self.scope(rid,platform));self.assertEqual(code,200)
            if row['state'] not in audio.ACTIVE:return row
            time.sleep(.02)
        self.fail('worker not ended')
    def test_http_two_platforms_lease_duplicate_and_parent_immutable(self):
        entered=Event();release=Event()
        def recognition(raw,duration,aborted):
            entered.set();self.assertTrue(release.wait(3));return 'local suggestion'
        with patch.object(audio,'recognize',side_effect=recognition) as run:
            source=media.get_pending(self.work,self.items['xhs'].scope)
            code,row=self.call('social-local-audio-start',self.body());self.assertEqual(code,200);self.assertTrue(entered.wait(3));rid=row['id']
            try:
                self.assertEqual(self.call('social-local-audio-start',self.body())[1]['id'],rid)
                self.assertEqual(self.call('social-local-audio-start',self.body('douyin'))[0],400)
                self.assertEqual(self.call('social-local-audio-status',query=self.scope(rid,'douyin'))[0],400)
                # Real durable M73 side metadata can advance without changing the old attachment generation.
                media.review_followup(self.work,self.items['xhs'].scope,source,{'types':['voice'],'followup_pending':True})
            finally:release.set()
            r=self.wait(rid);self.assertEqual(r['state'],'completed');self.assertEqual(r['result'],'local suggestion');self.assertEqual(run.call_count,1)
            x=media.get_pending(self.work,self.items['xhs'].scope);self.assertEqual(x['source'],source['source']);self.assertEqual(x['review_epoch'],source['review_epoch']);self.assertEqual(x['status'],'media_review')
        with patch.object(audio,'recognize',return_value='second'):
            code,row=self.call('social-local-audio-start',self.body('douyin'));self.assertEqual(code,200);self.assertEqual(self.wait(row['id'],'douyin')['result'],'second')
        self.assertEqual(self.app.busy,{'A':{'run_id':'phone-job'}});self.app.access.assert_not_called();self.app.access.ready.assert_not_called()
    def test_revocation_reenrollment_identical_parent_and_expiry(self):
        with patch.object(audio,'recognize',return_value='old'):
            code,row=self.call('social-local-audio-start',self.body());self.assertEqual(code,200);rid=row['id'];self.assertEqual(self.wait(rid)['state'],'completed')
        item=self.items['xhs'];p=media.get_pending(self.work,item.scope)
        # Exact same serialized parent after a new media hold is not same occurrence.
        media.mark(self.work,item.scope,'media_review',p['source'],p['evidence'])
        self.assertNotEqual(media.get_pending(self.work,item.scope)['review_epoch'],p['review_epoch'])
        with self.assertRaises(TargetUnavailable):media.review_followup(self.work,item.scope,p,{'types':['voice'],'followup_pending':True})
        self.assertEqual(self.call('social-local-audio-status',query=self.scope(rid))[0],400)
        with patch.object(audio,'Thread'):
            code,row=self.call('social-local-audio-start',self.body());self.assertEqual(code,200);self.assertNotEqual(row['id'],rid)
            with audio.db(self.work) as c:self.assertIsNone(audio.row_for(c,row['id'])['pcm']) # even before orphan expiry
            with audio.db(self.work,True) as c:c.execute('UPDATE jobs SET created=? WHERE id=?',(time.time()-audio.MAX_JOB_AGE-1,row['id']))
            self.assertEqual(self.wait(row['id'])['state'],'expired')
            with audio.db(self.work) as c:self.assertIsNone(audio.row_for(c,row['id'])['pcm'])
        once.revoke(self.work,'xhs',BIND,item.account,item.contact)
        self.assertEqual(self.call('social-local-audio-start',self.body())[0],400)
    def test_cancel_discards_late_output(self):
        entered=Event();release=Event()
        def fake(data,duration,abort):entered.set();release.wait(3);return 'late'
        with patch.object(audio,'recognize',side_effect=fake):
            code,row=self.call('social-local-audio-start',self.body());self.assertEqual(code,200);rid=row['id'];self.assertTrue(entered.wait(3))
            try:self.assertEqual(self.call('social-local-audio-cancel',self.scope(rid))[1]['state'],'cancel_requested')
            finally:release.set()
            val=self.wait(rid);self.assertEqual(val['state'],'cancelled');self.assertIsNone(val['result'])
            with audio.db(self.work) as c:self.assertIsNone(audio.row_for(c,rid)['pcm'])
    def test_reject_wrong_scope_claim_paths_malformed_silent_wrong_rate_and_stale_ref(self):
        with patch.object(audio,'Thread') as thread:
            for changes in ({'confirmed':False},{'confirmed':1},{'number':True},{'number':2},{'account':'other'},{'review_ref':'wrong'},{'audio':'D:/private.wav'},{'audio':wav(0)},{'audio':wav(rate=8000)},{'path':'D:/private.wav'},{'audio':None}):
                with self.subTest(changes=changes):self.assertEqual(self.call('social-local-audio-start',self.body(**changes))[0],400)
            thread.assert_not_called()
    def test_cpu_timeout_preserves_parent_and_accepts_explicit_same_file_retry(self):
        before=media.get_pending(self.work,self.items['xhs'].scope);body=self.body()
        with patch.object(audio,'recognize',side_effect=TimeoutError):
            code,job=self.call('social-local-audio-start',body);self.assertEqual(code,200)
            done=self.wait(job['id']);self.assertEqual(done['state'],'timed_out');self.assertIsNone(done['result'])
        with audio.db(self.work) as c:self.assertIsNone(audio.row_for(c,job['id'])['pcm'])
        self.assertEqual(before,media.get_pending(self.work,self.items['xhs'].scope))
        self.assertEqual(self.app.busy,{'A':{'run_id':'phone-job'}})
        with patch.object(audio,'recognize',return_value='local retry suggestion'):
            code,again=self.call('social-local-audio-start',body);self.assertEqual(code,200)
            self.assertNotEqual(again['id'],job['id']);self.assertEqual(self.wait(again['id'])['result'],'local retry suggestion')
        self.assertEqual(self.wait(job['id'])['state'],'timed_out')
        self.assertEqual(before,media.get_pending(self.work,self.items['xhs'].scope))
        self.assertEqual(self.app.busy,{'A':{'run_id':'phone-job'}})

    def test_thread_start_failure_releases_reservation_and_audio_blob(self):
        with patch.object(audio,'Thread') as thread:
            thread.return_value.start.side_effect=RuntimeError('fixture thread unavailable')
            self.assertEqual(self.call('social-local-audio-start',self.body())[0],400)
        with audio.db(self.work) as c:
            row=c.execute('SELECT state,pcm FROM jobs').fetchone();self.assertEqual(tuple(row),('failed',None))
        with patch.object(audio,'recognize',return_value='retry'):
            code,row=self.call('social-local-audio-start',self.body('douyin'));self.assertEqual(code,200);self.assertEqual(self.wait(row['id'],'douyin')['result'],'retry')

    def test_cpu_pipe_only_and_cancel_kills_recognizer(self):
        captured={}
        class Fake:
            def __init__(self,cmd,**kwargs):
                captured.update(cmd=cmd,kwargs=kwargs)
                self.stdin=io.BytesIO();self.returncode=None;self.killed=False
                target=Path(cmd[-1]);captured['target']=target
                self.assert_no_file=not (target.parent/'input.wav').exists()
            def poll(self):return self.returncode
            def kill(self):self.killed=True;self.returncode=-1
            def wait(self,timeout):return self.returncode
        fake=[]
        def launch(*a,**k):
            p=Fake(*a,**k);fake.append(p);return p
        checks=iter([False,True])
        with patch.object(audio,'verified_runtime',return_value=(self.work/'fixed.exe',self.work/'fixed.bin')),patch.object(audio.subprocess,'Popen',side_effect=launch):
            with self.assertRaises(TargetUnavailable):audio.recognize(b'audio bytes',1,lambda:next(checks,True))
        self.assertTrue(fake[0].killed);self.assertTrue(fake[0].assert_no_file);self.assertIn('--no-gpu',captured['cmd']);self.assertEqual(captured['cmd'][captured['cmd'].index('-f')+1],'-');self.assertEqual(captured['cmd'][captured['cmd'].index('-t')+1],'2');self.assertEqual(captured['kwargs']['stdin'],audio.subprocess.PIPE)
        self.assertFalse(captured['target'].parent.exists())
        with patch.object(audio,'verified_runtime',return_value=(self.work/'fixed.exe',self.work/'fixed.bin')),patch.object(audio.subprocess,'Popen',side_effect=launch),patch.object(audio,'MAX_RUNTIME',0):
            with self.assertRaises(TimeoutError):audio.recognize(b'audio bytes',1,lambda:False)
        self.assertTrue(fake[-1].killed)

    def test_legacy_migration_and_result_validation(self):
        # Missing generation in pre-M75 database becomes a stable unique token.
        import sqlite3
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);(root/'.local').mkdir();c=sqlite3.connect(root/'.local'/'social-media-pending.sqlite3')
            c.execute('CREATE TABLE pending(platform TEXT,device TEXT,account TEXT,conversation TEXT,status TEXT,unread INTEGER,source TEXT,evidence TEXT,updated TEXT, PRIMARY KEY(platform,device,account,conversation))')
            scope=('xhs','d','a','c');c.execute('INSERT INTO pending VALUES(?,?,?,?,?,?,?,?,?)',(*scope,'media_review',1,'old','{}','x'));c.commit();c.close()
            a=media.get_pending(root,scope);self.assertTrue(a['review_epoch']);self.assertEqual(a,media.get_pending(root,scope))
        p=self.work/'r.json';p.write_text(json.dumps({'transcription':[{'offsets':{'from':0,'to':60},'text':'ok'}]}));self.assertEqual(audio.result_text(p,1),'ok')
        for bad in (True,-1,1021):
            p.write_text(json.dumps({'transcription':[{'offsets':{'from':0,'to':bad},'text':'bad'}]}))
            with self.assertRaises(TargetUnavailable):audio.result_text(p,1)
if __name__=='__main__':unittest.main()
