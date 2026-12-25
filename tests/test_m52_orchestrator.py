import tempfile,threading,time,unittest,json
from pathlib import Path
from unittest.mock import patch
from phoneflow.assistant import orchestrator as o,agent_reply,model,harness
from phoneflow import social_private_once

def decision(req,*actions):
    return {k:req[k] for k in ("task_id","task_epoch","decision_id")}|{"kind":"call","actions":[{"id":str(i),"tool":name,"args":args} for i,(name,args) in enumerate(actions)]}

class Provider:
    def __init__(self,*turns):
        self.turns=list(turns);self.requests=[]
    def complete(self,req,deadline):
        self.requests.append(req)
        return self.turns.pop(0)(req)

class M52Tests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.work=Path(self.temp.name)
        self.addCleanup(self.temp.cleanup)
    def draft(self,provider,*,inspect=None,platform="douyin",active=lambda:True,scope=None,context=None):
        return agent_reply.draft(self.work,task_id="event-a",epoch=7,platform=platform,
            context=context or [{"actor":"customer","kind":"text","text":"晚上好"}],
            profile={"instruction":"小满 简短 用空格"},inspect=inspect,provider=provider,active=active,
            deadline=time.monotonic()+10,scope=scope)
    def test_ordinary_text_direct_one_call_no_inspect(self):
        read=[]
        p=Provider(lambda r:decision(r,("conversation.draft",{"text":"晚上好呀","grounded":False})))
        ans,refs,calls=self.draft(p,inspect=lambda:read.append(1))
        self.assertEqual((ans["text"],refs,calls),("晚上好呀",[],1));self.assertEqual(read,[])
        self.assertIn("小满",p.requests[0]["context"]["persona"]["instruction"])
    def test_model_chooses_media_and_changes_reply(self):
        for platform in ("douyin","xhs","wechat"):
            with self.subTest(platform=platform):
                read=[]
                def first(r):
                    self.assertIsNone(r["last_result"])
                    return decision(r,("media.inspect",{}))
                def second(r):
                    self.assertEqual(r["last_result"][0]["evidence"]["caption"],"猫把杯子推倒了")
                    return decision(r,("conversation.draft",{"text":"这猫是真会拆家 哈哈","grounded":False}))
                p=Provider(first,second)
                ans,refs,calls=self.draft(p,platform=platform,inspect=lambda:read.append(1) or {"caption":"猫把杯子推倒了"})
                self.assertEqual((ans["text"],calls,len(read)),("这猫是真会拆家 哈哈",2,1))
                self.assertEqual(p.requests[0]["private_scope"],"wechat" if platform=="wechat" else "social")
    def test_same_unavailable_media_is_not_reopened_blindly(self):
        count=[]
        p=Provider(lambda r:decision(r,("media.inspect",{})),
                   lambda r:decision(r,("media.inspect",{})),
                   lambda r:decision(r,("conversation.draft",{"text":"这段没看清","grounded":False})))
        ans,_,calls=self.draft(p,inspect=lambda:count.append(1))
        self.assertEqual(count,[1]);self.assertEqual(calls,3);self.assertEqual(ans["text"],"这段没看清")
    def test_unknown_media_natural_clarification(self):
        p=Provider(lambda r:decision(r,("media.inspect",{})),
                   lambda r:decision(r,("conversation.draft",{"text":"这条没看清 你说的哪一段","grounded":False})))
        ans,_,calls=self.draft(p,inspect=lambda:None)
        self.assertEqual(calls,2);self.assertIn("没看清",ans["text"])
    def host(self, provider, read, **kwargs):
        return o.Commander(task_id="e",epoch=2,goal="inspect",platform="xhs",tools=[
            o.Tool("ui.observe","observe","read",(),lambda:read.append(1) or {"status":"ok","evidence":"page"}),
            o.Tool("ui.back","back","read",(),lambda:read.append(2) or {"status":"ok"})],
            provider=provider,active=kwargs.get("active",lambda:True),deadline=time.monotonic()+3,
            max_decisions=kwargs.get("max_decisions",2),private=True,private_scope="social")
    def test_batch_two_tools_one_decision(self):
        read=[]
        p=Provider(lambda r:decision(r,("ui.observe",{}),("ui.back",{})),
                   lambda r:{k:r[k] for k in ("task_id","task_epoch","decision_id")}|{"kind":"complete","reason":"observed"})
        result=self.host(p,read).run()
        self.assertEqual(read,[1,2]);self.assertEqual(result["status"],"complete")
    def test_unknown_tool_rejects_whole_batch_before_any_execution(self):
        read=[]
        p=Provider(lambda r:decision(r,("ui.observe",{}),("shell.run",{})))
        with self.assertRaises(o.Invalid):self.host(p,read).run()
        self.assertEqual(read,[])
    def test_wrong_epoch_or_cross_task_late_decision(self):
        for key,bad in [("task_epoch",True),("task_epoch",3),("task_id","other"),("decision_id","old")]:
            read=[]
            p=Provider(lambda r:decision(r,("ui.observe",{}))|{key:bad})
            with self.assertRaises(o.Invalid):self.host(p,read).run()
            self.assertEqual(read,[])
    def test_stop_during_model_prevents_actions(self):
        read=[];active=[True]
        def first(r):
            active[0]=False
            return decision(r,("ui.observe",{}))
        with self.assertRaises(o.Stopped):self.host(Provider(first),read,active=lambda:active[0]).run()
        self.assertEqual(read,[])
    def test_no_repeat_after_budget(self):
        read=[];p=Provider(lambda r:decision(r,("ui.observe",{})))
        host=self.host(p,read,max_decisions=1)
        self.assertEqual(host.run()["status"],"budget_exhausted")
        with self.assertRaises(o.Invalid):host.run()
        self.assertEqual(read,[1])
    def test_draft_cannot_be_followed_by_actions(self):
        read=[]
        p=Provider(lambda r:decision(r,("conversation.draft",{"text":"hi","grounded":False}),("media.inspect",{})))
        with self.assertRaises(model.ModelInvalid):self.draft(p,inspect=lambda:read.append(1))
        self.assertEqual(read,[])
    def test_grounded_without_fact_cannot_propose(self):
        p=Provider(lambda r:decision(r,("conversation.draft",{"text":"肯定有库存","grounded":True})),
                   lambda r:decision(r,("conversation.draft",{"text":"我先确认一下库存","grounded":False})))
        ans,_,calls=self.draft(p);self.assertEqual(calls,2);self.assertEqual(ans["text"],"我先确认一下库存")
    def test_harness_real_mailbox_validates_agent_and_expires(self):
        cfg=model.Settings("local://harness","local",allow_private=True,provider="harness")
        p=harness.HarnessModel(self.work,cfg);result=[];errors=[]
        def worker():
            try:result.append(self.draft(p))
            except Exception as exc:errors.append(exc)
        th=threading.Thread(target=worker);th.start()
        end=time.monotonic()+3
        while not (rows:=harness.pending(self.work)) and time.monotonic()<end:time.sleep(.02)
        self.assertTrue(rows)
        row=rows[0];req=harness.read(self.work,row["id"])["request"]
        # Same real mailbox file, distinct DB connections; restart/retry must
        # never trigger a second wake even with another adapter name.
        self.assertTrue(harness.claim_agent_wake(self.work,row["id"],"synthetic-local"))
        self.assertFalse(harness.claim_agent_wake(self.work,row["id"],"synthetic-local"))
        self.assertFalse(harness.claim_agent_wake(self.work,row["id"],"another"))
        with self.assertRaises(model.ModelInvalid):
            harness.respond(self.work,row["id"],decision(req,("shell.run",{})))
        self.assertTrue(harness.respond(self.work,row["id"],decision(req,("conversation.draft",{"text":"晚上好","grounded":False})))["accepted"])
        th.join(5);self.assertFalse(th.is_alive());self.assertEqual(errors,[])
        self.assertEqual(result[0][0]["text"],"晚上好")
        with self.assertRaises(LookupError):harness.respond(self.work,row["id"],decision(req,("conversation.draft",{"text":"再发一次","grounded":False})))
        self.assertEqual(harness.pending(self.work),[])
        self.assertFalse(harness.claim_agent_wake(self.work,row["id"],"synthetic-local"))
        # A service restart invalidates even a formerly pending decision.
        self.assertEqual(harness.abandon_worker_requests(self.work),0)
    def test_harness_interrupted_worker_rejects_late_result(self):
        cfg=model.Settings("local://harness","local",allow_private=True,provider="harness")
        p=harness.HarnessModel(self.work,cfg);errors=[]
        def worker():
            try:self.draft(p)
            except Exception as exc:errors.append(exc)
        th=threading.Thread(target=worker);th.start()
        end=time.monotonic()+3
        while not (rows:=harness.pending(self.work)) and time.monotonic()<end:time.sleep(.02)
        self.assertTrue(rows);ident=rows[0]["id"];req=harness.read(self.work,ident)["request"]
        self.assertTrue(harness.claim_agent_wake(self.work,ident,"test"))
        self.assertEqual(harness.abandon_worker_requests(self.work),1)
        with self.assertRaises(LookupError):harness.respond(self.work,ident,decision(req,("conversation.draft",{"text":"过期","grounded":False})))
        self.assertFalse(harness.claim_agent_wake(self.work,ident,"test"))
        th.join(4);self.assertFalse(th.is_alive());self.assertIsInstance(errors[0],model.ModelTimeout)

    def test_actual_openai_compatible_transport_agent_contract(self):
        from http.server import ThreadingHTTPServer,BaseHTTPRequestHandler
        seen=[]
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*args):pass
            def do_POST(self):
                data=json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                seen.append(data["messages"][0]["content"])
                req=json.loads(data["messages"][1]["content"])
                answer=decision(req,("conversation.draft",{"text":"晚上好呀","grounded":False}))
                raw=json.dumps({"choices":[{"message":{"content":json.dumps(answer)}}]}).encode()
                self.send_response(200);self.send_header("Content-Length",str(len(raw)));self.end_headers();self.wfile.write(raw)
        server=ThreadingHTTPServer(("127.0.0.1",0),Handler)
        thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        try:
            cfg=model.Settings("http://127.0.0.1:"+str(server.server_port)+"/v1/chat/completions","fake",allow_social_private=True)
            ans,refs,calls=self.draft(model.OpenAIModel(cfg,key=""))
            self.assertEqual(ans["text"],"晚上好呀");self.assertEqual(calls,1)
            self.assertIn("task commander",seen[0])
        finally:server.shutdown();server.server_close()

    def test_new_protocol_private_scope_existing_consent(self):
        cfg=model.Settings("https://example.invalid/v1/chat/completions","api",allow_private=True)
        with self.assertRaises(model.ModelUnavailable):model.authorize_request(cfg,{"phase":"agent","platform":"xhs","private":True,"private_scope":"social"})
    def test_candidate_never_sends_or_touches_session_when_send_requested(self):
        with patch.object(social_private_once,"session") as session:
            with self.assertRaises(social_private_once.TargetUnavailable):
                social_private_once.run(None,"douyin","lab",send=True,agent_draft=True)
            session.assert_not_called()

