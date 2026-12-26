"""M77 exact product HTTP route; mocked model transport never sends any data."""
import base64,json,os,queue,tempfile,time,unittest
from pathlib import Path
from threading import Event
from unittest.mock import patch
from tests import test_m75_local_audio as fixture
from phoneflow import local_audio_review as a,codex_native_media as n,social_media_reply as media

ROUTE=n.Route(Path('fixture.exe'),'gpt-6.3-astra','a'*64)
RESULT={'speech':'fixture speech','visual':[],'limits':'partial'}

class NativeTests(unittest.TestCase):
    setUp=fixture.AudioTests.setUp
    call=fixture.AudioTests.call
    body=fixture.AudioTests.body
    scope=fixture.AudioTests.scope
    wait=fixture.AudioTests.wait
    def native(self,**kw):
        return self.body(processor='codex',native_confirmed=True,route_ref=ROUTE.fingerprint,**kw)

    def test_native_one_receipt_and_parent_isolation(self):
        entered=Event();release=Event()
        def fake(route,data,abort,*,frames,before_submit):
            before_submit();entered.set();release.wait(3);return dict(RESULT)
        with patch.object(n,'route',return_value=ROUTE),patch.object(n,'request',side_effect=fake) as run,patch.object(a,'recognize') as local:
            p=media.get_pending(self.work,self.items['xhs'].scope)
            code,job=self.call('social-local-audio-start',self.native());self.assertEqual(code,200)
            try:
                self.assertTrue(entered.wait(3))
                self.assertEqual(self.call('social-local-audio-start',self.native())[1]['id'],job['id'])
                media.review_followup(self.work,self.items['xhs'].scope,p,{'types':['voice'],'followup_pending':True})
            finally:release.set()
            result=self.wait(job['id']);self.assertEqual(result['state'],'completed');self.assertEqual(result['processor'],'codex')
            self.assertEqual(result['result'],'fixture speech');self.assertEqual(run.call_count,1);local.assert_not_called()
            with a.db(self.work) as c:
                row=a.row_for(c,job['id']);self.assertIsNone(row['pcm']);self.assertEqual(row['native_sent'],1)
                self.assertEqual(c.execute('SELECT count(*) FROM native_attempts').fetchone()[0],1)
            p2=media.get_pending(self.work,self.items['xhs'].scope)
            self.assertEqual((p2['source'],p2['review_epoch'],p2['status']),(p['source'],p['review_epoch'],'media_review'))
            self.assertEqual(self.app.busy,{'A':{'run_id':'phone-job'}});self.app.access.assert_not_called()
            with patch.object(n,'route',return_value=None):self.assertEqual(self.call('social-local-audio-status',query=self.scope(job['id']))[0],400)

    def test_unknown_not_replayed_even_after_history_prune(self):
        def fake(route,data,abort,*,frames,before_submit):
            before_submit();raise n.Rejected
        with patch.object(n,'route',return_value=ROUTE),patch.object(n,'request',side_effect=fake) as run,patch.object(a,'recognize') as local:
            _,job=self.call('social-local-audio-start',self.native());self.assertEqual(self.wait(job['id'])['state'],'native_unknown')
            self.assertEqual(self.call('social-local-audio-start',self.native())[1]['id'],job['id'])
            with a.db(self.work,True) as c:c.execute('DELETE FROM jobs WHERE id=?',(job['id'],))
            self.assertEqual(self.call('social-local-audio-start',self.native())[0],400)
            self.assertEqual(run.call_count,1);local.assert_not_called()

    def test_same_canonical_audio_metadata_not_replayed(self):
        calls=[]
        def fake(route,data,abort,*,frames,before_submit):
            before_submit();calls.append(data);raise n.Rejected
        with patch.object(n,'route',return_value=ROUTE),patch.object(n,'request',side_effect=fake):
            _,job=self.call('social-local-audio-start',self.native());self.assertEqual(self.wait(job['id'])['state'],'native_unknown')
            b=self.native();b['audio']=base64.b64encode(base64.b64decode(b['audio'])+b'ignored metadata').decode()
            _,other=self.call('social-local-audio-start',b);self.assertEqual(self.wait(other['id'])['state'],'native_unknown')
            self.assertEqual(len(calls),1)

    def test_existing_local_result_not_relabelled_or_resubmitted(self):
        with patch.object(a,'recognize',return_value='local original'):
            _,job=self.call('social-local-audio-start',self.body());self.assertEqual(self.wait(job['id'])['processor'],'local')
        with patch.object(n,'route',return_value=ROUTE),patch.object(n,'request') as native:
            _,same=self.call('social-local-audio-start',self.native());self.assertEqual(same['id'],job['id']);self.assertEqual(same['processor'],'local');self.assertTrue(same['reused']);native.assert_not_called()

    def test_pre_submit_unavailable_allows_local_fallback(self):
        with patch.object(n,'route',return_value=ROUTE),patch.object(n,'request',side_effect=n.Unavailable),patch.object(a,'recognize',return_value='fallback') as local:
            _,job=self.call('social-local-audio-start',self.native());r=self.wait(job['id'])
            self.assertEqual((r['state'],r['processor'],r['result']),('completed','local','fallback'))
            self.assertEqual(local.call_count,1)
            with a.db(self.work) as c:self.assertEqual(c.execute('SELECT count(*) FROM native_attempts').fetchone()[0],0)

    def test_false_result_without_submission_and_stale_consent(self):
        with patch.object(n,'route',return_value=ROUTE),patch.object(n,'request',return_value=RESULT) as run,patch.object(a,'recognize') as local:
            for changes in ({'native_confirmed':False},{'route_ref':'wrong'}):
                b=self.native();b.update(changes);self.assertEqual(self.call('social-local-audio-start',b)[0],400)
            _,job=self.call('social-local-audio-start',self.native());r=self.wait(job['id'])
            self.assertEqual(r['state'],'native_unknown');self.assertIsNone(r['result']);self.assertEqual(run.call_count,1);local.assert_not_called()

    def test_revoke_while_native_waiting_never_fallback(self):
        entered=Event();release=Event()
        def fake(route,data,abort,*,frames,before_submit):
            before_submit();entered.set();release.wait(3);raise n.Rejected
        with patch.object(n,'route',return_value=ROUTE),patch.object(n,'request',side_effect=fake),patch.object(a,'recognize') as local:
            _,job=self.call('social-local-audio-start',self.native())
            try:
                self.assertTrue(entered.wait(3))
                self.assertEqual(self.call('social-local-audio-cancel',self.scope(job['id']))[1]['state'],'cancel_requested')
            finally:release.set()
            self.assertEqual(self.wait(job['id'])['state'],'native_unknown');local.assert_not_called()

