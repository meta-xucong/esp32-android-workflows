from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock,patch
import unittest
import time

from phoneflow.assistant import scheduler, model, wechat_watch
from phoneflow.device.screen import Screen
from phoneflow.device.commands import DeviceOffline
from phoneflow.console import plans
from phoneflow.console.access import AccessError

class RecoveryTests(unittest.TestCase):
    def setUp(self):
        self.work=Path(self.enterContext(TemporaryDirectory()))
        self.time=1780000000
        self.sch=scheduler.Scheduler(self.work,lambda:self.time)
        self.cfg=model.save_settings(self.work,{"endpoint":"http://127.0.0.1:9000/v1/chat/completions","model":"fake","allow_private":True})
        self.spec={"kind":"wechat","task":None,"name":"微信测试","mode":"adb","device":"lab","identity":"device",
                   "account":"main","names":["测试"],"config":"fake","knowledge_scope":None,"wake_on_due":True}
        self.plan=self.sch.create_spec(self.spec,"device",{"interval_minutes":1,"max_runs":1})
    def enable(self):
        self.sch.enable(self.plan["id"],True,authorized=True,configuration=self.cfg)
    def test_secure_lock_wait_does_not_consume_budget_or_submit(self):
        self.enable()
        def denied(*args):raise AssertionError("等待锁屏不得操作应用或调用模型")
        with patch.object(wechat_watch,"recover_ready",return_value="locked"),patch.object(wechat_watch,"do_phone",side_effect=denied):
            self.assertEqual(self.sch.tick(lambda _:Mock(complete=Mock(side_effect=denied)))["outcome"],"device_wait")
        p=self.sch.get(self.plan["id"])
        self.assertTrue(p["enabled"]);self.assertEqual(p["runs"],0);self.assertEqual(p["last"]["used_calls"],0)
        self.assertEqual(p["sent_attempts"],0);self.assertIsNone(self.sch.claim())
        self.time+=60
        with patch.object(wechat_watch,"recover_ready",return_value="ready"),patch.object(wechat_watch,"do_phone",return_value=None):
            self.assertEqual(self.sch.tick(lambda _:Mock(complete=Mock(side_effect=denied)))["outcome"],"partial")
        self.assertFalse(self.sch.get(self.plan["id"])["enabled"])
        self.assertEqual(self.sch.get(self.plan["id"])["runs"],1)
    def test_lock_after_model_preserves_draft_without_consuming_send(self):
        from phoneflow.adapters import wechat_inbox as wx
        self.sch.cancel(self.plan["id"])
        self.spec["auto"]={"targets":["测试"],"texts":["收到"],"max_sends":1}
        plan=self.sch.create_spec(self.spec,"device",{"interval_minutes":1})
        wx.save_scope(self.work,"device","main",["测试"])
        wx.mark(self.work,"device","main",{"测试":(1,"unread")})
        self.sch.enable(plan["id"],True,authorized=True,configuration=self.cfg)
        def phone(work,spec,stop,seconds,target=None):
            if not target:wx.mark(work,"device","main",{"测试":(1,"unread")})
            if target:wx.store_context(work,"device","main",target,{"messages":[{"speaker":"customer","text":"你好"}],"unclassified_lines":0})
            return True
        provider=Mock(); provider.complete.return_value={"items":[{"number":1,"text":"收到"}]}
        with patch.object(wechat_watch,"recover_ready",side_effect=["ready","ready","locked"]),patch.object(wechat_watch,"do_phone",side_effect=phone),patch.object(wechat_watch,"unchanged"),patch.object(wechat_watch,"send_approved",side_effect=AssertionError("锁屏时不可发送")):
            self.assertEqual(self.sch.tick(lambda _:provider)["outcome"],"partial")
        self.assertEqual(self.sch.get(plan["id"])["sent_attempts"],0)
        self.assertEqual(wx.get_context(self.work,"device","main","测试")["draft"],"收到")

    def test_temporary_pin_recognition_wait_retries_without_budget(self):
        self.sch.enable(self.plan["id"],True,authorized=True,configuration=self.cfg,session_unlock=True)
        self.sch.unlock_broker=lambda run,stop:"lock_screen_unavailable"
        with patch.object(wechat_watch,"do_phone",side_effect=AssertionError("must not read while waiting")):
            self.assertEqual(self.sch.tick(lambda _:Mock())["outcome"],"device_wait")
        plan=self.sch.get(self.plan["id"])
        self.assertEqual(plan["next"],self.time+15);self.assertEqual(plan["runs"],0)
        self.time+=15
        self.sch.unlock_broker=lambda run,stop:"ready"
        with patch.object(wechat_watch,"do_phone",return_value=None):
            self.assertEqual(self.sch.tick(lambda _:Mock())["outcome"],"partial")
        self.assertFalse(self.sch.get(self.plan["id"])["enabled"])

    def test_confirmed_unlock_resumes_new_slot_not_old_occurrence(self):
        self.enable()
        with patch.object(wechat_watch,"recover_ready",return_value="locked"):
            self.assertEqual(self.sch.tick(lambda _:Mock())["outcome"],"device_wait")
        self.time+=12
        self.assertTrue(self.sch.resume_device_wait(self.plan["id"]))
        self.assertFalse(self.sch.resume_device_wait(self.plan["id"]))
        run=self.sch.claim();self.assertIsNotNone(run)
        self.assertEqual(self.sch.get(self.plan["id"])["runs"],1)
        self.sch.enable(self.plan["id"],False)
        self.assertFalse(self.sch.resume_device_wait(self.plan["id"]))

    def test_pause_switch_and_no_recovery_after_stop(self):
        self.sch.set_recovery(self.plan["id"],False)
        self.assertFalse(self.sch.get(self.plan["id"])["wake_on_due"])
        self.sch.set_recovery(self.plan["id"],True)
        self.enable()
        with self.assertRaises(ValueError):self.sch.set_recovery(self.plan["id"],False)
        self.sch.enable(self.plan["id"],False)
        self.sch.set_recovery(self.plan["id"],False)
        self.assertIsNone(self.sch.tick())
    def test_device_wait_with_used_grant_or_work_is_not_free_retry(self):
        self.enable();run=self.sch.claim();self.sch.reserve_call(run,1)
        self.sch.finish(run,"device_wait","不应重试")
        p=self.sch.get(self.plan["id"])
        self.assertEqual(p["last"]["status"],"partial")
        self.assertEqual(p["runs"],1);self.assertFalse(p["enabled"])
    def test_safe_wake_and_lock(self):
        phone=Mock()
        stop=wechat_watch.Stop(lambda:True,time.monotonic()+30)
        with patch.object(wechat_watch,"unchanged",return_value=({"_lock_key":"recovery-test"}, "x", None)),patch("phoneflow.device.screen.connected_phone",return_value=phone),patch("phoneflow.device.screen.read_screen",return_value=Screen(False,True,False)),patch("phoneflow.device.screen.prepare",return_value=Screen(True,False,False)) as wake,patch("phoneflow.device.screen.enter_pin") as pin:
            self.assertEqual(wechat_watch.recover_ready(self.work,self.spec,stop),"ready")
            wake.assert_called_once_with(phone);pin.assert_not_called()
        with patch.object(wechat_watch,"unchanged",return_value=({"_lock_key":"recovery-test"},"x",None)),patch("phoneflow.device.screen.connected_phone",return_value=phone),patch("phoneflow.device.screen.read_screen",return_value=Screen(True,True,True)),patch("phoneflow.device.screen.prepare") as wake:
            self.assertEqual(wechat_watch.recover_ready(self.work,self.spec,stop),"locked");wake.assert_not_called()
    def test_cancel_and_offline(self):
        stop=wechat_watch.Stop(lambda:False,time.monotonic()+30)
        with patch.object(wechat_watch,"unchanged",return_value=({"_lock_key":"recovery-test"},"x",None)),patch("phoneflow.device.screen.connected_phone") as connect:
            self.assertEqual(wechat_watch.recover_ready(self.work,self.spec,stop),"cancelled")
            connect.assert_not_called()
        stop=wechat_watch.Stop(lambda:True,time.monotonic()+30)
        with patch.object(wechat_watch,"unchanged",return_value=({"_lock_key":"recovery-test"},"x",None)),patch("phoneflow.device.screen.connected_phone",side_effect=DeviceOffline):
            self.assertEqual(wechat_watch.recover_ready(self.work,self.spec,stop),"offline")
    def test_console_uses_existing_unlock_before_enable(self):
        app=SimpleNamespace(work=self.work,access=Mock())
        app.access.ready.side_effect=AccessError("locked","需解锁","challenge")
        body={"op":"enable","id":self.plan["id"],"device":"lab","authorized":True}
        with patch.object(wechat_watch,"unchanged",return_value=({"_binding":{"stable":True}},"x",None)),patch.object(plans,"launch") as launch:
            with self.assertRaises(AccessError):plans.change(app,body)
            launch.assert_not_called()
        self.assertFalse(self.sch.get(self.plan["id"])["enabled"])
        app.access.ready.assert_called_once_with("lab",original={"mode":"adb","binding":{"stable":True}})
        app.access.ready.side_effect=None
        with patch.object(wechat_watch,"unchanged",return_value=({"_binding":{"stable":True}},"x",None)),patch.object(plans,"launch") as launch,patch.object(plans,"view",return_value={}):
            plans.change(app,body);launch.assert_called_once()
        self.assertTrue(self.sch.get(self.plan["id"])["enabled"])

if __name__=="__main__":unittest.main()
