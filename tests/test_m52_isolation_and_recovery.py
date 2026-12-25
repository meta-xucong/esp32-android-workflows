"""M52-I: real loopback console entry and independent fake device identities."""
import json,time
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from threading import Thread
from unittest import TestCase
from unittest.mock import Mock,patch
from copy import deepcopy

from phoneflow.assistant import scheduler as s,mobile_agent as mobile,agent_cycle,screen_recovery as recovery
from phoneflow.console.access import AccessError
from phoneflow import runtime,social_private_once as social
from phoneflow.device.android import LayoutUnavailable
import test_m52_unified_device as fixture
from test_m52_orchestrator import Provider,decision
from test_m52_wechat_native_video_recovery import modal,RecoveryPhone


class ConsoleDispatchTests(TestCase):
    setUp=fixture.ConsoleUnifiedTests.setUp

    def start_http(self):
        from phoneflow.console.__main__ import LocalHandler
        # Actual production HTTP handler, isolated fake Console object;
        # no worker spawn, no device transport, no external publication.
        http=ThreadingHTTPServer(("127.0.0.1",0),LocalHandler);http.local=self.app
        thread=Thread(target=http.serve_forever,daemon=True);thread.start()
        self.addCleanup(http.server_close);self.addCleanup(thread.join,2);self.addCleanup(http.shutdown)
        def req(path,body=None):
            conn=HTTPConnection("127.0.0.1",http.server_port,timeout=6)
            try:
                conn.request("GET" if body is None else "POST","/api/"+path,
                    body=None if body is None else json.dumps(body).encode(),
                    headers={"X-PhoneFlow":"console","Content-Type":"application/json"})
                response=conn.getresponse();data=json.loads(response.read())
                return response.status,data
            finally:conn.close()
        return req

    def test_console_parallel_long_runs_are_independent_and_stop_precisely(self):
        req=self.start_http()
        for alias,platforms in (("a",["wechat","douyin","xhs"]),("b",["xhs","douyin"])):
            code,view=req("mobile-service",{"device":alias,"enabled":True,"platforms":platforms})
            self.assertEqual(code,200,view);self.assertTrue(view["enabled"])
        clock=[time.time()]
        sch=s.Scheduler(self.root,lambda:clock[0])
        one,two=sch.claim(),sch.claim()
        self.assertIsNotNone(one);self.assertIsNotNone(two)
        runs={r["spec"]["device"]:r for r in (one,two)}
        self.assertEqual(set(runs),{"a","b"})
        self.assertNotEqual(runs["a"]["spec"]["bound"]["physical_key"],runs["b"]["spec"]["bound"]["physical_key"])
        for alias,r in runs.items():
            sch.platform_progress(r,r["spec"]["platforms"][0])
            sch.reserve_call(r,1)
        clock[0]+=100 # next slot now overdue; both old leases still live
        self.assertIsNone(sch.claim())
        for alias,r in runs.items():
            self.assertTrue(sch.current(r));v=sch.get(r["plan"])
            self.assertEqual(v["state"],"running")
            self.assertEqual(v["last"]["status"],"running")
            self.assertEqual(v["last"]["used_calls"],1)
            code,api=req("mobile-service?device="+alias)
            self.assertEqual(code,200);self.assertEqual(api["plan"]["state"],"running")
        # A same-name contact on another actual phone never shares grants.
        a,b=runs["a"],runs["b"]
        forged={**a,"id":b["id"]}
        self.assertIsNone(sch.finish(forged,"done","forged"))
        forged=deepcopy(b);forged["spec"]["max_runs"]=1
        self.assertIsNone(sch.finish(forged,"done","forged configuration"))
        self.assertTrue(sch.current(b))
        code,status=req("remote-stop",{"run_id":a["plan"],"device":"b"})
        self.assertEqual(code,400)
        code,status=req("remote-stop",{"run_id":a["plan"],"device":"a"})
        self.assertEqual(code,200,status)
        self.assertFalse(sch.current(a));self.assertTrue(sch.current(b))
        with self.assertRaises(s.Cancelled):sch.reserve_call(a,1)
        sch.reserve_call(b,1)
        sch.finish(a,"cancelled","stopped");sch.finish(b,"partial","other phone done")
        status,rows=req("remote-status")
        self.assertEqual(status,200)
        self.assertEqual({r["device"] for r in rows["active"]},{"b"})
        self.assertEqual(sch.get(b["plan"])["sent_attempts"],0)
        self.assertEqual(sch.get(a["plan"])["sent_attempts"],0)

    def test_slow_model_on_one_phone_cannot_block_other_phone_or_leak_after_stop(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Event
        req=self.start_http()
        for alias,platform in (("a","wechat"),("b","xhs")):
            code,view=req("mobile-service",{"device":alias,"enabled":True,"platforms":[platform]})
            self.assertEqual(code,200,view)
        waiting=Event();released=Event();other_done=Event();commits=[]
        class Fake:
            def complete(self,request,deadline):
                if request["platform"]=="wechat":
                    waiting.set()
                    if not released.wait(8):raise AssertionError("test release timeout")
                return {"synthetic":True}
        def drive(sch,run,provider):
            platform=run["spec"]["platforms"][0]
            o=agent_cycle.Occurrence(sch,run,provider)
            event=o.for_event(agent_cycle.Event("same-visible-revision",platform))
            event.complete({"phase":"agent","private":True,"private_scope":"wechat" if platform=="wechat" else "social",
                            "platform":platform},event.deadline)
            o.check()
            sch.commit(run,lambda:commits.append(run["spec"]["device"]))
            if platform=="xhs":other_done.set()
            return "partial","synthetic"
        scheduler=s.Scheduler(self.root)
        with patch.object(mobile,"drive",side_effect=drive),ThreadPoolExecutor(max_workers=2) as pool:
            try:
                futures=[pool.submit(scheduler.tick,lambda _:Fake()) for _ in range(2)]
                self.assertTrue(waiting.wait(5));self.assertTrue(other_done.wait(5))
                self.assertEqual(commits,["b"])
                rows=req("remote-status")[1]["active"];a=next(r for r in rows if r["device"]=="a")
                self.assertEqual(req("remote-stop",{"run_id":a["run_id"],"device":"a"})[0],200)
            finally:released.set()
            results=[f.result(timeout=8) for f in futures]
        self.assertEqual(commits,["b"])
        self.assertEqual({r["outcome"] for r in results},{"partial","cancelled"})
        self.assertTrue(req("mobile-service?device=b")[1]["enabled"])
        self.assertFalse(req("mobile-service?device=a")[1]["enabled"])

    def test_managed_unlock_http_checks_whole_parent_and_refuses_changed_scope(self):
        req=self.start_http()
        self.assertEqual(req("mobile-service",{"device":"a","enabled":True,"platforms":["wechat","douyin"]})[0],200)
        run=self.sch.claim();body={"plan":run["plan"],"run":run["id"],"epoch":run["epoch"]}
        self.assertEqual(req("runtime-unlock",body),(200,{"status":"ready"}))
        self.app.access.ready.assert_called_once()
        self.app.access.ready.reset_mock()
        with patch.object(social,"contacts",return_value=[]):
            self.assertEqual(req("runtime-unlock",body),(200,{"status":"unlock_binding_changed"}))
        self.app.access.ready.assert_not_called()
        self.app.access.ready.side_effect=runtime.DeviceMismatch()
        self.assertEqual(req("runtime-unlock",body),(200,{"status":"unlock_binding_changed"}))
        self.app.access.ready.reset_mock()
        bad={**body,"epoch":run["epoch"]+1}
        self.assertEqual(req("runtime-unlock",bad),(200,{"status":"authorization_required"}))
        self.app.access.ready.assert_not_called()

    def test_run_limit_is_not_applied_before_current_lease_finishes(self):
        clock=[time.time()];sch=s.Scheduler(self.root,lambda:clock[0])
        p=sch.create_mobile_agent(self.root/"a.toml","a",["douyin"],{"interval_minutes":1,"seconds":240,"max_runs":1})
        sch.enable(p["id"],True,authorized=True,configuration=self.cfg)
        r=sch.claim();clock[0]+=100
        self.assertIsNone(sch.claim())
        self.assertTrue(sch.current(r));self.assertEqual(sch.get(p["id"])["state"],"running")
        sch.finish(r,"partial","completed current finite slot")
        self.assertFalse(sch.get(p["id"])["enabled"])
        self.assertEqual(sch.get(p["id"])["last"]["status"],"partial")

    def test_expired_worker_cannot_report_late_success_or_change_other_lease(self):
        clock=[time.time()];sch=s.Scheduler(self.root,lambda:clock[0])
        for alias in ("a","b"):
            p=sch.create_mobile_agent(self.root/(alias+".toml"),alias,["douyin"],
                {"interval_minutes":1,"seconds":30 if alias=="a" else 240})
            sch.enable(p["id"],True,authorized=True,configuration=self.cfg)
        found={r["spec"]["device"]:r for r in (sch.claim(),sch.claim())}
        a,b=found["a"],found["b"]
        clock[0]+=45
        self.assertEqual(sch.finish(a,"done","stale success"),("interrupted","工作进程已中断"))
        self.assertEqual(sch.get(a["plan"])["last"]["status"],"interrupted")
        self.assertTrue(sch.current(b))
        sch.finish(b,"partial","done independently")


class ScheduleBoundaryTests(TestCase):
    fixture=fixture.UnifiedTests.fixture

    def test_actual_rotations_survive_missed_slots_and_back_to_back_waits(self):
        with TemporaryDirectory() as d,ExitStack() as st:
            sch,p,clock,*_=self.fixture(Path(d),st)
            start=sch.spec(p["id"])["start"]
            first=sch.claim()
            self.assertEqual(sch.platform_order(first),["wechat","douyin","xhs"])
            sch.finish(first,"partial","first")
            clock[0]=start+150;self.assertIsNone(sch.claim())
            clock[0]=start+180;second=sch.claim()
            self.assertEqual(sch.platform_order(second),["douyin","xhs","wechat"])
            sch.finish(second,"device_wait","短暂停顿 · 正在观察；保留待办。")
            clock[0]+=5;third=sch.claim()
            self.assertEqual(sch.platform_order(third),["xhs","wechat","douyin"])
            sch.finish(third,"partial","third")
            clock[0]=start+330;self.assertIsNone(sch.claim())
            clock[0]=start+360;fourth=sch.claim()
            self.assertEqual(sch.platform_order(fourth),["wechat","douyin","xhs"])

    def test_social_access_wait_recovery_and_wrong_phone_pause(self):
        for status,expected,delay in (("human","人工使用",15),("observe","短暂停顿",5),("call","手机通话中",15),("offline","手机未连接",60)):
            with self.subTest(status=status),TemporaryDirectory() as d,ExitStack() as st:
                sch,p,clock,_,_,_,provider,cfg=self.fixture(Path(d),st)
                first=sch.claim();sch.finish(first,"partial","first")
                clock[0]+=60
                with patch.object(social,"run",side_effect=AccessError(status,"synthetic")):
                    result=sch.tick(lambda _:provider)
                self.assertEqual(result["outcome"],"device_wait",result)
                self.assertTrue(result["reason"].startswith(expected),result)
                state=sch.get(p["id"]);self.assertEqual(state["last"]["used_calls"],0)
                self.assertLess(abs(state["next"]-(clock[0]+delay)),2)
        for failure in ("mismatch","account"):
            with self.subTest(failure=failure),TemporaryDirectory() as d,ExitStack() as st:
                sch,p,clock,_,_,_,provider,cfg=self.fixture(Path(d),st)
                first=sch.claim();sch.finish(first,"partial","first");clock[0]+=60
                opts={"side_effect":runtime.DeviceMismatch()} if failure=="mismatch" else {"return_value":{"status":"account_changed","results":[]}}
                with patch.object(social,"run",**opts) as method:
                    result=sch.tick(lambda _:provider)
                self.assertEqual(result["outcome"],"scope_changed",result)
                self.assertFalse(sch.get(p["id"])["enabled"]);method.assert_called_once()

    def test_human_wait_after_model_use_is_not_an_unmetered_retry(self):
        with TemporaryDirectory() as d,ExitStack() as st:
            sch,p,clock,_,_,_,provider,cfg=self.fixture(Path(d),st)
            first=sch.claim();sch.finish(first,"partial","first");clock[0]+=60
            def interrupted(app,platform,alias,*,occurrence,**kw):
                event=occurrence.for_scan(platform)
                event.complete({"phase":"agent","private":True,"private_scope":"social","platform":platform},event.deadline)
                raise AccessError("human","synthetic")
            with patch.object(social,"run",side_effect=interrupted):
                result=sch.tick(lambda _:provider)
            self.assertEqual(result["outcome"],"partial")
            self.assertTrue(result["reason"].startswith("人工使用"))
            self.assertEqual(sch.get(p["id"])["last"]["used_calls"],1)
            self.assertGreater(sch.get(p["id"])["next"],clock[0]+15)

    def test_revocation_between_fast_read_check_and_db_write_is_rejected(self):
        with TemporaryDirectory() as d,ExitStack() as st:
            sch,p,clock,*_=self.fixture(Path(d),st)
            run=sch.claim();projection=mobile.project_wechat(run)
            def race(_):
                sch.cancel(p["id"])
                return True
            with patch.object(sch,"current",side_effect=race):
                with self.assertRaises(s.Cancelled):
                    sch.record_service_read(projection,projection["spec"]["names"][0],
                        {"revision":"test-rev","messages":[{"speaker":"customer","type":"text","text":"synthetic"}]})
            with s.database(sch.work) as db:
                self.assertEqual(db.execute("SELECT count(*) FROM wechat_service_events").fetchone()[0],0)


class ScopedSocialRecoveryTests(TestCase):
    def phone(self,platform,*trees):
        pkg=recovery.PACKAGES[platform]
        for tree in trees:
            for n in tree.iter("node"):n.set("package",pkg)
        p=RecoveryPhone(*trees)
        p.require_focus=lambda value:self.assertEqual(value,pkg)
        p.capture=lambda _:b"synthetic png"
        return p

    def test_social_inbox_dialog_exposes_only_modal_not_other_contact(self):
        for platform in ("douyin","xhs"):
            with self.subTest(platform=platform):
                p=self.phone(platform,modal(),modal(),modal(),modal())
                def first(req):
                    self.assertNotIn("UNAUTHORIZED_CONTACT_SECRET",str(req))
                    self.assertEqual(req["private_scope"],"social")
                    self.assertEqual(req["context"]["observation"]["scope"],"verified_optional_dialog")
                    return decision(req,("ui.inspect",{}))
                def second(req):
                    self.assertNotIn("UNAUTHORIZED_CONTACT_SECRET",str(req))
                    return decision(req,("ui.dismiss",{"label":"稍后再说"}))
                provider=Provider(first,second)
                with patch("phoneflow.device.windows_ocr.pixels",return_value=(1000,2000,bytes(1000*2000*4))),patch("phoneflow.device.windows_ocr.region_jpeg",return_value=b"\xff\xd8test") as crop:
                    self.assertTrue(recovery.ScreenRecovery(p,Path("."),provider=provider,agent=True,private_dialog=True)(platform+".private_inbox",LayoutUnavailable()))
                    self.assertEqual(crop.call_args.args[3],(120,500,880,1300))
                self.assertEqual(p.taps,[(650,1060)])
    def test_known_private_dialog_rechecks_authorization_before_rule_tap(self):
        from xml.etree.ElementTree import SubElement
        trees=[modal(),modal()]
        for t in trees:
            dialog=next(n for n in t.iter("node") if n.get("class")=="android.app.Dialog")
            for i,text in enumerate(("免流量升级","立即安装")):
                SubElement(dialog,"node",{"class":"android.widget.TextView","text":text,"bounds":f"[180,{680+i*100}][800,{745+i*100}]"})
        p=self.phone("xhs",*trees)
        guard=Mock(side_effect=[None,s.ScopeChanged()])
        provider=Provider()
        with self.assertRaises(s.ScopeChanged):
            recovery.ScreenRecovery(p,Path("."),provider=provider,agent=True,private_dialog=True,guard=guard)("xhs.private_inbox",LayoutUnavailable())
        self.assertFalse(p.taps);self.assertFalse(provider.requests)

    def test_fake_or_sensitive_dialog_unscoped_never_transmitted_or_tapped(self):
        for platform in ("douyin","xhs"):
            for page in (modal(other=True),modal(sensitive=True)):
                p=self.phone(platform,page,page)
                def choose(req):
                    self.assertNotIn("UNAUTHORIZED_CONTACT_SECRET",str(req))
                    self.assertEqual(req["context"]["observation"]["labels"],[])
                    return decision(req,("ui.inspect",{}))
                def stop(req):
                    self.assertNotIn("UNAUTHORIZED_CONTACT_SECRET",str(req))
                    return decision(req,("ui.dismiss",{"label":"稍后再说"}))
                with patch.object(p,"capture",side_effect=AssertionError("unscoped screenshot")):
                    self.assertFalse(recovery.ScreenRecovery(p,Path("."),provider=Provider(choose,stop),agent=True,private_dialog=True)(platform+".private_inbox",LayoutUnavailable()))
                self.assertFalse(p.taps);self.assertFalse(p.keys)
