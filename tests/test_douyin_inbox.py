import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from console_device import fixture_phone,fixture_actions
from phoneflow.console import social_comments as inbox,public_interaction as pub
from phoneflow.console.catalog import RequestError
from phoneflow.runner import Action


class DouyinInboxTests(unittest.TestCase):
    def setUp(self):
        self.work=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.app,self.registry=fixture_phone(self,self.work)
        self.addCleanup(self.wait)

    def wait(self):
        until=time.monotonic()+6
        while self.app.busy and time.monotonic()<until:time.sleep(.02)
        self.assertFalse(self.app.busy)

    def sample(self,platform="douyin"):
        preset=platform+"_feedback"
        self.registry.return_value=fixture_actions(preset)
        rid=self.app.start({"preset":preset,"device":"test","params":{"keyword":"城市骑行" if platform=="douyin" else "城市通勤","posts":1,"threads":1}})["run_id"]
        self.wait()
        return {"source_run":rid,"device":"test"}

    def test_list_is_read_only_and_isolated(self):
        body=self.sample();xhs=self.sample("xhs")
        with patch.object(self.app,"_enqueue",side_effect=AssertionError("phone action")):
            result=inbox.listing(self.app,body)
            self.assertEqual(result["scope"],"saved_public_comments")
            self.assertTrue(result["entries"])
            self.assertTrue(all(r["status"]=="pending" for r in result["entries"]))
            self.assertEqual(len({r["key"] for r in result["entries"]}),len(result["entries"]))
            for invalid in (xhs,{**body,"platform":"xhs"},{**body,"device":"other"},{**body,"offset":-1}):
                with self.assertRaises(RequestError):inbox.listing(self.app,invalid)

    def test_disposition_restore_and_draft(self):
        body=self.sample();row=inbox.listing(self.app,body)["entries"][0]
        request={**body,"platform":"douyin","kind":"reply","ref":row["ref"],"comment_id":row["id"]}
        self.assertEqual(pub.get(self.app,request)["key"],row["key"])
        draft=pub.save(self.app,{**request,"revision":None,"text":"测试草稿"})
        current=inbox.listing(self.app,body)["entries"][0]
        self.assertEqual(current["status"],"draft")
        args={**request,"revision":draft["revision"],"expected_status":"draft","disposition":"human"}
        self.assertEqual(inbox.disposition(self.app,args)["status"],"human")
        with self.assertRaises(RequestError):inbox.disposition(self.app,args)
        with self.assertRaises(RequestError):pub.start(self.app,{**request,"revision":draft["revision"],"text":"测试草稿","confirm":True})
        self.assertEqual(inbox.disposition(self.app,{**args,"expected_status":"human","disposition":"pending"})["status"],"draft")
        self.assertEqual(pub.get(self.app,request)["text"],"测试草稿")

    def test_submission_is_never_requeued(self):
        body=self.sample();row=inbox.listing(self.app,body)["entries"][0]
        request={**body,"platform":"douyin","kind":"reply","ref":row["ref"],"comment_id":row["id"]}
        draft=pub.save(self.app,{**request,"revision":None,"text":"测试回复"})
        calls=[]; self.registry.return_value={"douyin.reply":Action(lambda ctx,**kw:lambda:calls.append(kw),publish=True,device=True)}
        with patch("phoneflow.ownership.enroll",return_value="scope"),patch("phoneflow.ownership.Fence.available",return_value=True):
            rid=pub.start(self.app,{**request,"revision":draft["revision"],"text":"测试回复","confirm":True})["run_id"]
            self.wait()
            self.assertEqual(pub.status(self.app,{"device":"test","id":rid})["send_state"],"submitted")
            self.assertEqual(inbox.listing(self.app,body)["entries"][0]["status"],"submitted")
            with self.assertRaises(RequestError):inbox.disposition(self.app,{**request,"revision":draft["revision"],"expected_status":"submitted","disposition":"pending"})
            with self.assertRaises(RequestError):pub.start(self.app,{**request,"revision":draft["revision"],"text":"测试回复","confirm":True})
        self.assertEqual(len(calls),1)

    def test_duplicate_and_ambiguous_report_rows(self):
        body=self.sample();report=inbox.report_for(self.app,body)
        row=report[4]["rows"][0]; report[4]["rows"] += [dict(row),dict(row,text="另一个内容")]
        with patch.object(inbox,"report_for",return_value=report):
            result=inbox.listing(self.app,body)
        self.assertEqual(result["unavailable_on_page"],1)
        self.assertFalse(any(r["id"]==row["id"] and r["ref"]==row["post_ref"] for r in result["entries"]))

    def test_xhs_isolated_worklist_and_hold(self):
        dy=self.sample(); xhs=self.sample("xhs")
        before=inbox.listing(self.app,dy,"douyin")["entries"][0]
        row=inbox.listing(self.app,xhs,"xhs")["entries"][0]
        self.assertNotEqual(row["key"],before["key"]);self.assertEqual(row["platform"],"xhs")
        with self.assertRaises(RequestError):inbox.listing(self.app,xhs,"douyin")
        with self.assertRaises(RequestError):inbox.listing(self.app,dy,"xhs")
        req={**xhs,"platform":"xhs","kind":"reply","ref":row["ref"],"comment_id":row["id"]}
        draft=pub.save(self.app,{**req,"revision":None,"text":"小红书测试草稿"})
        held=inbox.disposition(self.app,{**req,"revision":draft['revision'],"expected_status":"draft","disposition":"ignored"},"xhs")
        self.assertEqual(held['status'],'ignored')
        with self.assertRaises(RequestError):pub.start(self.app,{**req,"revision":draft['revision'],"text":draft['text'],"confirm":True})
        self.assertEqual(inbox.listing(self.app,dy,"douyin")["entries"][0]["status"],"pending")
        restored=inbox.disposition(self.app,{**req,"revision":draft['revision'],"expected_status":"ignored","disposition":"pending"},"xhs")
        self.assertEqual(restored['status'],'draft')

    def test_stale_discussion_draft_cannot_send(self):
        body=self.sample(); row=inbox.listing(self.app,body)["entries"][0]
        req={**body,"platform":"douyin","kind":"reply","ref":row["ref"],"comment_id":row["id"]}
        draft=pub.save(self.app,{**req,"revision":None,"text":"旧回复"})
        report=pub.archive.snapshot(self.work,body['source_run'])
        target=next(r for r in report['data']['rows'] if r['id']==row['id'] and r['post_ref']==row['ref'])
        target['parent_id']='different-parent'
        with patch.object(pub.archive,'snapshot',return_value=report):
            self.assertTrue(pub.get(self.app,req)['context_stale'])
            with self.assertRaises(RequestError):pub.start(self.app,{**req,"revision":draft['revision'],"text":draft['text'],"confirm":True})
            new=pub.save(self.app,{**req,"revision":draft['revision'],"text":"重新核对后的回复"})
            self.assertFalse(new['context_stale']);self.assertNotEqual(new['revision'],draft['revision'])

    def test_old_unbound_draft_preserved_and_must_be_reconfirmed(self):
        body=self.sample('xhs');row=inbox.listing(self.app,body,'xhs')['entries'][0]
        req={**body,'platform':'xhs','kind':'reply','ref':row['ref'],'comment_id':row['id']}
        old=pub.save(self.app,{**req,'revision':None,'text':'已有草稿'})
        with pub.drafts(self.work) as db:db.execute('UPDATE drafts SET source_context=NULL WHERE key=?',(row['key'],))
        current=pub.get(self.app,req);self.assertTrue(current['context_stale']);self.assertEqual(current['text'],'已有草稿')
        with self.assertRaises(RequestError):pub.start(self.app,{**req,'revision':old['revision'],'text':'已有草稿','confirm':True})
        renewed=pub.save(self.app,{**req,'revision':old['revision'],'text':'已有草稿'});self.assertFalse(renewed['context_stale']);self.assertNotEqual(renewed['revision'],old['revision'])

    def test_codex_bridge_backlog_and_dispose_are_local(self):
        from phoneflow import public_reply
        from contextlib import redirect_stdout
        import io,json
        body=self.sample('xhs')
        base=['public_reply','backlog','--device','test','--run',body['source_run'],'--platform','xhs']
        out=io.StringIO()
        with patch.object(public_reply,'Console',return_value=self.app),patch('sys.argv',base),redirect_stdout(out):public_reply.main()
        result=json.loads(out.getvalue());row=result['entries'][0]
        self.assertEqual(result['platform'],'xhs');self.assertEqual(row['status'],'pending')
        out=io.StringIO();args=[*base[:1],'dispose',*base[2:],'--ref',row['ref'],'--comment-id',row['id'],'--disposition','ignored','--expected-status','pending']
        with patch.object(public_reply,'Console',return_value=self.app),patch('sys.argv',args),redirect_stdout(out):public_reply.main()
        self.assertEqual(json.loads(out.getvalue())['status'],'ignored')
