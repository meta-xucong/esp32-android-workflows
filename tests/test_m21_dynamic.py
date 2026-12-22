from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from datetime import date,timedelta
import time,unittest
from unittest.mock import Mock,patch
from phoneflow.assistant import model,knowledge,wechat_reply,wechat_watch,scheduler
from phoneflow.adapters import wechat_inbox as wx

class ReplyContract(unittest.TestCase):
    def setUp(self):self.work=Path(self.enterContext(TemporaryDirectory()))
    def answer(self,**obj):return {"items":[{"number":1,**obj}]}
    def test_only_proven_preclaim_layout_or_call_failure_retries(self):
        self.assertEqual(wechat_watch.send_outcome(("skipped","LayoutUnavailable"),False),("not_submitted",True))
        self.assertEqual(wechat_watch.send_outcome(None,False,"PhoneCallActive"),("not_submitted",True))
        self.assertEqual(wechat_watch.send_outcome(("skipped","TargetUnavailable"),False),("not_submitted",False))
        self.assertEqual(wechat_watch.send_outcome(("skipped","LayoutUnavailable"),True),("unknown",False))
        self.assertEqual(wechat_watch.send_outcome(("unknown","interrupted_submission"),True),("unknown",False))
        self.assertEqual(wechat_watch.send_outcome(("submitted",None),True),("submitted",False))

    def test_latest_context_and_no_other_conversation(self):
        request,messages=wechat_reply.build_request({"messages":[{"speaker":"customer","text":"20件发苏州"},{"speaker":"customer","text":"改12件发南京"}],"unclassified_lines":1}, {}, automatic_policy="仅物流咨询")
        self.assertEqual(messages[-1]["text"],"改12件发南京")
        self.assertEqual(request["automatic_reply_policy"],"仅物流咨询")
        self.assertNotIn("target",request)
        for bad in (self.answer(text="测试",reply_kind=[]),self.answer(text="测试",reply_kind="general",auto_eligible="true"),self.answer(text="测试",target="别人")):
            with self.assertRaises(model.ModelInvalid):model.validate(bad,"wechat",{1})
    def test_visible_turn_model_indices_align_with_window(self):
        data={"messages":[{"speaker":"operator","text":str(i)} for i in range(5)]+[{"speaker":"customer","text":str(i)} for i in range(20)],"current_turn_start":5,"new_visible_start":6,"unread_boundary":"unknown"}
        req,m=wechat_reply.build_request(data,{})
        self.assertEqual(len(m),20)
        self.assertEqual(req["items"][0]["current_turn_start"],0)
        self.assertEqual(req["items"][0]["new_visible_start"],1)
        self.assertEqual(req["items"][0]["unread_boundary"],"unknown")

    def test_media_placeholder_keeps_position_and_cannot_auto_submit_current_turn(self):
        rows=[{"speaker":"operator","text":"请发资料"},
              {"speaker":"customer","type":"image","text":None},
              {"speaker":"customer","type":"voice","text":None},
              {"speaker":"customer","text":"就这个"}]
        current={"messages":rows,"unclassified_lines":0,"current_turn_start":1}
        req,visible=wechat_reply.build_request(current,{})
        self.assertEqual(len(visible),4)
        self.assertEqual(visible[1]["type"],"image")
        self.assertEqual(visible[2]["type"],"voice")
        self.assertEqual(req["items"][0]["current_turn_start"],1)
        self.assertIn("内容未知",visible[2]["text"])
        self.assertFalse(wechat_reply.customer_text_ready(current))
        self.assertTrue(wechat_reply.customer_text_ready({"messages":rows+[{"speaker":"operator","text":"收到"},{"speaker":"customer","text":"谢谢"}]}))
        self.assertFalse(wechat_reply.customer_text_ready({"messages":[rows[-1]],"unclassified_lines":1}))
        self.assertFalse(wechat_reply.customer_text_ready({"messages":[rows[1]]}))

    def test_expired_data_is_never_passed_and_grounded_claim_without_refs_rejected(self):
        doc=knowledge.stage(self.work,"A","B款交期","虚构",facts=[{"key":"B款发货日","value":"2000-01-01"}],valid_until=(date.today()-timedelta(days=1)).isoformat())
        knowledge.change(self.work,"A",doc["id"],"confirm")
        request,_=wechat_reply.build_request({"messages":[{"speaker":"customer","text":"周五前能发吗"}]}, {})
        provider=Mock();provider.complete.side_effect=[self.answer(fact="B款发货日"),self.answer(text="确定可以发货",reply_kind="grounded",auto_eligible=True)]
        calls=[]
        decision,refs=wechat_reply.decide(self.work,request,provider,time.monotonic()+10,"A",lambda:True,lambda n:calls.append(n),lambda:True)
        self.assertIn("question",decision);self.assertEqual(refs,[])
        second=provider.complete.call_args_list[1].args[0]
        self.assertEqual(second["knowledge_status"]["status"],"expired");self.assertNotIn("confirmed_facts",second)
        self.assertNotIn("2000-01-01",str(second));self.assertEqual(calls,[1,0])
    def test_confirmed_source_retains_reference(self):
        doc=knowledge.stage(self.work,"A","B款交期","虚构",facts=[{"key":"B款发货日","value":"周四","conditions":"发货非到货"}])
        knowledge.change(self.work,"A",doc["id"],"confirm")
        request,_=wechat_reply.build_request({"messages":[{"speaker":"customer","text":"周五前能发吗"}]}, {})
        provider=Mock();provider.complete.side_effect=[self.answer(fact="B款发货日"),self.answer(text="周四安排发货，到货时间待确认",reply_kind="grounded",auto_eligible=True)]
        decision,refs=wechat_reply.decide(self.work,request,provider,time.monotonic()+10,"A",lambda:True,lambda n:None,lambda:True)
        self.assertEqual(decision["reply_kind"],"grounded")
        self.assertTrue(knowledge.references_valid(self.work,refs))
        knowledge.change(self.work,"A",doc["id"],"withdraw")
        self.assertFalse(knowledge.references_valid(self.work,refs))

