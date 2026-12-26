"""Unified parent run: actual scheduler and WeChat ledger, wholly synthetic phone adapters."""
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from types import SimpleNamespace
from copy import deepcopy
import time
from phoneflow import live,social_private_once as social
from phoneflow.adapters import wechat_inbox as wx
from phoneflow.assistant import mobile_agent as mobile,wechat_watch as watch,agent_cycle,model,scheduler,records
from test_m52_orchestrator import Provider,decision

class UnifiedTests(TestCase):
    def fixture(self,root,stack,*,max_calls=8,max_sends=3,max_items=5):
        name="same-contact";account="main";device="wx-native"
        settings={"_binding":{"stable":True,"device_id":"device-one","revision":"frozen"},"_lock_key":"physical-one",
                  "device":{},"apps":{"wechat":{"allowed_recipients":[name]}}}
        c=SimpleNamespace(account=account,contact=name,name=name,epoch=1,test=False,enabled=True,held=False)
        stack.enter_context(patch.object(live,"binding",return_value=(settings,None,None)))
        stack.enter_context(patch.object(watch,"binding",return_value=(settings,None,None,device,account,[name])))
        stack.enter_context(patch.object(social,"contacts",return_value=[c]))
        stack.enter_context(patch.object(watch,"recovery_for_plan",return_value="ready"))
        stack.enter_context(patch.object(watch,"action_ready_for_plan",return_value=True))
        stack.enter_context(patch.object(watch,"park_for_other_platform",return_value=True))
        stack.enter_context(patch.object(mobile,"application",return_value=SimpleNamespace(work=root)))
        cfg=model.Settings("local://harness","Dot",provider="harness",allow_private=True)
        stack.enter_context(patch.object(model,"load_settings",return_value=cfg))
        records.preferences(root,"remember",{"name":"synthetic persona","style":"short"})
        wx.save_scope(root,device,account,[name])
        clock=[time.time()];sch=scheduler.Scheduler(root,lambda:clock[0])
        targets=[mobile.target_key(p,account,name) for p in ["wechat","douyin","xhs"]]
        p=sch.create_mobile_agent(root/"fake.toml","lab",["wechat","douyin","xhs"],
              {"interval_minutes":1,"max_calls":max_calls,"max_items":max_items},auto={"targets":targets,"policy":"test natural replies","max_sends":max_sends})
        sch.enable(p["id"],True,authorized=True,configuration=cfg)
        seen=[];sent=[];unread=[True]
        def phone(work,spec,stop,seconds,target=None,**kwargs):
            if target is None:
                seen.append("wechat")
                if unread[0]:wx.mark(root,device,account,{name:(1,"unread")});unread[0]=False
                return {"count":1}
            wx.store_context(root,device,account,name,{"messages":[{"speaker":"customer","type":"text","text":"current hello"}],"unclassified_lines":0})
            return {"count":1}
        def send(sch,run,target,rev,text,*args):
            sent.append("wechat");wx.finish(root,device,account,name,rev,"submitted")
            return "submitted"
        stack.enter_context(patch.object(watch,"do_phone",side_effect=phone))
        stack.enter_context(patch.object(watch,"send_approved",side_effect=send))
        stack.enter_context(patch.object(mobile,"validate_preview",return_value=True))
        stack.enter_context(patch.object(mobile,"fence_available",return_value=True))
        social_first=set()
        def social_run(app,platform,alias,*,occurrence,limit,**kw):
            seen.append(platform)
            self.assertIn({"douyin":"抖音","xhs":"小红书"}[platform],sch.get(p["id"])["last"]["reason"])
            if platform in social_first:return {"results":[],"status":"no_unread"}
            social_first.add(platform)
            with_event=occurrence.for_event(agent_cycle.Event("rev",platform))
            if not with_event:return {"results":[],"status":"partial"}
            with_event.complete({"phase":"agent","private":True,"private_scope":"social","platform":platform},with_event.deadline)
            key=mobile.target_key(platform,account,name)
            grant=sch.reserve_send(occurrence.run,key,"rev","synthetic reply",reply_kind="general",refs=[],auto_eligible=True)
            if grant:
                sent.append(platform);sch.record_send(grant,"submitted")
            return {"results":[{"status":"submitted" if grant else "drafted"}],"status":"partial"}
        stack.enter_context(patch.object(social,"run",side_effect=social_run))
        def reply(req):
            if req["platform"]!="wechat":return {"synthetic":True}
            return decision(req,("conversation.draft",{"text":"synthetic reply","grounded":False,"clarification":False,"auto_eligible":True}))
        provider=Provider(*[reply for _ in range(10)])
        return sch,p,clock,targets,seen,sent,provider,cfg

    def test_normal_three_platforms_share_one_occurrence_and_key_namespace(self):
        with TemporaryDirectory() as d,ExitStack() as st:
            sch,p,clock,targets,seen,sent,provider,cfg=self.fixture(Path(d),st)
            result=sch.tick(lambda _:provider)
            self.assertEqual(result["outcome"],"partial",result)
            self.assertEqual(seen,["wechat","douyin","xhs"])
            self.assertEqual(sent,seen)
            view=sch.get(p["id"]);self.assertEqual(view["last"]["used_calls"],3)
            self.assertEqual(view["last"]["used_items"],3)
            self.assertEqual(view["send_status"],{"submitted":3})
            with scheduler.database(sch.work) as db:
                rows=db.execute("SELECT target,occurrence FROM send_grants").fetchall()
                self.assertEqual({r["target"] for r in rows},set(targets))
                self.assertEqual(len({r["occurrence"] for r in rows}),1)
            clock[0]+=60;sch.tick(lambda _:provider)
            self.assertEqual(seen[3:],["douyin","xhs","wechat"])
            self.assertEqual(sent,["wechat","douyin","xhs"])
            self.assertEqual(sch.get(p["id"])["last"]["used_calls"],0)

    def test_send_budget_is_shared(self):
        with TemporaryDirectory() as d,ExitStack() as st:
            sch,p,_,_,seen,sent,provider,_=self.fixture(Path(d),st,max_sends=1)
            result=sch.tick(lambda _:provider)
            self.assertEqual(result["outcome"],"partial",result)
            self.assertEqual(seen,["wechat","douyin","xhs"])
            self.assertEqual(sent,["wechat"])
            self.assertEqual(sch.get(p["id"])["sent_attempts"],1)

    def test_device_busy_or_unknown_switch_halts_other_apps(self):
        for state in ("human","call","offline"):
            with self.subTest(state=state),TemporaryDirectory() as d,ExitStack() as st:
                sch,p,_,_,seen,sent,provider,_=self.fixture(Path(d),st)
                with patch.object(watch,"recovery_for_plan",return_value=state):
                    self.assertEqual(sch.tick(lambda _:provider)["outcome"],"device_wait")
                self.assertEqual(seen,[]);self.assertEqual(sent,[])
        with TemporaryDirectory() as d,ExitStack() as st:
            sch,p,_,_,seen,sent,provider,_=self.fixture(Path(d),st)
            with patch.object(watch,"park_for_other_platform",return_value=False):
                result=sch.tick(lambda _:provider)
            self.assertEqual(seen,["wechat"],result)
            self.assertIn("剩余平台",result["reason"])
        with TemporaryDirectory() as d,ExitStack() as st:
            sch,p,clock,_,seen,sent,provider,_=self.fixture(Path(d),st)
            sch.tick(lambda _:provider)
            clock[0]+=60
            with patch.object(watch,"park_for_other_platform",return_value=False):
                result=sch.tick(lambda _:provider)
            self.assertEqual(seen[3:],["douyin","xhs","wechat"])
            self.assertIn("本轮结果已保留",result["reason"])
            self.assertNotIn("剩余平台",result["reason"])

    def test_projection_is_not_second_worker_or_forged_scope(self):
        with TemporaryDirectory() as d,ExitStack() as st:
            sch,p,_,_,seen,sent,provider,_=self.fixture(Path(d),st)
            parent=sch.claim();canonical=mobile.project_wechat(parent)
            self.assertTrue(sch.current(canonical))
            for mutate in (
                lambda r:r["spec"]["names"].append("unapproved"),
                lambda r:r["spec"].update(max_calls=100),
                lambda r:r["spec"]["auto"]["targets"].append("unapproved"),
                lambda r:r["parent_spec"]["bound"]["wechat"].update(identity="another-device"),
                lambda r:r.pop("parent_spec")):
                bad=deepcopy(canonical);mutate(bad)
                self.assertFalse(sch.current(bad))
                with self.assertRaises((scheduler.Cancelled,scheduler.ScopeChanged)):sch.commit(bad,lambda:self.fail("forged write"))
            other=deepcopy(parent);other["id"]="another-occurrence"
            mismatched=agent_cycle.Occurrence(sch,other,provider)
            with self.assertRaises(scheduler.ScopeChanged):watch.drive(sch,canonical,provider,occurrence=mismatched)
            self.assertEqual(seen,[])
            sch.enable(p["id"],False)
            self.assertFalse(sch.current(canonical))

    def test_shared_calls_items_and_rotating_fairness(self):
        with TemporaryDirectory() as d,ExitStack() as st:
            sch,p,clock,_,seen,sent,provider,_=self.fixture(Path(d),st,max_calls=1,max_items=1)
            outcome=sch.tick(lambda _:provider)
            self.assertEqual(outcome["outcome"],"partial",outcome)
            self.assertEqual(seen,["wechat"]);self.assertEqual(sent,["wechat"])
            self.assertEqual(sch.get(p["id"])["last"]["used_calls"],1)
            clock[0]+=60;sch.tick(lambda _:provider)
            self.assertEqual(seen,["wechat","douyin"])
            clock[0]+=60;sch.tick(lambda _:provider)
            self.assertEqual(seen,["wechat","douyin","xhs"])