class ContractTests(unittest.TestCase):
    @unittest.skipUnless(os.name=='nt','official Windows installed binary path')
    def test_capability_explicit_unsupported_and_model_change(self):
        from types import SimpleNamespace
        from phoneflow.assistant import model
        with tempfile.TemporaryDirectory() as td:
            home=Path(td);codex=home/'.codex';codex.mkdir()
            (codex/'config.toml').write_text('model="audio-model"\nmodel_provider="openai"')
            (codex/'auth.json').write_text('fixture—not authentication')
            def catalog(modalities):
                (codex/'models_cache.json').write_text(json.dumps({'identity':'fixture','models':[{'slug':'audio-model','supported_in_api':True,'visibility':'list','input_modalities':modalities},{'slug':'text-model','supported_in_api':True,'visibility':'list','input_modalities':['text']}]}))
            catalog(['text','audio','image'])
            pkg=home/'AppData/Roaming/npm/node_modules/@openai/codex';exe=pkg/'node_modules/@openai/codex-win32-x64/vendor/x86_64-pc-windows-msvc/bin/codex.exe'
            exe.parent.mkdir(parents=True);exe.write_bytes(b'not executable fixture');(pkg/'package.json').write_text(json.dumps({'name':'@openai/codex','version':'fixture'}))
            model.save_settings(home,{'provider':'harness','endpoint':'local://harness','model':'Dot / Codex 当前会话','allow_private':True})
            with patch.object(n.Path,'home',return_value=home),patch.dict(os.environ,{k:'' for k in ('OPENAI_BASE_URL','OPENAI_API_KEY','CODEX_API_KEY','CODEX_HOME')}):
                route=n.route(home);self.assertEqual(route.model_id,'audio-model')
                catalog(['text','audio']);self.assertNotEqual(n.route(home).fingerprint,route.fingerprint)
                catalog(['text']);self.assertIsNone(n.route(home))
                catalog(['text','audio']);model.save_settings(home,{'provider':'harness','endpoint':'local://harness','model':'text-model','allow_private':True})
                self.assertIsNone(n.route(home))
                model.save_settings(home,{'provider':'harness','endpoint':'local://harness','model':'audio-model','allow_private':False})
                self.assertIsNone(n.route(home))
    def test_strict_shape(self):
        self.assertEqual(n.validate_response(RESULT,0),RESULT)
        for bad in ({**RESULT,'extra':1},{**RESULT,'visual':['one']},{**RESULT,'speech':True},{**RESULT,'speech':''},{**RESULT,'limits':'x'*401}):
            with self.subTest(bad=bad),self.assertRaises(n.Rejected):n.validate_response(bad,0)
    def test_protocol_turn_correlation(self):
        for mode in ('normal','no_ack','foreign_item','foreign_complete','duplicate_ack','wrong_attachment','unknown_item'):
            with self.subTest(mode=mode):
                q=queue.Queue()
                class Pipe:
                    def readline(self,size):
                        val=q.get(timeout=5)
                        return '' if val is None else json.dumps(val)+'\n'
                    def write(self,line):
                        m=json.loads(line);i=m.get('id');method=m.get('method')
                        def out(v):q.put(v)
                        def reply(r):out({'id':i,'result':r})
                        if method=='initialize':reply({})
                        elif method=='account/read':reply({'account':{'type':'chatgpt','email':'synthetic'},'requiresOpenaiAuth':True,'userId':'fixture'})
                        elif method=='thread/start':reply({'model':ROUTE.model_id,'modelProvider':'openai','thread':{'id':'th'}})
                        elif method=='turn/start':
                            if mode!='no_ack':reply({'turn':{'id':'tu'}})
                            if mode=='duplicate_ack':reply({'turn':{'id':'tu'}})
                            if mode=='unknown_item':out({'method':'item/completed','params':{'threadId':'th','turnId':'tu','item':{'type':'futureToolCall'}}})
                            content=m['params']['input']
                            if mode=='wrong_attachment':content[-1]['path']='different.wav'
                            for k,v in [('userMessage',{'content':content}),('agentMessage',{'text':json.dumps(RESULT)})]:
                                out({'method':'item/completed','params':{'threadId':'th','turnId':'foreign' if mode=='foreign_item' else 'tu','item':{'type':k,**v}}})
                            out({'method':'turn/completed','params':{'threadId':'th','turn':{'id':'foreign' if mode=='foreign_complete' else 'tu','status':'completed'}}})
                        return len(line)
                    def flush(self):pass
                    def close(self):q.put(None)
                class Proc:
                    def __init__(self,*a,**kw):self.stdin=Pipe();self.stdout=self.stdin
                    def wait(self,timeout):return 0
                with patch.object(n.subprocess,'Popen',Proc):
                    if mode=='normal':self.assertEqual(n.request(ROUTE,b'fixture',lambda:False),RESULT)
                    else:
                        with self.assertRaises(n.Rejected):n.request(ROUTE,b'fixture',lambda:False)

    def test_owned_header(self):
        self.assertTrue(a.owned_video.header(b'0000ftyp1234'))
        for bad in (b'0000evil1234',b'0000ftyp',b'0'*(a.owned_video.MAX_VIDEO_BYTES+1),'path.mp4'):
            self.assertFalse(a.owned_video.header(bad))

if __name__=='__main__':unittest.main()
