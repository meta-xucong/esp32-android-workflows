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
    def test_single_persona_without_default_is_not_silently_ignored(self):
        from phoneflow.assistant import records
        with patch.object(records,"preferences",return_value={"profiles":[{"name":"小满","default":False,"style":"natural","revision":1}]}):
            self.assertEqual(wechat_reply.select_profile(self.work)["name"],"小满")
        with patch.object(records,"preferences",return_value={"profiles":[{"name":"a","default":False},{"name":"b","default":False}]}):
            with self.assertRaises(LookupError):wechat_reply.select_profile(self.work)
            self.assertEqual(wechat_reply.select_profile(self.work,"b")["name"],"b")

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
        from phoneflow.assistant import reply_context
        doc=knowledge.stage(self.work,"A","示例资料","测试",facts=[{"key":"示例","value":"1"}])
        fixture={"_binding":{"stable":True,"device_id":"fixture-device"},"apps":{"wechat":{"allowed_recipients":["测试"]}}}
        self.spec["reply_binding"]=reply_context.bind(self.work,fixture,profile_name=None,knowledge_scope="A",expected_revision=0)
        self.p=self.sch.create_spec(self.spec,"fake-device",{"interval_minutes":1,"max_calls":2,"max_items":1})
        wx.save_scope(self.work,"fake-device","main",["测试"])
    def enable(self):self.sch.enable(self.p["id"],True,authorized=True,configuration=self.cfg)
    def test_explicit_scoped_smart_plan(self):
        cfg={"_binding":{"stable":True,"device_id":"fixture-device"},"apps":{"wechat":{"allowed_recipients":["测试"]}}}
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
        cfg={"_binding":{"stable":True,"device_id":"fixture-device"},"apps":{"wechat":{"allowed_recipients":["测试"]}}}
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

    def test_durable_automatic_draft_retries_only_when_proven_unsent(self):
        self.enable();run=self.sch.claim();name="测试";dev="fake-device"
        wx.mark(self.work,dev,"main",{name:(1,"needs_review")})
        context={"messages":[{"speaker":"operator","text":"前文"},{"speaker":"customer","text":"改12件"}],"unclassified_lines":0}
        rev=wx.store_context(self.work,dev,"main",name,context);reply="记下12件"
        intent={"plan":run["plan"],"epoch":run["epoch"],"reply_kind":"general"}
        wx.save_draft(self.work,dev,"main",name,rev,reply,[],auto_intent=intent)
        self.assertEqual(wx.automatic_intent(self.work,dev,"main",name,rev,run["plan"],run["epoch"]),intent)
        self.assertIsNone(wx.automatic_intent(self.work,dev,"main",name,rev,"other",run["epoch"]))
        self.assertIsNone(wx.automatic_intent(self.work,dev,"main",name,rev,run["plan"],run["epoch"]+1))
        args=dict(reply_kind="general",refs=[],auto_eligible=True)
        grant=self.sch.reserve_send(run,name,rev,reply,**args)
        self.assertIsNotNone(grant)
        self.sch.record_send(grant,"not_submitted")
        self.assertEqual(self.sch.reserve_send(run,name,rev,reply,retry=True,**args),grant)
        self.sch.record_send(grant,"not_submitted")
        self.assertIsNone(self.sch.reserve_send(run,name,rev,reply,retry=True,**args))
        wx.save_draft(self.work,dev,"main",name,rev,"人工更改",[])
        self.assertIsNone(wx.automatic_intent(self.work,dev,"main",name,rev,run["plan"],run["epoch"]))

    def test_existing_owner_input_waits_without_model_or_send(self):
        from phoneflow.device.commands import PhoneOwnerActive
        self.enable()
        provider=Mock()
        with patch.object(wechat_watch,"check_ready",return_value=True),patch.object(wechat_watch,"do_phone",side_effect=PhoneOwnerActive()),patch.object(wechat_watch,"unchanged"),patch.object(wechat_watch,"send_approved") as submit:
            result=self.sch.tick(lambda _:provider)
        self.assertEqual(result["outcome"],"device_wait")
        self.assertIn("人工使用",result["reason"])
        self.assertEqual(self.sch.get(self.p["id"])["runs"],0)
        self.assertTrue(self.sch.get(self.p["id"])["enabled"])
        provider.complete.assert_not_called();submit.assert_not_called()

    def test_one_touch_waits_short_without_consuming_task_budget(self):
        from phoneflow.device.commands import PhoneOwnerObserve
        self.enable()
        provider=Mock()
        now=self.sch.clock()
        with patch.object(wechat_watch,"check_ready",return_value=True),patch.object(wechat_watch,"do_phone",side_effect=PhoneOwnerObserve()),patch.object(wechat_watch,"unchanged"),patch.object(wechat_watch,"send_approved") as submit:
            result=self.sch.tick(lambda _:provider)
        self.assertEqual(result["outcome"],"device_wait")
        self.assertIn("短暂停顿",result["reason"])
        plan=self.sch.get(self.p["id"])
        self.assertTrue(plan["enabled"]);self.assertEqual(plan["runs"],0)
        self.assertLessEqual(plan["next"]-now,6)
        provider.complete.assert_not_called();submit.assert_not_called()

    def test_two_runs_resume_same_ai_draft_without_another_model_call(self):
        self.enable();name="测试";dev="fake-device"
        data={"messages":[{"speaker":"operator","text":"前文"},{"speaker":"customer","text":"改12件"}],"unclassified_lines":0}
        scanned=0
        def phone(work,spec,stop,seconds,target=None):
            nonlocal scanned
            if target:wx.store_context(work,dev,"main",target,data)
            else:
                if scanned==0:wx.mark(work,dev,"main",{name:(1,"needs_review")})
                scanned+=1
            return True
        provider=Mock();provider.complete.return_value={"items":[{"number":1,"text":"记下12件","reply_kind":"general","auto_eligible":True}]}
        with patch.object(wechat_watch,"check_ready",return_value=True),patch.object(wechat_watch,"do_phone",side_effect=phone),patch.object(wechat_watch,"unchanged"),patch.object(wechat_watch,"send_approved",side_effect=["not_submitted","submitted"]) as submit:
            self.assertEqual(self.sch.tick(lambda _:provider)["outcome"],"partial")
            self.assertEqual(self.sch.get(self.p["id"])["send_status"],{"not_submitted":1})
            due=self.sch.get(self.p["id"])["next"];self.sch.clock=lambda:due
            self.assertEqual(self.sch.tick(lambda _:provider)["outcome"],"partial")
            self.assertEqual(self.sch.get(self.p["id"])["send_status"],{"submitted":1})
            self.assertEqual(provider.complete.call_count,1)
            self.assertEqual(submit.call_count,2)
        self.assertEqual(self.sch.get(self.p["id"])["sent_attempts"],1)

    def test_retry_rejects_global_dispatch_even_if_local_grant_not_submitted(self):
        self.enable();run=self.sch.claim();name="测试";dev="fake-device"
        wx.mark(self.work,dev,"main",{name:(1,"needs_review")})
        rev=wx.store_context(self.work,dev,"main",name,{"messages":[{"speaker":"customer","text":"新问题"}]})
        wx.save_draft(self.work,dev,"main",name,rev,"回复",[],auto_intent={"plan":run["plan"],"epoch":run["epoch"],"reply_kind":"general"})
        args=dict(reply_kind="general",refs=[],auto_eligible=True)
        grant=self.sch.reserve_send(run,name,rev,"回复",**args);self.sch.record_send(grant,"not_submitted")
        with patch("phoneflow.storage.open_store") as st:
            st.return_value.__enter__.return_value.dispatched.return_value=True
            self.assertIsNone(self.sch.reserve_send(run,name,rev,"回复",retry=True,**args))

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