class ConsoleUnifiedTests(TestCase):
    def setUp(self):
        from threading import Lock
        from unittest.mock import Mock
        from phoneflow.console import mobile_service
        self.service=mobile_service
        self.root=Path(self.enterContext(TemporaryDirectory()))
        self.app=SimpleNamespace(work=self.root,devices={a:(self.root/(a+".toml"),None) for a in ["a","b"]},lock=Lock(),access=Mock(),device_labels={},busy={})
        self.app.access.binding.side_effect=lambda alias,**kw:{"config":self.app.devices[alias][0]}
        self.app.access.status.return_value="ready"
        self.names={"a":["same name"],"b":["same name"]}
        self.aliases={"a":"physical-a","b":"physical-b"}
        def binding(config,alias):
            physical=self.aliases[alias]
            return {"_binding":{"stable":True,"device_id":physical,"revision":"1"},"_lock_key":physical,
                    "device":{},"apps":{"wechat":{"allowed_recipients":self.names[alias]}}},None,None
        self.enterContext(patch.object(live,"binding",side_effect=binding))
        def wx_binding(work,config,alias):
            settings,_,_=binding(config,alias)
            return settings,None,None,"wx-"+alias,"main",self.names[alias]
        self.enterContext(patch.object(watch,"binding",side_effect=wx_binding))
        for alias in self.names:wx.save_scope(self.root,"wx-"+alias,"main",self.names[alias])
        self.enterContext(patch.object(social,"contacts",side_effect=lambda *args:[SimpleNamespace(
            account="main",contact="same name",name="same name",epoch=1,test=False,enabled=True,held=False)]))
        self.cfg=model.Settings("local://harness","Dot",provider="harness",allow_private=True)
        self.enterContext(patch.object(model,"load_settings",side_effect=lambda _:self.cfg))
        self.perms={"ready":True,"provider":"harness","allow_private":True}
        self.enterContext(patch.object(model,"status",side_effect=lambda _:self.perms))
        self.launch=self.enterContext(patch.object(mobile_service.plans,"launch_worker"))
        records.preferences(self.root,"remember",{"name":"synthetic","style":"short"})
        self.sch=scheduler.Scheduler(self.root)
    def switch(self,alias,enabled,*platforms):
        return self.service.change(self.app,{"device":alias,"enabled":enabled,**({"platforms":list(platforms)} if enabled else {})})
    def test_one_switch_per_phone_and_legacy_remote_status(self):
        from phoneflow.console import remote_status,wechat_service
        self.assertTrue(self.service.view(self.app,"a")["can_start"])
        state=self.switch("a",True,"wechat","xhs","douyin")
        self.assertTrue(state["enabled"])
        spec=self.sch.spec(self.sch.list()[0]["id"])
        self.assertEqual(spec["platforms"],["wechat","xhs","douyin"])
        self.assertEqual(len(spec["auto"]["targets"]),3)
        self.switch("a",True,"wechat","xhs","douyin")
        self.launch.assert_called_once()
        self.assertTrue(wechat_service.view(self.app,"a")["unified"])
        with self.assertRaises(self.service.RequestError):wechat_service.change(self.app,{"device":"a","op":"scope-add","name":"another"})
        self.switch("b",True,"xhs")
        rows=remote_status.view(self.app)["active"]
        self.assertEqual({r["device"] for r in rows},{"a","b"})
        a=next(r for r in rows if r["device"]=="a")
        self.assertEqual(a["workflow"],"mobile_ai_service")
        remote_status.stop(self.app,{"run_id":a["run_id"],"device":"a"})
        self.assertFalse(self.service.view(self.app,"a")["enabled"])
        self.assertTrue(self.service.view(self.app,"b")["enabled"])
    def test_stop_after_binding_lost_and_duplicate_physical_alias(self):
        self.switch("a",True,"wechat")
        self.aliases["b"]="physical-a"
        self.assertTrue(self.service.view(self.app,"b")["foreign"])
        with self.assertRaises(self.service.RequestError):self.switch("b",True,"douyin")
        del self.aliases["a"]
        self.assertFalse(self.switch("a",False)["enabled"])
    def test_stale_remote_stop_does_not_cancel_same_phone_replacement(self):
        from phoneflow.console import remote_status
        from unittest.mock import Mock
        for unified in (True,False):
            with self.subTest(unified=unified):
                def start():
                    if unified:
                        self.switch("a",True,"douyin","xhs")
                        return self.sch.list()[0]["id"]
                    spec,resource=watch.make_spec(self.root,self.root/"a.toml","a",None,customer_service=True,agent_mode=True)
                    old=self.sch.create_spec(spec,resource,{"interval_minutes":1})
                    self.sch.enable(old["id"],True,authorized=True,configuration=self.cfg)
                    return old["id"]
                old=start()
                stale=remote_status.view(self.app)
                self.sch.cancel(old)
                newer=start()
                self.assertNotEqual(old,newer)
                self.app.session_unlocks=Mock()
                with patch.object(remote_status,"view",return_value=stale):
                    actual=remote_status.stop(self.app,{"run_id":old,"device":"a"})
                self.assertEqual(actual,{"run_id":old,"status":"too_late"})
                self.assertTrue(self.sch.get(newer)["enabled"])
                self.app.session_unlocks.revoke.assert_not_called()
                self.assertEqual(remote_status.stop(self.app,{"run_id":newer,"device":"a"})["status"],"stop_requested")
                self.assertFalse(self.sch.get(newer)["enabled"])
                self.app.session_unlocks.revoke.assert_called_once_with(newer)

    def test_remote_stop_cannot_change_plan_kind_or_device(self):
        from phoneflow.console import remote_status
        self.switch("a",True,"xhs")
        rid=self.sch.list()[0]["id"]
        row=remote_status.view(self.app)["active"][0]
        for changed in ({**row,"device":"b"},{**row,"workflow":"wechat_ai_service"}):
            with patch.object(remote_status,"view",return_value={"active":[changed]}):
                self.assertEqual(remote_status.stop(self.app,{"run_id":rid,"device":changed["device"]})["status"],"too_late")
            self.assertTrue(self.sch.get(rid)["enabled"])
    def test_permission_separation_and_unavailable_platform(self):
        self.perms.update(provider="openai",allow_private=False,allow_social_private=True)
        self.cfg=model.Settings("https://example.invalid/v1/chat/completions","synthetic",allow_private=False,allow_social_private=True)
        with self.assertRaises(self.service.RequestError):self.switch("a",True,"wechat","douyin")
        self.assertTrue(self.switch("a",True,"douyin")["enabled"])
        self.switch("a",False)
        self.perms.update(allow_private=True,allow_social_private=False)
        self.cfg=model.Settings("https://example.invalid/v1/chat/completions","synthetic",allow_private=True,allow_social_private=False)
        with self.assertRaises(self.service.RequestError):self.switch("a",True,"xhs")
        self.assertTrue(self.switch("a",True,"wechat")["enabled"])


    def test_legacy_draining_plan_cannot_be_bypassed_from_advanced_scheduler(self):
        spec,resource=watch.make_spec(self.root,self.root/"a.toml","a",None,customer_service=True,agent_mode=True)
        old=self.sch.create_spec(spec,resource,{"interval_minutes":1})
        self.sch.enable(old["id"],True,authorized=True,configuration=self.cfg)
        active=self.sch.claim()
        self.assertIsNotNone(active)
        self.sch.enable(old["id"],False)
        candidate=self.sch.create_mobile_agent(self.root/"a.toml","a",["douyin"],{"interval_minutes":1})
        with self.assertRaises(ValueError):self.sch.enable(candidate["id"],True,authorized=True,configuration=self.cfg)
        self.sch.finish(active,"partial","synthetic")
        self.assertTrue(self.sch.enable(candidate["id"],True,authorized=True,configuration=self.cfg)["enabled"])


    def test_advanced_ui_cannot_silently_reactivate_managed_unified_plan(self):
        from phoneflow.console import plans
        self.switch("a",True,"wechat","douyin")
        p=self.sch.list()[0]
        self.sch.enable(p["id"],False)
        self.assertTrue(self.sch.get(p["id"])["service_plan"])
        with self.assertRaises(self.service.RequestError):
            plans.change(self.app,{"op":"enable","id":p["id"],"authorized":True,"authorize_auto":True})
        self.assertFalse(self.sch.get(p["id"])["enabled"])


    def test_saved_paused_unmanaged_mobile_plan_does_not_block_one_switch(self):
        old=self.sch.create_mobile_agent(self.root/"a.toml","a",["douyin"],{"interval_minutes":1})
        self.assertFalse(old["enabled"])
        self.assertTrue(self.switch("a",True,"douyin")["enabled"])
        self.assertFalse(self.sch.get(old["id"])["enabled"])
        with self.assertRaises(ValueError):self.sch.enable(old["id"],True,authorized=True,configuration=self.cfg)
