"""Single-device goal routing with real scheduler and synthetic adapters."""
from contextlib import ExitStack
from tempfile import TemporaryDirectory
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch
from phoneflow import social_private_once as social
from phoneflow.assistant import mobile_agent as mobile,wechat_watch as watch,model
import test_m52_unified_device as baseline
from test_m52_orchestrator import Provider,decision

class GoalTests(TestCase):
    def fixture(self,root,st,*,goal="先查看小红书，再决定是否读取微信",limit=8,parked=True,device_status="ready",coverage="all_registered",platforms=("wechat","douyin","xhs")):
        sch,old,clock,_,_,_,_,cfg=baseline.UnifiedTests().fixture(root,st)
        sch.cancel(old["id"])
        spec,resource=mobile.make_spec(root,root/"fake.toml","lab",list(platforms),goal=goal)
        p=sch.create_spec(spec,resource,{"max_runs":1,"max_calls":limit,"max_items":10,"seconds":300})
        sch.enable(p["id"],True,authorized=True,configuration=cfg)
        seen=[]
        st.enter_context(patch.object(mobile,"application",return_value=SimpleNamespace(work=root,access=SimpleNamespace(status=lambda alias:device_status))))
        def run(app,platform,alias,**kw):
            self.assertFalse(kw["send"]);seen.append(platform)
            return {"results":[{"status":"drafted"}],"status":"partial","coverage":coverage,**({"parked":parked} if parked is not None else {})}
        def wx(*args,stats,**kw):
            seen.append("wechat");stats.update(processed=0,drafted=0,review=0,sent=0,scan_coverage="verified");return "partial","no unread"
        st.enter_context(patch.object(social,"run",side_effect=run));st.enter_context(patch.object(watch,"drive",side_effect=wx))
        return sch,p,seen,cfg

    def test_model_chooses_platform_and_replans_from_receipt(self):
        with TemporaryDirectory() as d,ExitStack() as st:
            sch,p,seen,_=self.fixture(Path(d),st)
            def second(r):
                self.assertEqual(r["last_result"][0],{"platform":"xhs","coverage":"verified","processed":1,"drafted":1,"review":0,"parked":True})
                self.assertNotIn("inspect.xhs",[t["id"] for t in r["available_tools"]]);return decision(r,("inspect.wechat",{}))
            def end(r):return {k:r[k] for k in ("task_id","task_epoch","decision_id")}|{"kind":"complete","reason":"claimed delivery"}
            provider=Provider(lambda r:decision(r,("inspect.xhs",{})),second,end)
            result=sch.tick(lambda _:provider);self.assertEqual(seen,["xhs","wechat"]);self.assertEqual(result["outcome"],"partial")
            view=sch.get(p["id"]);self.assertFalse(view["enabled"]);self.assertEqual(view["last"]["used_calls"],3);self.assertEqual(view["sent_attempts"],0);self.assertNotIn("claimed delivery",view["last"]["reason"])

    def test_unsafe_parking_stops_without_new_model_call(self):
        with TemporaryDirectory() as d,ExitStack() as st:
            sch,p,seen,_=self.fixture(Path(d),st,parked=False)
            provider=Provider(lambda r:decision(r,("inspect.xhs",{})))
            sch.tick(lambda _:provider);self.assertEqual(seen,["xhs"]);self.assertEqual(len(provider.requests),1)

    def test_single_social_goal_cannot_invent_a_safe_exit(self):
        for platform in ("xhs","douyin"):
            for returned in (False,None,1,True):
                with self.subTest(platform=platform,returned=returned),TemporaryDirectory() as d,ExitStack() as st:
                    sch,p,seen,_=self.fixture(Path(d),st,platforms=(platform,),parked=returned)
                    provider=Provider(lambda req:decision(req,("inspect."+platform,{})))
                    sch.tick(lambda _:provider);v=sch.get(p["id"])
                    self.assertEqual(seen,[platform]);self.assertEqual(len(provider.requests),1)
                    self.assertEqual(v["goal_steps"][0]["parked"],int(returned is True))
                    self.assertEqual(v["goal_steps"][0]["drafted"],1)
                    self.assertEqual(v["sent_attempts"],0)
                    self.assertEqual("安全退出未确认" in v["last"]["reason"],returned is not True)

    def test_model_budget_cannot_be_bypassed(self):
        with TemporaryDirectory() as d,ExitStack() as st:
            sch,p,seen,_=self.fixture(Path(d),st,limit=1)
            provider=Provider(lambda r:decision(r,("inspect.douyin",{})))
            sch.tick(lambda _:provider);self.assertEqual(seen,["douyin"]);self.assertEqual(sch.get(p["id"])["last"]["used_calls"],1)

    def test_reject_multiple_unknown_or_foreign_arguments(self):
        for actions in [(('inspect.telegram',{}),),(('inspect.xhs',{'device':'different'}),),(('inspect.xhs',{}),('inspect.wechat',{})),(('send',{}),)]:
            with self.subTest(actions=actions),TemporaryDirectory() as d,ExitStack() as st:
                sch,p,seen,_=self.fixture(Path(d),st)
                result=sch.tick(lambda _:Provider(lambda r:decision(r,*actions)));self.assertEqual(seen,[]);self.assertEqual(result['outcome'],'failed')

    def test_reject_duplicate_after_native_receipt(self):
        with TemporaryDirectory() as d,ExitStack() as st:
            sch,p,seen,_=self.fixture(Path(d),st)
            prov=Provider(lambda r:decision(r,("inspect.xhs",{})),lambda r:decision(r,("inspect.xhs",{})))
            self.assertEqual(sch.tick(lambda _:prov)['outcome'],'failed');self.assertEqual(seen,["xhs"])

    def test_goal_requires_local_harness_one_run_no_auto(self):
        from phoneflow.assistant.goal_plan import validate
        for s in ({'goal':'x','auto':{}},{'goal':'x','max_runs':2},{'goal':'x','model':{'provider':'openai'}},{'goal':'x','service_plan':True},{'goal':''}):
            with self.subTest(s=s),self.assertRaises(ValueError):validate(s)

    def test_late_model_answer_after_pause_cannot_touch_phone(self):
        with TemporaryDirectory() as d,ExitStack() as st:
            sch,p,seen,_=self.fixture(Path(d),st)
            def late(r):
                sch.enable(p["id"],False)
                return decision(r,("inspect.xhs",{}))
            sch.tick(lambda _:Provider(late));self.assertEqual(seen,[]);self.assertFalse(sch.get(p["id"])["enabled"])

    def test_console_goal_create_is_paused_and_explicit(self):
        from types import SimpleNamespace
        from phoneflow.console import plans
        from phoneflow.console.catalog import RequestError
        with TemporaryDirectory() as d,ExitStack() as st:
            root=Path(d);sch,old,_,_,_,_,_,_=baseline.UnifiedTests().fixture(root,st);sch.cancel(old["id"])
            app=SimpleNamespace(work=root,access=SimpleNamespace(binding=lambda alias,**kw:{"config":root/"fake.toml"}))
            st.enter_context(patch.object(plans,"view",side_effect=lambda app:sch.list()))
            launch=st.enter_context(patch.object(plans,"launch_worker"))
            request={"op":"create-mobile-goal","device":"lab","platforms":["xhs"],"goal":"读授权私信并拟稿"}
            created=plans.change(app,request)
            p=next(x for x in created if x.get("goal"));self.assertFalse(p["enabled"]);self.assertEqual(p["max_runs"],1);self.assertIsNone(p["auto"]);launch.assert_not_called()
            for invalid in ({**request,"auto":True},{**request,"goal":None}):
                with self.assertRaises(RequestError):plans.change(app,invalid)

    def test_offline_goal_does_not_spend_model_or_attempt(self):
        with TemporaryDirectory() as d,ExitStack() as st:
            sch,p,seen,_=self.fixture(Path(d),st,device_status="offline")
            provider=Provider();result=sch.tick(lambda _:provider);v=sch.get(p["id"])
            self.assertEqual(result["outcome"],"device_wait");self.assertEqual(v["last"]["used_calls"],0);self.assertEqual(v["goal_steps"],[]);self.assertEqual(seen,[])

    def test_read_limited_persists_and_adapts_after_restart(self):
        from phoneflow.assistant.scheduler import Scheduler
        with TemporaryDirectory() as d,ExitStack() as st:
            sch,p,seen,_=self.fixture(Path(d),st,coverage="bounded_visible")
            def second(r):
                self.assertEqual(r["last_result"][0]["coverage"],"limited")
                self.assertEqual(Scheduler(Path(d)).get(p["id"])["goal_steps"][0]["coverage"],"limited")
                return {k:r[k] for k in ("task_id","task_epoch","decision_id")}|{"kind":"report","reason":"not a receipt"}
            sch.tick(lambda _:Provider(lambda r:decision(r,("inspect.xhs",{})),second));v=Scheduler(Path(d)).get(p["id"])
            self.assertEqual(seen,["xhs"]);self.assertEqual(v["goal_steps"][0]["coverage"],"limited");self.assertIn("未检查",v["last"]["reason"]);self.assertNotIn("not a receipt",v["last"]["reason"])

    def test_adapter_error_retains_attempt_but_no_fabricated_receipt(self):
        from phoneflow.assistant.scheduler import Scheduler
        from phoneflow.device.commands import PhoneOwnerActive
        with TemporaryDirectory() as d,ExitStack() as st:
            sch,p,seen,_=self.fixture(Path(d),st)
            st.enter_context(patch.object(social,"run",side_effect=PhoneOwnerActive()))
            sch.tick(lambda _:Provider(lambda r:decision(r,("inspect.xhs",{}))));v=Scheduler(Path(d)).get(p["id"])
            self.assertFalse(v["enabled"]);self.assertEqual(v["goal_steps"],[{"platform":"xhs","coverage":"unverified","processed":0,"drafted":0,"review":0,"parked":None}])

    def test_budget_exhausted_inside_selected_social_platform_reports_unconfirmed(self):
        from phoneflow.assistant.agent_cycle import BudgetExhausted
        for platform,label in (("douyin","抖音"),("xhs","小红书")):
            with self.subTest(platform=platform),TemporaryDirectory() as d,ExitStack() as st:
                sch,p,seen,_=self.fixture(Path(d),st)
                st.enter_context(patch.object(social,"run",side_effect=BudgetExhausted("fixture")))
                r=sch.tick(lambda _:Provider(lambda req:decision(req,("inspect."+platform,{}))))
                self.assertEqual(r["outcome"],"partial")
                v=sch.get(p["id"])
                self.assertIn("已选但未获回执："+label,v["last"]["reason"])
                self.assertIn("平台回执：无",v["last"]["reason"])
                self.assertEqual(v["goal_steps"][0]["coverage"],"unverified")
                self.assertEqual(v["sent_attempts"],0)

    def test_unconfirmed_wechat_scan_does_not_become_verified(self):
        with TemporaryDirectory() as d,ExitStack() as st:
            sch,p,seen,_=self.fixture(Path(d),st)
            st.enter_context(patch.object(watch,"drive",return_value=("partial","scan not confirmed")))
            def stop(r):
                self.assertEqual(r["last_result"][0]["coverage"],"unavailable")
                return {k:r[k] for k in ("task_id","task_epoch","decision_id")}|{"kind":"wait","reason":"unknown"}
            sch.tick(lambda _:Provider(lambda r:decision(r,("inspect.wechat",{})),stop));v=sch.get(p["id"])
            self.assertEqual(v["goal_steps"][0]["coverage"],"unavailable");self.assertIn("读取未确认",v["last"]["reason"])

    def test_goal_receipt_write_is_fenced_and_not_replayable(self):
        from copy import deepcopy
        from phoneflow.assistant.scheduler import ScopeChanged,Cancelled
        with TemporaryDirectory() as d,ExitStack() as st:
            sch,p,seen,_=self.fixture(Path(d),st);run=sch.claim();bad=deepcopy(run);bad["spec"]["goal"]="foreign goal"
            with self.assertRaises(ScopeChanged):sch.goal_step(bad,"xhs")
            sch.goal_step(run,"xhs")
            with self.assertRaises(ScopeChanged):sch.goal_step(run,"wechat")
            receipt={"platform":"xhs","coverage":"limited","processed":1,"drafted":1,"review":0,"parked":True}
            sch.goal_step(run,"xhs",receipt)
            with self.assertRaises(ScopeChanged):sch.goal_step(run,"xhs",receipt)
            sch.enable(p["id"],False)
            with self.assertRaises(Cancelled):sch.goal_step(run,"wechat")
            self.assertEqual(sch.get(p["id"])["goal_steps"][0]["coverage"],"limited")

    def test_model_timeout_after_first_receipt_keeps_actual_work(self):
        from phoneflow.assistant.scheduler import Scheduler
        with TemporaryDirectory() as d,ExitStack() as st:
            sch,p,seen,_=self.fixture(Path(d),st)
            def timeout(req):raise model.ModelTimeout()
            r=sch.tick(lambda _:Provider(lambda req:decision(req,("inspect.xhs",{})),timeout));self.assertEqual(r["outcome"],"failed")
            self.assertEqual(seen,["xhs"]);v=Scheduler(Path(d)).get(p["id"]);self.assertFalse(v["enabled"]);self.assertEqual(v["goal_steps"][0]["drafted"],1)
            self.assertEqual(sch.tick(lambda _:Provider()),None)

    def test_revoked_frozen_scope_before_adapter_never_reads(self):
        from phoneflow import live
        from copy import deepcopy
        with TemporaryDirectory() as d,ExitStack() as st:
            sch,p,seen,_=self.fixture(Path(d),st)
            real=live.binding.return_value
            def change(r):
                changed=deepcopy(real);changed[0]["_binding"]["revision"]="mutated"
                live.binding.return_value=changed
                return decision(r,("inspect.xhs",{}))
            self.assertEqual(sch.tick(lambda _:Provider(change))["outcome"],"scope_changed");self.assertEqual(seen,[])
            self.assertEqual(sch.get(p["id"])["goal_steps"][0]["coverage"],"unverified")

    def test_event_agent_receives_owner_goal_but_no_send_tool(self):
        import time
        from phoneflow.assistant import agent_reply
        with TemporaryDirectory() as d:
            def decide(r):
                self.assertEqual(r["context"]["owner_goal"],"只查看，不拟稿")
                self.assertFalse(any("send" in t["id"] for t in r["available_tools"]))
                return {k:r[k] for k in ("task_id","task_epoch","decision_id")}|{"kind":"report","reason":"no draft requested"}
            answer,_,_=agent_reply.draft(Path(d),task_id="synthetic",epoch=1,platform="xhs",context=[],profile={},inspect=None,provider=Provider(decide),active=lambda:True,deadline=time.monotonic()+5,owner_goal="只查看，不拟稿")
            self.assertNotIn("text",answer)
