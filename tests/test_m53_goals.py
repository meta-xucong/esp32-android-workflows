"""Single-device goal routing with real scheduler and synthetic adapters."""
from contextlib import ExitStack
from tempfile import TemporaryDirectory
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch
from phoneflow import social_private_once as social
from phoneflow.assistant import mobile_agent as mobile,wechat_watch as watch,model
import test_m52_unified_device as baseline
from test_m52_orchestrator import Provider,decision

class GoalTests(TestCase):
    def fixture(self,root,st,*,goal="先查看小红书，再决定是否读取微信",limit=8,parked=True):
        sch,old,clock,_,_,_,_,cfg=baseline.UnifiedTests().fixture(root,st)
        sch.cancel(old["id"])
        spec,resource=mobile.make_spec(root,root/"fake.toml","lab",["wechat","douyin","xhs"],goal=goal)
        p=sch.create_spec(spec,resource,{"max_runs":1,"max_calls":limit,"max_items":10,"seconds":300})
        sch.enable(p["id"],True,authorized=True,configuration=cfg)
        seen=[]
        def run(app,platform,alias,**kw):
            self.assertFalse(kw["send"]);seen.append(platform)
            return {"results":[{"status":"drafted"}],"status":"partial","parked":parked}
        def wx(*args,stats,**kw):
            seen.append("wechat");stats.update(processed=0,drafted=0,review=0,sent=0);return "partial","no unread"
        st.enter_context(patch.object(social,"run",side_effect=run));st.enter_context(patch.object(watch,"drive",side_effect=wx))
        return sch,p,seen,cfg

    def test_model_chooses_platform_and_replans_from_receipt(self):
        with TemporaryDirectory() as d,ExitStack() as st:
            sch,p,seen,_=self.fixture(Path(d),st)
            def second(r):
                self.assertEqual(r["last_result"][0],{"platform":"xhs","processed":1,"drafted":1,"review":0,"parked":True})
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