class RecoveryCandidateTests(unittest.TestCase):
    def scenario(self,phone,provider,capture=None):
        from phoneflow.assistant import screen_recovery as r
        from phoneflow.device.android import LayoutUnavailable
        recovery=r.ScreenRecovery(phone,Path("."),provider=provider,agent=True,
            capture=capture or (lambda *a:"data:image/jpeg;base64,ZmFrZQ=="))
        return recovery("xhs.forward",LayoutUnavailable())

    def test_known_popup_stays_zero_model(self):
        from test_screen_recovery import Phone,page,r
        p=Phone(page(sorted(r.UPGRADE)),page(sorted(r.UPGRADE)))
        provider=Provider()
        self.assertTrue(self.scenario(p,provider));self.assertEqual(len(p.taps),1);self.assertEqual(provider.requests,[])

    def test_ambiguous_popup_ai_reobserves_then_chooses_dismiss(self):
        from test_screen_recovery import Phone,page,LATER
        p=Phone(page(["页面载入中"]),page(["可选升级",LATER]),page(["可选升级",LATER]))
        def first(req):
            self.assertNotIn(LATER,req["context"]["observation"]["labels"])
            return decision(req,("ui.observe",{}))
        def second(req):
            self.assertIn(LATER,req["last_result"][0]["observation"]["dismiss_candidates"])
            return decision(req,("ui.dismiss",{"label":LATER}))
        provider=Provider(first,second)
        self.assertTrue(self.scenario(p,provider));self.assertEqual(len(p.taps),1);self.assertEqual(len(provider.requests),2)

    def test_ai_inspects_unknown_then_back_only_if_current_page_verified(self):
        from test_screen_recovery import Phone,page
        p=Phone(page(["未知无编辑页面"]),page(["未知无编辑页面"]))
        shots=[]
        def second(req):
            self.assertEqual(req["last_result"][0]["image"],"data:image/jpeg;base64,ZmFrZQ==")
            return decision(req,("ui.back",{}))
        provider=Provider(lambda r:decision(r,("ui.inspect",{})),second)
        self.assertTrue(self.scenario(p,provider,lambda *a:shots.append(1) or "data:image/jpeg;base64,ZmFrZQ=="))
        self.assertEqual(shots,[1]);self.assertEqual(p.keys,["BACK"])
        # External change between observation and gesture invalidates it.
        p=Phone(page(["旧页"]),page(["支付确认"],editor=True))
        provider=Provider(lambda r:decision(r,("ui.back",{})),
            lambda r:{k:r[k] for k in ("decision_id","task_id","task_epoch")}|{"kind":"report","reason":"changed"})
        self.assertFalse(self.scenario(p,provider));self.assertEqual(p.keys,[])

    def test_model_cannot_tap_send_or_arbitrary_coordinate(self):
        from test_screen_recovery import Phone,page,LATER
        for tool,args in (("ui.tap",{"x":5,"y":5}),("ui.dismiss",{"label":"发送"})):
            p=Phone(page([LATER]),page([LATER]))
            provider=Provider(lambda r:decision(r,(tool,args)))
            self.assertFalse(self.scenario(p,provider));self.assertEqual(p.taps,[])

