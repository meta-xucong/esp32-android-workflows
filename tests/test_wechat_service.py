"""One-switch WeChat service: no phone, no model call, no external send."""
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Lock
from types import SimpleNamespace
from unittest.mock import Mock,patch
from phoneflow.assistant import model,records,scheduler
from phoneflow.console import wechat_service as service

class WechatServiceTests(unittest.TestCase):
    def setUp(self):
        self.work=Path(self.enterContext(TemporaryDirectory()))
        self.devices={"a":self.work/"a.toml","b":self.work/"b.toml"}
        self.app=SimpleNamespace(work=self.work,devices=self.devices,lock=Lock(),access=Mock())
        self.app.access.binding.side_effect=lambda alias,**kw:{"config":self.devices[alias]}
        self.app.access.status.return_value="ready"
        self.names={"a":["Meta_test"],"b":["乙测试"]}
        for alias,names in self.names.items():service.wx.save_scope(self.work,"identity-"+alias,"main",names)
        def fake(work,config,alias):
            return ({"_binding":{"stable":True,"device_id":alias,"revision":"orig"},"device":{"reply_profile":"小满"},
                    "apps":{"wechat":{"allowed_recipients":list(self.names[alias])}}},None,None,"identity-"+alias,"main",self.names[alias])
        self.enterContext(patch.object(service.wechat_watch,"binding",side_effect=fake))
        records.preferences(self.work,"remember",{"name":"小满","persona":"短句"})
        self.cfg=model.Settings("local://harness","Dot",provider="harness",allow_private=True)
        self.enterContext(patch.object(model,"load_settings",return_value=self.cfg))
        self.enterContext(patch.object(model,"status",return_value={"ready":True,"provider":"harness","model":"Dot","allow_private":True}))
        self.launch=self.enterContext(patch.object(service.plans,"launch_worker"))
    def switch(self,alias,enabled):
        return service.change(self.app,{"device":alias,"op":"enable","enabled":enabled})
    def test_one_toggle_enables_exact_scope_and_stop_is_idempotent(self):
        self.assertTrue(service.view(self.app,"a")["can_start"])
        v=self.switch("a",True);self.assertTrue(v["enabled"]);self.launch.assert_called_once()
        sch=scheduler.Scheduler(self.work);plan=sch.list()[0];spec=sch.spec(plan["id"])
        self.assertEqual(spec["auto"]["targets"],["Meta_test"]);self.assertTrue(spec["customer_service"]);self.assertTrue(spec["agent_mode"])
        self.assertEqual(spec["reply_binding"]["profile_name"],"小满")
        self.switch("a",True);self.assertEqual(len(sch.list()),1);self.launch.assert_called_once()
        self.switch("b",True)
        self.assertFalse(self.switch("a",False)["enabled"])
        self.assertTrue(service.view(self.app,"b")["enabled"])
        self.assertFalse(self.switch("a",False)["enabled"])
    def test_home_shows_waiting_service_and_exact_stop(self):
        from phoneflow.console import remote_status
        self.app.busy={};self.app.device_labels={}
        self.switch("a",True);self.switch("b",True)
        rows=remote_status.view(self.app)["active"]
        self.assertEqual({r["device"] for r in rows},{"a","b"})
        row=next(r for r in rows if r["device"]=="a")
        self.assertEqual(row["phase"],"等待新消息")
        with self.assertRaises(service.RequestError):
            remote_status.stop(self.app,{"run_id":row["run_id"],"device":"b"})
        self.assertEqual(remote_status.stop(self.app,{"run_id":row["run_id"],"device":"a"})["status"],"stop_requested")
        self.assertTrue(service.view(self.app,"b")["enabled"])
        self.assertFalse(service.view(self.app,"a")["enabled"])

    def test_saved_legacy_plan_does_not_block_switch_but_cannot_run_concurrently(self):
        sch=scheduler.Scheduler(self.work)
        spec,resource=service.wechat_watch.make_spec(self.work,self.devices["a"],"a",None)
        old=sch.create_spec(spec,resource,{})
        self.assertTrue(self.switch("a",True)["enabled"])
        with self.assertRaises(ValueError):sch.enable(old["id"],True,authorized=True,configuration=self.cfg)
        self.switch("a",False)
        self.assertTrue(sch.enable(old["id"],True,authorized=True,configuration=self.cfg)["enabled"])
        with self.assertRaises(service.RequestError):self.switch("a",True)

    def test_offline_missing_scope_and_invalid_mutations_do_not_start(self):
        self.app.access.status.return_value="offline"
        with self.assertRaises(service.RequestError):self.switch("a",True)
        self.app.access.status.return_value="ready";self.names["a"]=[]
        self.assertFalse(service.view(self.app,"a")["can_start"])
        with self.assertRaises(service.RequestError):self.switch("a",True)
        with self.assertRaises(service.RequestError):service.change(self.app,{"device":"a","op":"enable","enabled":"true"})
        self.launch.assert_not_called()
    def test_edit_multiple_exact_names_and_scope_isolation(self):
        v=service.change(self.app,{"device":"a","op":"scope","names":["新好友","Meta_test","新好友"]})
        self.assertEqual(v["contacts"],["Meta_test","新好友"])
        self.assertEqual(service.view(self.app,"b")["contacts"],["乙测试"])
        self.assertTrue(self.switch("a",True)["enabled"])
        sch=scheduler.Scheduler(self.work);run=sch.claim()
        self.assertEqual(run["spec"]["auto"]["targets"],["Meta_test","新好友"])
        with self.assertRaises(service.RequestError):service.change(self.app,{"device":"a","op":"scope","names":[]})
        self.switch("a",False)
        sch.finish(run,"cancelled","模拟任务停止")
        # Old legacy scope editing never implicitly authorizes another auto recipient.
        service.wx.save_scope(self.work,"identity-a","main",["新好友","未经授权"])
        self.assertEqual(service.view(self.app,"a")["contacts"],["新好友"])
        with self.assertRaises(service.RequestError):service.change(self.app,{"device":"a","op":"scope","names":["a\nb"]})
        service.change(self.app,{"device":"a","op":"scope","names":[]})
        self.assertFalse(service.view(self.app,"a")["can_start"])

    def test_service_worker_scan_does_not_request_named_watch(self):
        self.switch("a",True);sch=scheduler.Scheduler(self.work);run=sch.claim()
        spec=run["spec"]
        from phoneflow import live
        from phoneflow.storage import open_store
        from contextlib import contextmanager
        captured=[]
        def run_live(*args,**kw):
            captured.append(kw["snapshot"]);return {"run_id":"fake"}
        db=Mock();db.db.execute.return_value.fetchone.return_value=["completed",'{"count":0}']
        @contextmanager
        def store(*args,**kw):yield db
        with patch.object(live,"execute",side_effect=run_live),patch("phoneflow.storage.open_store",side_effect=store):
            service.wechat_watch.do_phone(self.work,spec,Mock(is_set=lambda:False),30)
            service.wechat_watch.do_phone(self.work,spec,Mock(is_set=lambda:False),30,target="Meta_test")
        self.assertEqual(captured[0]["flow"]["steps"][0]["args"],{"account":"main","list_only":True})
        self.assertEqual(captured[1]["flow"]["steps"][0]["args"],{"account":"main","list_only":True,"target":"Meta_test"})

    def test_native_inbox_send_uses_explicit_service_auth_and_rechecks_before_dispatch(self):
        from phoneflow.publishing import TargetUnavailable
        from phoneflow.adapters import wechat_inbox as wx
        service.change(self.app,{"device":"a","op":"scope","names":["新朋友"]})
        message={"speaker":"customer","type":"text","text":"hello"}
        current={"revision":"r","draft":"答复","draft_stale":False,"refresh_required":False,
                 "messages":[message],"unclassified_lines":0,"knowledge_refs":[]}
        prepare=Mock(return_value=Mock())
        action=wx.send_action(Mock(),Mock(),{"search_mode":"windows_ocr","allowed_recipients":[]}, "identity-a",prepare)
        ctx=SimpleNamespace(output_dir=self.work/"outputs"/"id")
        with patch.object(wx,"get_context",return_value=current),patch("phoneflow.adapters.wechat_context_visual.read",return_value={"messages":[message],"unclassified_lines":0}) as read:
            callback=action.execute(ctx,account="main",target="新朋友",revision="r",text="答复",list_only=True)
            self.assertTrue(prepare.call_args.kwargs["customer_scope"])
            self.assertTrue(read.call_args.kwargs["list_only"])
            self.assertEqual(prepare.call_count,1)
            service.change(self.app,{"device":"a","op":"scope","names":[]})
            with self.assertRaises(TargetUnavailable):callback()
            prepare.return_value.assert_not_called()
            with self.assertRaises(TargetUnavailable):action.execute(ctx,account="main",target="新朋友",revision="r",text="答复",list_only=True)

    def test_individual_add_remove_idempotent_and_device_bound(self):
        for _ in range(2):
            v=service.change(self.app,{"device":"a","op":"scope-add","name":"新增"})
        self.assertEqual(v["contacts"],["Meta_test","新增"])
        self.assertEqual(service.view(self.app,"b")["contacts"],["乙测试"])
        with self.assertRaises(service.RequestError):
            service.change(self.app,{"device":"a","op":"scope-add","name":"假\n名"})
        for _ in range(2):
            v=service.change(self.app,{"device":"a","op":"scope-remove","name":"新增"})
        self.assertEqual(v["contacts"],["Meta_test"])
        self.switch("a",True)
        with self.assertRaises(service.RequestError):
            service.change(self.app,{"device":"a","op":"scope-remove","name":"Meta_test"})

    def test_managed_model_decides_latest_text_independently_of_old_media(self):
        from phoneflow.assistant import wechat_reply
        prior={"messages":[{"speaker":"operator","type":"image"},{"speaker":"customer","type":"image"},{"speaker":"customer","text":"你好"}],"unclassified_lines":0}
        self.assertFalse(wechat_reply.customer_text_ready(prior))
        self.assertTrue(wechat_reply.customer_auto_ready(prior,managed=True,reply_kind="general"))
        self.assertFalse(wechat_reply.customer_auto_ready(prior,managed=False,reply_kind="general"))
        changed_history={**prior,"messages":[{"speaker":"operator","type":"file"},*prior["messages"][1:]]}
        self.assertTrue(wechat_reply.same_latest_turn(prior,changed_history,managed=True))
        self.assertFalse(wechat_reply.same_latest_turn(prior,{"messages":[*prior["messages"],{"speaker":"customer","text":"还有一个问题"}]},managed=True))

        request,_=wechat_reply.build_request(prior,{},automatic_policy="测试")
        request=wechat_reply.prepare_managed_request(request,prior)
        self.assertEqual(request["items"][0]["latest_visible_index"],2)
        self.assertFalse(request["items"][0]["history_coherent"])
        media={"messages":[{"speaker":"customer","type":"image"}],"unclassified_lines":0}
        self.assertFalse(wechat_reply.customer_auto_ready(media,managed=True,reply_kind="general"))
        self.assertTrue(wechat_reply.customer_auto_ready(media,managed=True,reply_kind="clarification"))
        self.assertFalse(wechat_reply.customer_auto_ready({"messages":[{"speaker":"unknown","text":"你好"}]},managed=True,reply_kind="general"))

    def test_managed_owner_takeover_during_ai_keeps_same_pending_draft(self):
        from phoneflow.adapters import wechat_inbox as wx
        self.switch("a",True)
        paused=False
        def broker(run,stop):return "human" if paused else "ready"
        sch=scheduler.Scheduler(self.work,unlock_broker=broker)
        plan=sch.list()[0];reads=[]
        source={"messages":[{"speaker":"customer","type":"text","text":"刚发来的消息"}],"unclassified_lines":0}
        scans=0
        def phone(work,spec,stop,seconds,target=None,**kwargs):
            nonlocal scans
            if target is None:
                if scans==0:wx.mark(work,"identity-a","main",{"Meta_test":(1,"unread")})
                scans+=1
                return {"count":1 if scans==1 else 0}
            reads.append(target)
            wx.store_context(work,"identity-a","main",target,source)
            return {"count":1}
        provider=Mock()
        def ai(req,deadline):
            nonlocal paused
            paused=True
            from test_m52_orchestrator import decision
            self.assertEqual(req["phase"],"agent")
            return decision(req,("conversation.draft",{"text":"收到","grounded":False,"clarification":False,"auto_eligible":True}))
        provider.complete.side_effect=ai
        with patch.object(service.wechat_watch,"do_phone",side_effect=phone),patch.object(service.wechat_watch,"unchanged"),patch.object(service.wechat_watch,"send_approved",return_value="submitted") as send:
            sch.tick(lambda _:provider)
            first=sch.get(plan["id"]);self.assertTrue(first["enabled"])
            self.assertEqual(first["sent_attempts"],0);send.assert_not_called()
            draft=wx.get_context(self.work,"identity-a","main","Meta_test")
            self.assertEqual(draft["draft"],"收到")
            self.assertTrue(wx.automatic_intent(self.work,"identity-a","main","Meta_test",draft["revision"],plan["id"],1))
            # Wait occurs after the native red dot has disappeared.
            sch.clock=lambda:first["next"]
            sch.tick(lambda _:provider);send.assert_not_called()
            paused=False
            next_due=sch.get(plan["id"])["next"];sch.clock=lambda:next_due
            sch.tick(lambda _:provider)
            send.assert_called_once()
            self.assertEqual(provider.complete.call_count,1)
            self.assertEqual(reads,["Meta_test","Meta_test"])
            self.assertEqual(sch.get(plan["id"])["send_status"],{"submitted":1})

    def test_stop_survives_binding_failure(self):
        self.switch("a",True)
        with patch.object(service,"binding",side_effect=ValueError("offline")):
            self.assertTrue(service.view(self.app,"a")["enabled"])
            self.assertFalse(self.switch("a",False)["enabled"])
    def test_service_history_reports_actual_grant_status_not_draft(self):
        self.switch("a",True);sch=scheduler.Scheduler(self.work);run=sch.claim()
        self.assertIsNotNone(run)
        cur={"revision":"r1","messages":[{"speaker":"customer","type":"text","text":"hello"}],
             "current_turn_start":0,"draft":"reply","draft_stale":False,"refresh_required":False,"knowledge_refs":[]}
        sch.record_service_read(run,"Meta_test",cur)
        sch.record_service_read(run,"Meta_test",cur)
        from phoneflow.adapters import wechat_inbox as wx
        from phoneflow.assistant import wechat_reply
        with patch.object(wx,"get_context",return_value=cur),patch.object(wechat_reply,"customer_text_ready",return_value=True):
            grant=sch.reserve_send(run,"Meta_test","r1","reply",reply_kind="general",refs=[],auto_eligible=True)
        self.assertIsNotNone(grant)
        v=service.view(self.app,"a")
        self.assertEqual(len(v["events"]),2)
        self.assertEqual(next(e for e in v["events"] if e["kind"]=="send")["status"],"reserved")
        sch.record_send(grant,"unknown")
        v=service.view(self.app,"a");self.assertEqual(next(e for e in v["events"] if e["kind"]=="send")["status"],"unknown")
        self.assertEqual(service.view(self.app,"b")["events"],[])
        self.switch("a",False)
        self.assertFalse(sch.current(run))

if __name__=="__main__":unittest.main()
