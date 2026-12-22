from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock,patch
import unittest,time
from phoneflow.device import call_state,screen
from phoneflow.device.android import Android
from phoneflow.device.commands import Control,Scripted,PhoneCallActive,PhoneCallStateUnknown
from phoneflow.assistant import scheduler,model,wechat_watch

class CallGuardTests(unittest.TestCase):
    def test_states(self):
        for state in (b"mCallState=1",b"mCallState=0\nmCallState=2",b"mCallState=0\nMODE_IN_COMMUNICATION",b"MODE_RINGTONE"):
            self.assertEqual(call_state.parse(state),"active")
        self.assertEqual(call_state.parse(b"mCallState=0\nMODE_NORMAL"),"idle")
        self.assertEqual(call_state.parse(b"MODE_NORMAL"),"idle")
        self.assertEqual(call_state.parse(b""),"unknown")
    def test_no_input_or_wakeup_during_call(self):
        t=Scripted(b"mCallState=1\nMODE_RINGTONE",b"mCallState=1")
        p=Android(t,Control(),guard_calls=True)
        with self.assertRaises(PhoneCallActive):screen.prepare(p)
        self.assertEqual(t.calls,[("shell","-T",call_state.QUERY)])
        with self.assertRaises(PhoneCallActive):p.tap(100,100)
        self.assertEqual(len(t.calls),2)
        self.assertTrue(all(call==("shell","-T",call_state.QUERY) for call in t.calls))
        t=Scripted(b"MODE_IN_COMMUNICATION")
        p=Android(t,Control(),guard_calls=True)
        with self.assertRaises(PhoneCallActive):p._send(("shell","-T",screen.KEYS),stdin=b"1\n2\n3\n4\n")
        self.assertFalse(any(t.inputs))
    def test_new_idle_state_allows_original_action(self):
        t=Scripted(b"mCallState=2",b"mCallState=0\nMODE_NORMAL",b"mCallState=0",b"")
        p=Android(t,Control(),guard_calls=True)
        with self.assertRaises(PhoneCallActive):p.guard_call(force=True)
        p.guard_call(force=True)
        p.tap(120,50)
        self.assertEqual(t.calls[-1],("shell","input tap 120 50"))
    def test_unverified_call_state_pauses(self):
        p=Android(Scripted(b""),Control(),guard_calls=True)
        with self.assertRaises(PhoneCallStateUnknown):p.key("WAKEUP")
        self.assertEqual(len(p.transport.calls),1)
    def test_short_call_wait_releases_control_to_next_check(self):
        stop=Mock();stop.is_set.return_value=False;stop.wait.return_value=False
        with patch.object(wechat_watch,"recover_ready",side_effect=["call","ready"]):
            self.assertTrue(wechat_watch.action_ready(Path("."),{"wake_on_due":True},stop))
        stop.wait.assert_called_once_with(5)

class CallPlanTests(unittest.TestCase):
    def test_call_wait_uses_no_budget_and_rechecks_sooner(self):
        work=Path(self.enterContext(TemporaryDirectory()));clock=[1780000000]
        sch=scheduler.Scheduler(work,lambda:clock[0])
        cfg=model.save_settings(work,{"endpoint":"local://harness","model":"isolated","provider":"harness","allow_private":True})
        spec={"kind":"wechat","task":None,"name":"call test","mode":"adb","device":"fake","identity":"test","account":"main","names":["test"],"config":"fake","knowledge_scope":None,"wake_on_due":True}
        plan=sch.create_spec(spec,"test",{"interval_minutes":15,"max_runs":1})
        sch.enable(plan["id"],True,authorized=True,configuration=cfg)
        with patch.object(wechat_watch,"recover_ready",return_value="call"),patch.object(wechat_watch,"do_phone",side_effect=AssertionError("during call")):
            r=sch.tick(lambda _:Mock())
        p=sch.get(plan["id"])
        self.assertEqual(r["outcome"],"device_wait")
        self.assertEqual(p["runs"],0);self.assertEqual(p["last"]["used_calls"],0);self.assertEqual(p["sent_attempts"],0)
        self.assertEqual(p["next"],clock[0]+15)
        clock[0]+=15
        with patch.object(wechat_watch,"recover_ready",return_value="ready"),patch.object(wechat_watch,"do_phone",return_value=None):
            self.assertEqual(sch.tick(lambda _:Mock())["outcome"],"partial")
        self.assertFalse(sch.get(plan["id"])["enabled"])

    def test_interrupted_scan_can_resume_already_discovered_unread(self):
        from phoneflow.adapters import wechat_inbox as wx
        work=Path(self.enterContext(TemporaryDirectory()));clock=[int(time.time())]
        sch=scheduler.Scheduler(work,lambda:clock[0])
        cfg=model.save_settings(work,{"endpoint":"local://harness","model":"isolated","provider":"harness","allow_private":True})
        spec={"kind":"wechat","task":None,"name":"call after red dot","mode":"adb","device":"fake","identity":"test","account":"main","names":["test"],"config":"fake","knowledge_scope":None,"wake_on_due":True}
        wx.save_scope(work,"test","main",["test"])
        plan=sch.create_spec(spec,"test",{"interval_minutes":15,"max_runs":1})
        sch.enable(plan["id"],True,authorized=True,configuration=cfg)
        def interrupted(work,spec,stop,seconds,target=None):
            self.assertIsNone(target)
            wx.mark(work,"test","main",{"test":(1,"unread")})
            raise PhoneCallActive
        with patch.object(wechat_watch,"recover_ready",return_value="ready"),patch.object(wechat_watch,"do_phone",side_effect=interrupted):
            self.assertEqual(sch.tick(lambda _:Mock())["outcome"],"device_wait")
        clock[0]+=15
        def continued(work,spec,stop,seconds,target=None):
            if not target:return None
            self.assertEqual(target,"test")
            wx.store_context(work,"test","main",target,{"messages":[{"speaker":"customer","text":"你好"}],"unclassified_lines":0})
            return True
        provider=Mock();provider.complete.return_value={"items":[{"number":1,"text":"你好"}]}
        with patch.object(wechat_watch,"recover_ready",return_value="ready"),patch.object(wechat_watch,"do_phone",side_effect=continued),patch.object(wechat_watch,"unchanged"):
            self.assertEqual(sch.tick(lambda _:provider)["outcome"],"partial")
        self.assertEqual(wx.get_context(work,"test","main","test")["draft"],"你好")

if __name__=="__main__":unittest.main()