class NativeCandidateTests(unittest.TestCase):
    def test_native_entry_draft_restart_and_no_messages_zero_model(self):
        from contextlib import ExitStack
        from test_social_paged_pressure import PagedPressure
        from phoneflow import social_media_reply as media
        for platform in ("douyin","xhs"):
            with self.subTest(platform=platform),tempfile.TemporaryDirectory() as d,ExitStack() as st:
                root=Path(d);app,phone,items=PagedPressure.setup_case(self,root,st,platform,2)
                for h in phone.children:h.unread=0
                calls=[];original=phone.complete
                def complete(req,deadline):
                    if req["phase"]!="agent":return original(req,deadline)
                    calls.append(req)
                    return decision(req,("conversation.draft",{"text":"哈哈 有意思","grounded":False}))
                st.enter_context(patch.object(phone,"complete",side_effect=complete))
                self.assertEqual(social_private_once.run(app,platform,"lab",send=False,agent_draft=True)["status"],"no_unread")
                self.assertEqual(calls,[])
                phone.children[0].unread=1
                first=social_private_once.run(app,platform,"lab",send=False,agent_draft=True)
                self.assertEqual(first["results"][0]["status"],"drafted",first)
                self.assertEqual(first["results"][0]["model_calls"],1)
                pending=media.get_pending(root,items[0].scope)
                self.assertIsNone(social_private_once.prepared_reply(pending))
                self.assertIn("agent_preview",json.loads(pending["evidence"]))
                phone.offset=0
                from types import SimpleNamespace
                # Fresh application object over only the durable pending DB.
                app=SimpleNamespace(work=app.work,access=app.access)
                second=social_private_once.run(app,platform,"lab",send=False,agent_draft=True)
                self.assertTrue(second["results"][0]["reused"],second)
                self.assertEqual(len(calls),1);self.assertEqual(phone.sends,0)
                # New incoming content invalidates the exact source cache.
                phone.children[0].rows.append({"actor":"customer","kind":"text","text":"new question"})
                phone.children[0].unread=1
                third=social_private_once.run(app,platform,"lab",send=False,agent_draft=True)
                self.assertEqual(third["results"][0]["model_calls"],1)
                self.assertEqual(len(calls),2);self.assertEqual(phone.sends,0)

    def test_native_entry_model_selects_original_media(self):
        from contextlib import ExitStack
        from test_social_paged_pressure import PagedPressure
        for platform,kind in (("douyin","video"),("xhs","image")):
            with self.subTest(platform=platform),tempfile.TemporaryDirectory() as d,ExitStack() as st:
                root=Path(d);app,phone,items=PagedPressure.setup_case(self,root,st,platform,2)
                st.enter_context(patch("phoneflow.device.windows_ocr.recovery_jpeg",side_effect=lambda raw,*a,**kw:raw))
                target=phone.children[0];target.reset_round("agent-media",kind)
                target.locked=False;target.awake=True;target.control=phone.control
                phone.children[1].unread=0
                calls=[];original=phone.complete
                def complete(req,deadline):
                    if req["phase"]!="agent":return original(req,deadline)
                    calls.append(req)
                    if len(calls)==1:return decision(req,("media.inspect",{}))
                    assert "Original tutorial agent-media" in str(req["last_result"])
                    return decision(req,("conversation.draft",{"text":"这条真有意思","grounded":False}))
                st.enter_context(patch.object(phone,"complete",side_effect=complete))
                result=social_private_once.run(app,platform,"lab",send=False,agent_draft=True)
                self.assertEqual(result["results"][0]["status"],"drafted",result)
                self.assertEqual(result["results"][0]["model_calls"],2)
                self.assertGreaterEqual(result["results"][0]["vision_calls"],2)
                self.assertEqual(result["results"][0]["total_model_calls"],2+result["results"][0]["vision_calls"])
                self.assertEqual(phone.sends,0)

