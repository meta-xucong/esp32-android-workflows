"""Shared Agent command path for the existing managed WeChat scheduler."""
from pathlib import Path
from tempfile import TemporaryDirectory
from contextlib import ExitStack
from unittest import TestCase
from unittest.mock import Mock,patch
import time

from phoneflow.assistant import scheduler,model,records,wechat_watch,reply_context,knowledge
from phoneflow.adapters import wechat_inbox as wx
from test_m52_orchestrator import Provider,decision


class WechatAgentTests(TestCase):
    def fixture(self,root,st,source,*,auto=True,scope=None,ready=lambda:True,initial_fact=True):
        alias="lab";identity="synthetic-phone";name="synthetic-contact";account="main"
        cfg=model.Settings("local://harness","Dot",provider="harness",allow_private=True)
        settings={"_binding":{"stable":True,"device_id":"wx-test-device","revision":"test"},"device":{},
                  "apps":{"wechat":{"allowed_recipients":[name]}}}
        st.enter_context(patch.object(wechat_watch,"binding",return_value=(settings,None,None,identity,account,[name])))
        st.enter_context(patch.object(model,"load_settings",return_value=cfg))
        st.enter_context(patch.object(wechat_watch,"check_ready",return_value=True))
        st.enter_context(patch.object(wechat_watch,"action_ready_for_plan",side_effect=lambda *a:ready()))
        records.preferences(root,"remember",{"name":"test persona","style":"short"})
        wx.save_scope(root,identity,account,[name])
        if scope:
            doc=knowledge.stage(root,scope,"verified product","test",facts=[{"key":"price","value":"12","unit":"yuan"}])
            if initial_fact:knowledge.change(root,scope,doc["id"],"confirm")
            profile=reply_context.resolve(root,settings)
            reply_context.bind(root,settings,profile_name=profile["profile_name"],knowledge_scope=scope,expected_revision=profile["revision"])
        data={"mode":"dynamic","targets":[name],"policy":"Only supported natural replies.","max_sends":3} if auto else None
        spec,resource=wechat_watch.make_spec(root,root/"fake.toml",alias,scope,data,customer_service=True,agent_mode=True)
        clock=[time.time()];sch=scheduler.Scheduler(root,lambda:clock[0])
        plan=sch.create_spec(spec,resource,{"interval_minutes":1,"max_calls":5,"seconds":300})
        sch.enable(plan["id"],True,authorized=True,configuration=cfg)
        flags=[True];reads=[];sent=[]
        def phone(work,spec,stop,seconds,target=None,**kwargs):
            if target is None:
                if flags[0]:wx.mark(root,identity,account,{name:(1,"unread")});flags[0]=False
                return {"count":1}
            self.assertEqual(target,name);reads.append(target)
            wx.store_context(root,identity,account,name,source)
            return {"count":1}
        def send(scheduler,run,target,revision,text,stop,seconds):
            self.assertEqual(target,name)
            sent.append(text);wx.finish(root,identity,account,name,revision,"submitted")
            return "submitted"
        st.enter_context(patch.object(wechat_watch,"do_phone",side_effect=phone))
        st.enter_context(patch.object(wechat_watch,"send_approved",side_effect=send))
        return sch,plan,clock,flags,reads,sent,(identity,account,name)

    def test_latest_text_stands_alone_and_zero_idle_cost(self):
        with TemporaryDirectory() as d,ExitStack() as st:
            root=Path(d);source={"messages":[{"speaker":"unknown","type":"unreadable"},{"speaker":"customer","type":"text","text":"latest question"}],
                   "history_gap":True,"unclassified_lines":1}
            sch,p,clock,flags,reads,sent,identity=self.fixture(root,st,source)
            flags[0]=False
            def answer(req):
                self.assertNotIn(identity[2],str(req))
                self.assertFalse(req["context"]["conversation"]["verified_context"]["history_coherent"])
                self.assertIn("latest question",str(req["context"]))
                return decision(req,("conversation.draft",{"text":"short reply","grounded":False,"clarification":False,"auto_eligible":True}))
            provider=Provider(answer)
            self.assertEqual(sch.tick(lambda _:provider)["outcome"],"partial")
            self.assertEqual(sch.get(p["id"])["last"]["used_calls"],0)
            self.assertFalse(provider.requests)
            clock[0]+=60;flags[0]=True
            result=sch.tick(lambda _:provider)
            self.assertEqual(result["outcome"],"partial",result)
            self.assertEqual(sent,["short reply"],result)
            self.assertEqual(sch.get(p["id"])["last"]["used_calls"],1)
            self.assertEqual(sch.get(p["id"])["last"]["used_items"],1)
            self.assertEqual(sch.get(p["id"])["send_status"],{"submitted":1})
            clock[0]+=60;sch.tick(lambda _:provider)
            self.assertEqual(sent,["short reply"])

    def test_unknown_attachment_safe_clarification_not_fabricated_description(self):
        for clarification in (True,False):
            with self.subTest(clarification=clarification),TemporaryDirectory() as d,ExitStack() as st:
                root=Path(d);source={"messages":[{"speaker":"customer","type":"image","text":""}],"unclassified_lines":0}
                sch,p,clock,flags,reads,sent,identity=self.fixture(root,st,source)
                provider=Provider(lambda req:decision(req,("conversation.draft",{"text":"what is in this image","grounded":False,"clarification":clarification,"auto_eligible":True})))
                result=sch.tick(lambda _:provider)
                self.assertEqual(result["outcome"],"partial",result)
                self.assertEqual(len(sent),int(clarification),result)
                self.assertEqual(sch.get(p["id"])["last"]["used_calls"],1)

    def test_human_takeover_draft_reused_on_next_occurrence(self):
        with TemporaryDirectory() as d,ExitStack() as st:
            root=Path(d);source={"messages":[{"speaker":"customer","type":"text","text":"hello"}],"unclassified_lines":0}
            ready=[True]
            sch,p,clock,flags,reads,sent,identity=self.fixture(root,st,source,ready=lambda:ready[0])
            def answer(req):
                ready[0]=False
                return decision(req,("conversation.draft",{"text":"hello back","grounded":False,"clarification":False,"auto_eligible":True}))
            provider=Provider(answer)
            self.assertEqual(sch.tick(lambda _:provider)["outcome"],"partial")
            self.assertEqual(sent,[])
            draft=wx.get_context(root,*identity)
            self.assertEqual(draft["draft"],"hello back")
            ready[0]=True;clock[0]+=60
            result=sch.tick(lambda _:provider)
            self.assertEqual(sent,["hello back"],result)
            self.assertEqual(len(provider.requests),1)
            self.assertEqual(sch.get(p["id"])["last"]["used_calls"],0)

    def test_scoped_fact_lookup_uses_agent_two_calls_one_item(self):
        with TemporaryDirectory() as d,ExitStack() as st:
            root=Path(d);source={"messages":[{"speaker":"customer","type":"text","text":"price"}],"unclassified_lines":0}
            sch,p,clock,flags,reads,sent,identity=self.fixture(root,st,source,scope="shop")
            def grounded(req):
                self.assertIn("12",str(req["last_result"]))
                return decision(req,("conversation.draft",{"text":"12 yuan","grounded":True,"clarification":False,"auto_eligible":True}))
            provider=Provider(lambda req:decision(req,("knowledge.lookup",{"question":"price"})),grounded)
            result=sch.tick(lambda _:provider)
            self.assertEqual(sent,["12 yuan"],result)
            self.assertEqual(sch.get(p["id"])["last"]["used_calls"],2)
            self.assertEqual(sch.get(p["id"])["last"]["used_items"],1)
            self.assertTrue(wx.get_context(root,*identity)["knowledge_refs"])

    def test_missing_business_fact_reopens_pending_when_confirmed(self):
        with TemporaryDirectory() as d,ExitStack() as st:
            root=Path(d);source={"messages":[{"speaker":"customer","type":"text","text":"price"}],"unclassified_lines":0}
            sch,p,clock,flags,reads,sent,identity=self.fixture(root,st,source,scope="shop",initial_fact=False)
            lookup=lambda req:decision(req,("knowledge.lookup",{"question":"price"}))
            missing=lambda req:decision(req,("conversation.draft",{"text":"need to check","grounded":False,"clarification":True,"auto_eligible":True}))
            grounded=lambda req:decision(req,("conversation.draft",{"text":"12 yuan","grounded":True,"clarification":False,"auto_eligible":True}))
            provider=Provider(lookup,missing,lookup,grounded)
            first=sch.tick(lambda _:provider)
            self.assertEqual(sent,[],first)
            self.assertTrue(wx.get_context(root,*identity)["review_reason"])
            doc=knowledge.list_documents(root,"shop")["documents"][0]
            knowledge.change(root,"shop",doc["id"],"confirm")
            clock[0]+=60
            result=sch.tick(lambda _:provider)
            self.assertEqual(sent,["12 yuan"],result)
            self.assertEqual(sch.get(p["id"])["last"]["used_calls"],2)

    def test_agent_draft_without_automatic_policy_does_not_send(self):
        with TemporaryDirectory() as d,ExitStack() as st:
            root=Path(d);source={"messages":[{"speaker":"customer","type":"text","text":"hello"}],"unclassified_lines":0}
            sch,p,clock,flags,reads,sent,identity=self.fixture(root,st,source,auto=False)
            def reply(req):
                self.assertNotIn("automatic_reply_policy",req["context"])
                return decision(req,("conversation.draft",{"text":"draft hello","grounded":False,"clarification":False}))
            provider=Provider(reply);result=sch.tick(lambda _:provider)
            self.assertEqual(result["outcome"],"partial",result)
            self.assertEqual(sent,[])
            self.assertEqual(wx.get_context(root,*identity)["draft"],"draft hello")
            self.assertEqual(sch.get(p["id"])["sent_attempts"],0)
