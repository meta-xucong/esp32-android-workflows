from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from phoneflow.assistant import scheduler as s,model,knowledge
from phoneflow.adapters import wechat_inbox as wx

class WatchTests(unittest.TestCase):
    def setUp(self):
        self.work=Path(self.enterContext(TemporaryDirectory()))
        self.time=1780000000
        self.sch=s.Scheduler(self.work,lambda:self.time)
        self.cfg=model.save_settings(self.work,{"endpoint":"http://127.0.0.1:9000/v1/chat/completions","model":"fake","allow_private":True})
        wx.save_scope(self.work,"device","main",["测试联系人"])
        self.spec={"kind":"wechat","task":None,"name":"测试微信","mode":"adb","device":"lab","identity":"device",
                   "account":"main","names":["测试联系人"],"config":"fake","knowledge_scope":"客服A"}
        self.plan=self.sch.create_spec(self.spec,"device",{"interval_minutes":1,"max_calls":2,"max_items":1})

    def test_profile_scope_only_and_local_draft(self):
        wx.mark(self.work,"device","main",{"测试联系人":(1,"unread"),"第三方":(1,"unread")})
        doc=knowledge.stage(self.work,"客服A","产品价","模拟",facts=[{"key":"A款","value":"12","unit":"元"}])
        knowledge.change(self.work,"客服A",doc["id"],"confirm")
        def phone(work,spec,stop,seconds,target=None):
            if not target:wx.mark(work,"device","main",{"测试联系人":(1,"unread"),"第三方":(1,"unread")})
            if target:
                self.assertEqual(target,"测试联系人")
                wx.store_context(work,"device","main",target,{"messages":[{"text":"A款多少"}],"unclassified_lines":[]})
            return True
        calls=[]
        class Fake:
            def __init__(self,config):pass
            def complete(self,req,deadline):
                calls.append(req)
                return {"items":[{"number":1,"fact":"A款"}]} if len(calls)==1 else {"items":[{"number":1,"text":"A款12元"}]}
        self.sch.enable(self.plan["id"],True,authorized=True,configuration=self.cfg)
        with patch("phoneflow.assistant.wechat_watch.check_ready",return_value=True),patch("phoneflow.assistant.wechat_watch.do_phone",side_effect=phone),patch("phoneflow.assistant.wechat_watch.unchanged"),patch("phoneflow.live.execute",side_effect=AssertionError("不得提交")):
            self.assertEqual(self.sch.tick(Fake)["outcome"],"partial")
        self.assertEqual(len(calls),2)
        self.assertTrue(calls[0]["private"])
        self.assertNotIn("测试联系人",str(calls[0]))
        context=wx.get_context(self.work,"device","main","测试联系人")
        self.assertEqual(context["draft"],"A款12元")
        self.assertTrue(context["knowledge_refs"])
        self.assertEqual(self.sch.get(self.plan["id"])["last"]["used_items"],1)

    def test_pending_resumes_after_model_timeout_and_badge_disappears(self):
        from datetime import datetime,UTC
        self.time=int(datetime.now(UTC).timestamp())-120
        self.sch.enable(self.plan["id"],True,authorized=True,configuration=self.cfg)
        targets=[];phase=[0]
        def phone(work,spec,stop,seconds,target=None):
            if target is None:
                if phase[0]==0:
                    wx.mark(work,"device","main",{"测试联系人":(1,"unread")});return True
                return None  # WeChat badge was cleared by opening the chat.
            targets.append(target)
            wx.store_context(work,"device","main",target,{"messages":[{"speaker":"customer","text":"新问题"}],"unclassified_lines":0})
            return True
        class Fake:
            def __init__(self,config):pass
            def complete(self,req,deadline):
                if phase[0]==0:raise model.ModelTimeout()
                return {"items":[{"number":1,"text":"稍后核实"}]}
        with patch("phoneflow.assistant.wechat_watch.check_ready",return_value=True),patch("phoneflow.assistant.wechat_watch.do_phone",side_effect=phone),patch("phoneflow.assistant.wechat_watch.unchanged"),patch("phoneflow.assistant.wechat_watch.send_approved",side_effect=AssertionError("draft only")):
            self.assertEqual(self.sch.tick(Fake)["outcome"],"failed")
            # Advance the simulated discovery date consistently with the simulated clock.
            from datetime import timedelta
            with wx.ledger(self.work) as db:
                db.execute("UPDATE unread SET seen=? WHERE device=? AND account=? AND name=?",((datetime.now(UTC)-timedelta(seconds=30)).isoformat(timespec="seconds"),"device","main","测试联系人"))
            phase[0]=1;self.time+=60
            self.assertEqual(self.sch.tick(Fake)["outcome"],"partial")
            self.assertEqual(wx.get_context(self.work,"device","main","测试联系人")["draft"],"稍后核实")
            self.assertEqual(targets,["测试联系人","测试联系人"])
            self.time+=60;self.sch.tick(Fake)
            self.assertEqual(targets,["测试联系人","测试联系人"])
        self.assertEqual(self.sch.get(self.plan["id"])["sent_attempts"],0)

    def test_old_pending_before_plan_not_adopted_without_new_badge(self):
        from datetime import datetime,UTC,timedelta
        self.time=int(datetime.now(UTC).timestamp())
        wx.mark(self.work,"device","main",{"测试联系人":(1,"unread")})
        with wx.ledger(self.work) as db:
            db.execute("UPDATE unread SET seen=?",((datetime.now(UTC)-timedelta(minutes=5)).isoformat(timespec="seconds"),))
        self.sch.enable(self.plan["id"],True,authorized=True,configuration=self.cfg)
        def phone(work,spec,stop,seconds,target=None):
            self.assertIsNone(target);return None
        with patch("phoneflow.assistant.wechat_watch.check_ready",return_value=True),patch("phoneflow.assistant.wechat_watch.do_phone",side_effect=phone):
            self.assertEqual(self.sch.tick(lambda _:None)["outcome"],"partial")
        self.assertEqual(self.sch.get(self.plan["id"])["last"]["used_calls"],0)

    def test_zero_count_completed_scan_is_data_not_driver_failure(self):
        import json
        from unittest.mock import Mock
        from phoneflow.assistant import wechat_watch
        stop=Mock();stop.is_set.return_value=False
        with patch("phoneflow.assistant.wechat_watch.unchanged",return_value=({"_binding":{}},None,None)),patch("phoneflow.live.execute",return_value={"run_id":"fixture"}),patch("phoneflow.storage.open_store") as store:
            cursor=store.return_value.__enter__.return_value.db.execute.return_value
            cursor.fetchone.return_value=("completed",json.dumps({"count":0,"partial":1}))
            self.assertEqual(wechat_watch.do_phone(self.work,self.spec,stop,10),{"count":0,"partial":1})
            self.assertIsNone(wechat_watch.do_phone(self.work,self.spec,stop,10,target="测试联系人"))
            cursor.fetchone.return_value=("completed",json.dumps({"count":0,"unsupported":1}))
            self.assertIsNone(wechat_watch.do_phone(self.work,self.spec,stop,10))

    def test_completed_empty_partial_scan_distinguishes_unreadable_ui(self):
        self.sch.enable(self.plan["id"],True,authorized=True,configuration=self.cfg)
        def check(result):
            with patch("phoneflow.assistant.wechat_watch.check_ready",return_value=True),patch("phoneflow.assistant.wechat_watch.do_phone",return_value=result):
                return self.sch.tick(lambda _:None)["reason"]
        self.assertIn("有限范围扫描",check({"count":0,"partial":1}));self.time+=60
        self.assertIn("扫描未完成",check(None));self.time+=60
        self.assertIn("没有新增待处理会话",check({"count":0,"partial":0}))
        recent=self.sch.get(self.plan["id"])["recent"]
        self.assertEqual(len(recent),3);self.assertIn("没有新增",recent[0]["reason"])
        self.assertEqual([r["used_calls"] for r in recent],[0,0,0])

    def test_no_private_without_explicit_enable(self):
        with self.assertRaises(ValueError):self.sch.enable(self.plan["id"],True,authorized=True,
                    configuration=model.Settings(self.cfg.endpoint,"fake",allow_private=False))
        self.sch.enable(self.plan["id"],True,authorized=True,configuration=self.cfg)
        model.save_settings(self.work,{"endpoint":self.cfg.endpoint,"model":"fake","allow_private":False})
        self.sch.pause_changed_model()
        self.assertFalse(self.sch.get(self.plan["id"])["enabled"])
        self.assertIsNone(self.sch.tick(lambda _: (_ for _ in ()).throw(AssertionError())))


    def test_automatic_grants_exact_text_contact_and_once(self):
        self.sch.cancel(self.plan["id"])
        self.spec["auto"]={"targets":["测试联系人"],"texts":["收到，稍后确认。"],"max_sends":1}
        p=self.sch.create_spec(self.spec,"device",{"interval_minutes":1})
        self.sch.enable(p["id"],True,authorized=True,configuration=self.cfg)
        run=self.sch.claim()
        self.assertIsNone(self.sch.reserve_send(run,"第三方","r1","收到，稍后确认。"))
        self.assertIsNone(self.sch.reserve_send(run,"测试联系人","r1","收到，已确认。"))
        ident=self.sch.reserve_send(run,"测试联系人","r1","收到，稍后确认。")
        self.assertIsNotNone(ident)
        self.sch.record_send(ident,"unknown")
        self.assertIsNone(self.sch.reserve_send(run,"测试联系人","r1","收到，稍后确认。"))
        self.assertIsNone(self.sch.reserve_send(run,"测试联系人","r2","收到，稍后确认。"))
        self.assertEqual(self.sch.get(p["id"])["sent_attempts"],1)

    def test_watch_calls_existing_approved_send_only_for_exact_template(self):
        self.sch.cancel(self.plan["id"])
        self.spec["auto"]={"targets":["测试联系人"],"texts":["收到，稍后确认。"],"max_sends":1}
        p=self.sch.create_spec(self.spec,"device",{"interval_minutes":1})
        self.sch.enable(p["id"],True,authorized=True,configuration=self.cfg)
        wx.mark(self.work,"device","main",{"测试联系人":(1,"unread")})
        def phone(work,spec,stop,seconds,target=None):
            if not target:wx.mark(work,"device","main",{"测试联系人":(1,"unread")})
            if target:wx.store_context(work,"device","main",target,{"messages":[{"text":"问价格","speaker":"customer"}],"unclassified_lines":0})
            return True
        class Fake:
            def __init__(self,config):pass
            def complete(self,req,deadline):return {"items":[{"number":1,"text":"收到，稍后确认。"}]}
        with patch("phoneflow.assistant.wechat_watch.check_ready",return_value=True),patch("phoneflow.assistant.wechat_watch.do_phone",side_effect=phone),patch("phoneflow.assistant.wechat_watch.unchanged"),patch("phoneflow.assistant.wechat_watch.send_approved",return_value="unknown") as submit:
            self.assertEqual(self.sch.tick(Fake)["outcome"],"partial")
            self.assertEqual(submit.call_count,1)
            self.assertEqual(submit.call_args.args[2],"测试联系人")
            self.assertEqual(submit.call_args.args[4],"收到，稍后确认。")
        self.assertEqual(self.sch.get(p["id"])["sent_attempts"],1)


    def test_reboot_disconnected_before_scan_is_zero_model_and_zero_send(self):
        self.sch.enable(self.plan["id"],True,authorized=True,configuration=self.cfg)
        class NoModel:
            def __init__(self,config):pass
            def complete(self,*args):raise AssertionError("offline phone must not call model")
        with patch("phoneflow.assistant.wechat_watch.check_ready",return_value=False),patch("phoneflow.assistant.wechat_watch.do_phone",side_effect=AssertionError("must not navigate disconnected device")),patch("phoneflow.assistant.wechat_watch.send_approved",side_effect=AssertionError("must not send")):
            result=self.sch.tick(NoModel)
        self.assertEqual(result["outcome"],"partial")
        self.assertEqual(self.sch.get(self.plan["id"])["last"]["used_calls"],0)
        self.assertEqual(self.sch.get(self.plan["id"])["sent_attempts"],0)
        self.assertEqual(self.sch.get(self.plan["id"])["state"],"waiting")

    def test_reboot_after_send_grant_never_replays_on_next_tick(self):
        self.sch.cancel(self.plan["id"])
        self.spec["auto"]={"targets":["测试联系人"],"texts":["收到"],"max_sends":2}
        plan=self.sch.create_spec(self.spec,"device",{"interval_minutes":1,"seconds":10})
        self.sch.enable(plan["id"],True,authorized=True,configuration=self.cfg)
        run=self.sch.claim()
        ident=self.sch.reserve_send(run,"测试联系人","revision-old","收到")
        self.assertIsNotNone(ident)
        # Simulate a process/transport loss after dispatch started but before
        # the worker could record its result. Never retry this revision.
        self.time+=60
        new=self.sch.claim()
        self.assertIsNotNone(new)
        self.assertEqual(self.sch.get(plan["id"])["send_status"],{"unknown":1})
        self.assertIsNone(self.sch.reserve_send(new,"测试联系人","revision-old","收到"))
        self.sch.enable(plan["id"],False)
        from phoneflow.assistant.scheduler import Cancelled
        with self.assertRaises(Cancelled):
            self.sch.reserve_send(new,"测试联系人","revision-new","收到")


    def test_auto_reply_not_sent_after_operator_already_replied(self):
        self.sch.cancel(self.plan["id"])
        self.spec["auto"]={"targets":["测试联系人"],"texts":["收到"],"max_sends":1}
        plan=self.sch.create_spec(self.spec,"device",{"interval_minutes":1})
        self.sch.enable(plan["id"],True,authorized=True,configuration=self.cfg)
        wx.mark(self.work,"device","main",{"测试联系人":(1,"needs_review")})
        def phone(work,spec,stop,seconds,target=None):
            if not target:wx.mark(work,"device","main",{"测试联系人":(1,"needs_review")})
            if target:
                wx.store_context(work,"device","main",target,{"messages":[{"text":"问题","speaker":"customer"},{"text":"已处理","speaker":"operator"}],"unclassified_lines":0})
            return True
        class Fake:
            def __init__(self,config):pass
            def complete(self,req,deadline):return {"items":[{"number":1,"text":"收到"}]}
        with patch("phoneflow.assistant.wechat_watch.check_ready",return_value=True),patch("phoneflow.assistant.wechat_watch.do_phone",side_effect=phone),patch("phoneflow.assistant.wechat_watch.unchanged"),patch("phoneflow.assistant.wechat_watch.send_approved",side_effect=AssertionError("已经人工回复，禁止自动重复回复")):
            self.assertEqual(self.sch.tick(Fake)["outcome"],"partial")
        self.assertEqual(self.sch.get(plan["id"])["sent_attempts"],0)