class NativeJointTests(unittest.TestCase):
    def test_scheduler_native_restart_and_exact_source_reuse(self):
        from contextlib import ExitStack
        from test_social_paged_pressure import PagedPressure
        from phoneflow.assistant import scheduler, mobile_agent
        from phoneflow import social_media_reply as media
        from test_social_scenario_stress import BIND
        for platform in ("douyin","xhs"):
            with self.subTest(platform=platform),tempfile.TemporaryDirectory() as d,ExitStack() as st:
                root=Path(d);app,phone,items=PagedPressure.setup_case(self,root,st,platform,2)
                for h in phone.children:h.unread=0
                calls=[];original=phone.complete
                def complete(req,deadline):
                    if req["phase"]!="agent":return original(req,deadline)
                    calls.append(req)
                    return decision(req,("conversation.draft",{"text":"nice","grounded":False}))
                st.enter_context(patch.object(phone,"complete",side_effect=complete))
                st.enter_context(patch.object(mobile_agent,"application",return_value=app))
                clock=[1780000000];sch=scheduler.Scheduler(root,lambda:clock[0])
                p=sch.create_mobile_agent(root/"fake.toml","lab",[platform],{"interval_minutes":1,"seconds":300,"max_calls":5})
                sch.enable(p["id"],True,authorized=True,configuration=model.load_settings(root))
                self.assertEqual(sch.tick(lambda _:phone)["outcome"],"partial")
                self.assertEqual(sch.get(p["id"])["last"]["used_calls"],0)
                clock[0]+=60;phone.children[0].unread=1
                run=sch.claim()
                self.assertEqual(mobile_agent.drive(sch,run,phone,app=app)[0],"partial")
                self.assertEqual(len(calls),1)
                pending=media.get_pending(root,items[0].scope)
                self.assertIn("agent_preview",json.loads(pending["evidence"]))
                self.assertIsNone(social_private_once.prepared_reply(pending))
                self.assertEqual(sch.recover_abandoned_worker(),1)
                clock[0]+=60;phone.offset=0
                self.assertEqual(sch.tick(lambda _:phone)["outcome"],"partial")
                self.assertEqual(sch.get(p["id"])["last"]["used_calls"],0)
                self.assertEqual(len(calls),1)
                phone.children[0].rows.append({"actor":"customer","kind":"text","text":"next question"})
                phone.children[0].unread=1;clock[0]+=60
                self.assertEqual(sch.tick(lambda _:phone)["outcome"],"partial")
                self.assertEqual(sch.get(p["id"])["last"]["used_calls"],1)
                self.assertEqual(len(calls),2);self.assertEqual(phone.sends,0)

    def test_native_media_nested_calls_share_real_occurrence(self):
        from contextlib import ExitStack
        from test_social_paged_pressure import PagedPressure
        from phoneflow.assistant import scheduler,mobile_agent
        for platform,kind in (("douyin","video"),("xhs","image")):
            with self.subTest(platform=platform),tempfile.TemporaryDirectory() as d,ExitStack() as st:
                root=Path(d);app,phone,items=PagedPressure.setup_case(self,root,st,platform,2)
                st.enter_context(patch("phoneflow.device.windows_ocr.recovery_jpeg",side_effect=lambda raw,*a,**kw:raw))
                target=phone.children[0];target.reset_round("joint-media",kind)
                target.locked=False;target.awake=True;target.control=phone.control
                phone.children[1].unread=0
                calls=[];original=phone.complete
                def complete(req,deadline):
                    calls.append(req["phase"])
                    if req["phase"]!="agent":return original(req,deadline)
                    if calls.count("agent")==1:return decision(req,("media.inspect",{}))
                    self.assertIn("Original tutorial joint-media",str(req["last_result"]))
                    return decision(req,("conversation.draft",{"text":"nice clip","grounded":False}))
                st.enter_context(patch.object(phone,"complete",side_effect=complete))
                st.enter_context(patch.object(mobile_agent,"application",return_value=app))
                sch=scheduler.Scheduler(root,lambda:1780000000)
                p=sch.create_mobile_agent(root/"fake.toml","lab",[platform],{"interval_minutes":1,"seconds":300,"max_calls":10})
                sch.enable(p["id"],True,authorized=True,configuration=model.load_settings(root))
                result=sch.tick(lambda _:phone)
                self.assertEqual(result["outcome"],"partial",result)
                last=sch.get(p["id"])["last"]
                self.assertEqual(last["used_calls"],len(calls))
                self.assertEqual(last["used_items"],1)
                self.assertEqual(calls.count("agent"),2);self.assertGreaterEqual(calls.count("social_media"),2)
                self.assertEqual(phone.sends,0)

    def test_reference_known_and_new_dialog_same_intent_and_cost(self):
        from contextlib import ExitStack
        from test_social_paged_pressure import PagedPressure
        from test_screen_recovery import page,LATER
        from phoneflow.assistant import scheduler,mobile_agent,screen_recovery
        from phoneflow.adapters import social_identity as native
        from phoneflow import social_media_reply as media
        from phoneflow.device.android import LayoutUnavailable
        for platform in ("douyin","xhs"):
            for kind in ("text","video"):
                paired={}
                for variant in (("reference","known","novel") if platform=="xhs" else ("reference","novel")):
                    with self.subTest(platform=platform,kind=kind,variant=variant),tempfile.TemporaryDirectory() as d,ExitStack() as st:
                        root=Path(d);app,phone,items=PagedPressure.setup_case(self,root,st,platform,2)
                        st.enter_context(patch("phoneflow.device.windows_ocr.recovery_jpeg",side_effect=lambda raw,*a,**kw:raw))
                        target=phone.children[0];target.reset_round("paired-intent",kind)
                        target.locked=False;target.awake=True;target.control=phone.control
                        phone.children[1].unread=0
                        overlay=[variant!="reference"];dismissals=[]
                        normal_layout=phone.layout;normal_tap=phone.tap;normal_open=native.own_inbox
                        def layout(**kw):
                            if not overlay[0]:return normal_layout(**kw)
                            tree=page(sorted(screen_recovery.UPGRADE) if variant=="known" else ["发现新版本",LATER])
                            outer=tree.find("node")
                            outer.set("class","android.app.Dialog");outer.set("bounds","[120,60][880,1100]")
                            for n in tree.iter("node"):n.set("package",native.SPECS[platform].package)
                            return tree
                        def tap(x,y):
                            if overlay[0]:overlay[0]=False;dismissals.append((x,y))
                            else:normal_tap(x,y)
                        def open_inbox(*args,**kw):
                            if overlay[0]:raise LayoutUnavailable()
                            return normal_open(*args,**kw)
                        st.enter_context(patch.object(phone,"layout",side_effect=layout))
                        st.enter_context(patch.object(phone,"tap",side_effect=tap))
                        st.enter_context(patch.object(native,"own_inbox",side_effect=open_inbox))
                        calls=[];replies=[];original=phone.complete
                        def complete(req,deadline):
                            calls.append(req["phase"])
                            if req["phase"]!="agent":return original(req,deadline)
                            if req["goal"].startswith("Recover"):
                                return decision(req,("ui.dismiss",{"label":LATER}))
                            replies.append(req)
                            if kind=="video" and len(replies)==1:return decision(req,("media.inspect",{}))
                            if kind=="video":self.assertIn("Original tutorial paired-intent",str(req["last_result"]))
                            return decision(req,("conversation.draft",{"text":"paired reply","grounded":False}))
                        st.enter_context(patch.object(phone,"complete",side_effect=complete))
                        st.enter_context(patch.object(mobile_agent,"application",return_value=app))
                        sch=scheduler.Scheduler(root,lambda:1780000000)
                        plan=sch.create_mobile_agent(root/"fake.toml","lab",[platform],{"interval_minutes":1,"seconds":300,"max_calls":10})
                        sch.enable(plan["id"],True,authorized=True,configuration=model.load_settings(root))
                        result=sch.tick(lambda _:phone)
                        pending=media.get_pending(root,items[0].scope)
                        self.assertEqual(result["outcome"],"partial",result)
                        self.assertIsNotNone(pending,result)
                        evidence=json.loads(pending["evidence"])
                        self.assertIn("agent_preview",evidence,result)
                        self.assertEqual(sch.get(plan["id"])["last"]["used_items"],1)
                        self.assertEqual(sch.get(plan["id"])["last"]["used_calls"],len(calls))
                        self.assertEqual(len(dismissals),int(variant!="reference"));self.assertEqual(phone.sends,0)
                        paired[variant]=(evidence["agent_preview"]["text"],len(calls))
                self.assertEqual(set(paired),{"reference","known","novel"} if platform=="xhs" else {"reference","novel"},"each separate native fixture must produce its own receipt")
                if platform=="xhs":self.assertEqual(paired["reference"],paired["known"])
                self.assertEqual(paired["reference"][0],paired["novel"][0])
                self.assertEqual(paired["novel"][1],paired["reference"][1]+1)

    def test_same_physical_phone_two_platforms_one_lease_and_safe_handoff(self):
        from contextlib import ExitStack,nullcontext
        from test_social_paged_pressure import PagedPressure,PagedHandset
        from phoneflow.assistant import scheduler,mobile_agent
        from phoneflow.adapters import social_identity as native
        from test_social_scenario_stress import BIND
        from unittest.mock import Mock
        with tempfile.TemporaryDirectory() as d,ExitStack() as st:
            root=Path(d);app,dy,items=PagedPressure.setup_case(self,root,st,"douyin",2)
            xhs=PagedHandset("xhs",2)
            for target in xhs.children:
                social_private_once.save_contact(root,"xhs","lab",BIND,native.ContactProof("xhs",target.account,target.contact,target.name,()),authorized=True,test=True)
            phones={"douyin":dy,"xhs":xhs};parks=[];reads=[]
            for platform,phone in phones.items():
                phone.children[1].unread=0
                old_key=phone.key
                def key(k,p=platform,previous=old_key):
                    if k=="HOME":parks.append(p)
                    else:previous(k)
                st.enter_context(patch.object(phone,"key",side_effect=key))
            def session(app,alias,*a,**kw):
                reads.append(kw["background_platform"])
                return nullcontext((phones[reads[-1]],BIND,Mock()))
            st.enter_context(patch.object(social_private_once,"session",side_effect=session))
            st.enter_context(patch.object(mobile_agent,"application",return_value=app))
            calls=[]
            def complete(req,deadline):
                calls.append(req["platform"])
                return decision(req,("conversation.draft",{"text":"paired scope","grounded":False}))
            provider=Mock();provider.complete.side_effect=complete
            sch=scheduler.Scheduler(root,lambda:1780000000)
            p=sch.create_mobile_agent(root/"fake.toml","lab",["douyin","xhs"],{"interval_minutes":1,"seconds":300,"max_calls":4,"max_items":2})
            sch.enable(p["id"],True,authorized=True,configuration=model.load_settings(root))
            other=sch.create_mobile_agent(root/"fake.toml","lab",["xhs"],{"interval_minutes":1})
            with self.assertRaises(ValueError):sch.enable(other["id"],True,authorized=True,configuration=model.load_settings(root))
            result=sch.tick(lambda _:provider)
            self.assertEqual(result["outcome"],"partial",result)
            self.assertEqual(reads,["douyin","xhs"])
            self.assertEqual(parks,reads)
            self.assertEqual(calls,reads)
            self.assertEqual(sch.get(p["id"])["last"]["used_items"],2)
            self.assertEqual(dy.sends+xhs.sends,0)

    def test_background_no_interaction_on_human_or_already_ready(self):
        from types import SimpleNamespace
        from unittest.mock import Mock
        from phoneflow.device import human_priority,screen
        from phoneflow.device.commands import PhoneOwnerActive,PhoneOwnerObserve
        app=SimpleNamespace(access=Mock());phone=Mock();state=Mock()
        with patch.object(human_priority,"admission",return_value=SimpleNamespace(status="ready")) as guard,patch.object(screen,"prepare") as wake:
            social_private_once.prepare_background(app,"lab",phone,{},state,"pkg",None)
            guard.assert_called_once();wake.assert_not_called()
            guard.side_effect=PhoneOwnerActive()
            with self.assertRaises(PhoneOwnerActive):
                social_private_once.prepare_background(app,"lab",phone,{},state,"pkg",None)
            wake.assert_not_called()
            with self.assertRaises(PhoneOwnerObserve):
                social_private_once.prepare_background(app,"lab",phone,{},None,"pkg",None)
            wake.assert_not_called()

    def test_consent_change_blocks_scheduled_native_entry(self):
        from contextlib import ExitStack
        from test_social_paged_pressure import PagedPressure
        from phoneflow.assistant import scheduler,mobile_agent
        from test_social_scenario_stress import BIND
        with tempfile.TemporaryDirectory() as d,ExitStack() as st:
            root=Path(d);app,phone,items=PagedPressure.setup_case(self,root,st,"douyin",2)
            st.enter_context(patch.object(mobile_agent,"application",return_value=app))
            sch=scheduler.Scheduler(root,lambda:1780000000)
            p=sch.create_mobile_agent(root/"fake.toml","lab",["douyin"],{"interval_minutes":1,"seconds":300})
            sch.enable(p["id"],True,authorized=True,configuration=model.load_settings(root))
            social_private_once.revoke(root,"douyin",BIND,items[0].account,items[0].contact)
            with patch.object(social_private_once,"run",side_effect=AssertionError("no native access")):
                self.assertEqual(sch.tick(lambda _:phone)["outcome"],"scope_changed")
            self.assertFalse(sch.get(p["id"])["enabled"])

if __name__=="__main__":unittest.main()