class DynamicAuthorization(unittest.TestCase):
    def setUp(self):
        self.work=Path(self.enterContext(TemporaryDirectory()));self.sch=scheduler.Scheduler(self.work)
        self.cfg=model.save_settings(self.work,{"endpoint":"http://127.0.0.1:9010/v1/chat/completions","model":"simulated","allow_private":True})
        self.spec={"kind":"wechat","task":None,"name":"动态测试","mode":"adb","device":"lab","identity":"fake-device","account":"main","names":["测试"],"config":"fake","knowledge_scope":"A","auto":{"mode":"dynamic","targets":["测试"],"policy":"只确认本次客户更正，不承诺交期，其他转人工","max_sends":1}}
        self.p=self.sch.create_spec(self.spec,"fake-device",{"interval_minutes":1,"max_calls":2,"max_items":1})
        wx.save_scope(self.work,"fake-device","main",["测试"])
    def enable(self):self.sch.enable(self.p["id"],True,authorized=True,configuration=self.cfg)
    def test_explicit_scoped_smart_plan(self):
        cfg={"_binding":{"stable":True},"apps":{"wechat":{"allowed_recipients":["测试"]}}}
        with patch.object(wechat_watch,"binding",return_value=(cfg,"serial",None,"fake-device","main",("测试",))):
            spec,_=wechat_watch.make_spec(self.work,Path("fake"),"lab","A",self.spec["auto"])
            self.assertEqual(spec["auto"]["policy"],self.spec["auto"]["policy"])
            with self.assertRaises(ValueError):wechat_watch.make_spec(self.work,Path("fake"),"lab","A",{**self.spec["auto"],"targets":["另一人"]})
            with self.assertRaises(ValueError):wechat_watch.make_spec(self.work,Path("fake"),"lab","A",{**self.spec["auto"],"policy":""})
    def test_only_exact_saved_revision_and_typed_authorized_answer(self):
        self.enable();run=self.sch.claim()
        rev=wx.store_context(self.work,"fake-device","main","测试",{"messages":[{"speaker":"customer","text":"改12件"}],"unclassified_lines":0})
        text="已记下12件"
        wx.save_draft(self.work,"fake-device","main","测试",rev,text,[])
        self.assertIsNone(self.sch.reserve_send(run,"测试",rev,text,reply_kind="general",refs=[]))
        self.assertIsNone(self.sch.reserve_send(run,"测试",rev,text,reply_kind="grounded",refs=[],auto_eligible=True))
        self.assertIsNone(self.sch.reserve_send(run,"其他",rev,text,reply_kind="general",refs=[],auto_eligible=True))
        self.assertIsNone(self.sch.reserve_send(run,"测试",rev,"其他文本",reply_kind="general",refs=[],auto_eligible=True))
        self.assertIsNone(self.sch.reserve_send(run,"测试","old",text,reply_kind="general",refs=[],auto_eligible=True))
        grant=self.sch.reserve_send(run,"测试",rev,text,reply_kind="general",refs=[],auto_eligible=True)
        self.assertIsNotNone(grant)
        self.sch.record_send(grant,"unknown")
        self.assertIsNone(self.sch.reserve_send(run,"测试",rev,text,reply_kind="general",refs=[],auto_eligible=True))
    def test_retry_proven_not_submitted_reuses_original_revision_and_policy(self):
        self.enable();run=self.sch.claim()
        wx.mark(self.work,"fake-device","main",{"测试":(1,"unread")})
        context={"messages":[{"speaker":"customer","text":"改12件"}],"unclassified_lines":0}
        rev=wx.store_context(self.work,"fake-device","main","测试",context)
        text="已记下12件"
        wx.save_draft(self.work,"fake-device","main","测试",rev,text,[])
        grant=self.sch.reserve_send(run,"测试",rev,text,reply_kind="general",refs=[],auto_eligible=True)
        self.assertIsNotNone(grant);self.sch.record_send(grant,"not_submitted");self.sch.finish(run,"partial")
        self.sch.enable(self.p["id"],False)
        cfg={"_binding":{"stable":True},"apps":{"wechat":{"allowed_recipients":["测试"]}}}
        with patch.object(wechat_watch,"binding",return_value=(cfg,"serial",None,"fake-device","main",("测试",))):
            spec,resource=wechat_watch.make_resume_spec(self.sch,self.p["id"],"测试")
            self.assertEqual(spec["resume_context"]["revision"],rev)
            self.assertEqual(spec["auto"]["policy"],self.spec["auto"]["policy"])
            with self.assertRaises(ValueError):wechat_watch.make_resume_spec(self.sch,self.p["id"],"他人")
            from phoneflow.storage import open_store
            with patch("phoneflow.storage.open_store") as opened:
                opened.return_value.__enter__.return_value.dispatched.return_value=True
                with self.assertRaises(ValueError):wechat_watch.make_resume_spec(self.sch,self.p["id"],"测试")
        # Retry uses a deliberately new due slot; it does not rely on a new badge.
        self.sch.cancel(self.p["id"])
        p=self.sch.create_spec(spec,resource,{"max_runs":1,"max_items":1,"max_calls":1})
        self.sch.enable(p["id"],True,authorized=True,configuration=self.cfg)
        def phone(work,spec,stop,seconds,target=None):
            self.assertEqual(target,"测试")
            wx.store_context(work,"fake-device","main",target,context);return True
        provider=Mock();provider.complete.return_value=self_answer={"items":[{"number":1,"text":text,"reply_kind":"general","auto_eligible":True}]}
        with patch.object(wechat_watch,"check_ready",return_value=True),patch.object(wechat_watch,"do_phone",side_effect=phone),patch.object(wechat_watch,"unchanged"),patch.object(wechat_watch,"send_approved",return_value="submitted") as submit:
            self.assertEqual(self.sch.tick(lambda _:provider)["outcome"],"partial")
            self.assertEqual(submit.call_count,1)
        self.assertEqual(self.sch.get(p["id"])["send_status"],{"submitted":1})

    def test_media_conversation_retains_draft_but_does_not_spend_send_grant(self):
        self.enable()
        data={"messages":[{"speaker":"customer","type":"image","text":None},{"speaker":"customer","text":"看图"}],"unclassified_lines":0}
        def phone(work,spec,stop,seconds,target=None):
            if target:wx.store_context(work,"fake-device","main",target,data)
            else:wx.mark(work,"fake-device","main",{"测试":(1,"unread")})
            return True
        provider=Mock();provider.complete.return_value={"items":[{"number":1,"text":"方便用文字补充吗","reply_kind":"clarification","auto_eligible":True}]}
        with patch.object(wechat_watch,"check_ready",return_value=True),patch.object(wechat_watch,"do_phone",side_effect=phone),patch.object(wechat_watch,"unchanged"),patch.object(wechat_watch,"send_approved") as submit:
            result=self.sch.tick(lambda _:provider)
            self.assertEqual(result["outcome"],"partial")
            submit.assert_not_called()
        current=wx.get_context(self.work,"fake-device","main","测试")
        self.assertEqual(current["draft"],"方便用文字补充吗")
        self.assertEqual(self.sch.get(self.p["id"])["sent_attempts"],0)

    def test_dynamic_uses_same_adapter_only_when_explicit(self):
        self.enable()
        def phone(work,spec,stop,seconds,target=None):
            if target:
                wx.store_context(work,"fake-device","main",target,{"messages":[{"speaker":"customer","text":"改12件发南京"}],"unclassified_lines":0})
            else:wx.mark(work,"fake-device","main",{"测试":(1,"unread")})
            return True
        provider=Mock();provider.complete.return_value={"items":[{"number":1,"text":"记下了 12件发南京","reply_kind":"general","auto_eligible":True}]}
        with patch.object(wechat_watch,"check_ready",return_value=True),patch.object(wechat_watch,"do_phone",side_effect=phone),patch.object(wechat_watch,"unchanged"),patch.object(wechat_watch,"send_approved",return_value="submitted") as submit:
            self.assertEqual(self.sch.tick(lambda _:provider)["outcome"],"partial")
            self.assertEqual(submit.call_count,1)
            self.assertEqual(submit.call_args.args[2],"测试")
        self.assertEqual(self.sch.get(self.p["id"])["send_status"],{"submitted":1})
        self.assertEqual(provider.complete.call_args.args[0]["automatic_reply_policy"],self.spec["auto"]["policy"])

if __name__=="__main__":unittest.main()
