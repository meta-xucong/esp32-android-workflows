from pathlib import Path
from contextlib import nullcontext
from tempfile import TemporaryDirectory
from unittest.mock import Mock,patch
from types import SimpleNamespace
import secrets,time,unittest,threading
from phoneflow.assistant import scheduler,model,wechat_watch
from phoneflow.assistant.unlock_broker import client
from phoneflow.console.session_unlock import SessionUnlocks
from phoneflow.console.access import Access,AccessError
from phoneflow.console.__main__ import Desktop
from phoneflow.device import screen
from phoneflow.device.android import Android
from phoneflow.device.commands import Control,Scripted,PhoneCallActive

class SessionTest(unittest.TestCase):
    def setUp(self):
        self.work=Path(self.enterContext(TemporaryDirectory()))
        self.sch=scheduler.Scheduler(self.work)
        cfg=model.save_settings(self.work,{"endpoint":"local://harness","provider":"harness","model":"fake","allow_private":True})
        self.spec={"kind":"wechat","task":None,"name":"synthetic plan","mode":"adb","device":"lab","identity":"fake","account":"main","names":["fake test"],"config":"fake","knowledge_scope":None,"wake_on_due":True}
        self.plan=self.sch.create_spec(self.spec,"fake",{"interval_minutes":1})
        self.sch.enable(self.plan["id"],True,authorized=True,configuration=cfg,session_unlock=True)
        self.run=self.sch.claim()
        self.grants=SessionUnlocks();self.addCleanup(self.grants.clear)
        self.pin="".join(secrets.choice("0123456789") for _ in range(8))
        self.binding={"stable":True,"key":"synthetic-key"}
        self.grants.authorize(self.plan["id"],self.run["epoch"],"lab",self.binding,self.pin,self.run["spec"]["end"])
    def test_no_pin_in_durable_state_and_restart_revokes(self):
        self.assertTrue(self.grants.authorized(self.plan["id"],self.run["epoch"]))
        self.assertNotIn(self.pin,str(self.sch.spec(self.plan["id"])))
        self.assertNotIn(self.pin,str(self.sch.get(self.plan["id"])))
        fresh=SessionUnlocks()
        self.assertFalse(fresh.authorized(self.plan["id"],self.run["epoch"]))
        self.assertIsNotNone(self.sch.active_run(self.plan["id"],self.run["id"],self.run["epoch"]))
        self.assertIsNone(self.sch.active_run(self.plan["id"],"wrong",self.run["epoch"]))
        self.assertIsNone(self.sch.active_run(self.plan["id"],self.run["id"],self.run["epoch"]+1))
    def test_supervisor_erases_completed_pin_even_without_dashboard_request(self):
        from phoneflow import assistant_worker
        ident=self.plan["id"]; epoch=self.run["epoch"]
        buffer=self.grants._grants[ident]["pin"]
        self.assertFalse(self.grants.authorized(ident,epoch+1))
        self.assertTrue(self.grants.authorized(ident,epoch))
        self.sch.finish(self.run,"done","synthetic completed")
        self.assertFalse(self.sch.get(ident)["enabled"])
        stop=Mock();stop.wait.side_effect=[False,True];stop.is_set.return_value=False
        with patch.object(assistant_worker,"launch") as launch:
            assistant_worker.supervise(self.work,stop,interval=1,session_unlocks=self.grants)
            launch.assert_not_called()
        self.assertFalse(self.grants.authorized(ident,epoch))
        self.assertEqual(buffer,bytearray(len(buffer)))

    def test_call_wait_does_not_consume_grant_successful_unlock_uses_existing_interface(self):
        access=Mock()
        access.ready.side_effect=AccessError("call","incoming")
        with patch.object(wechat_watch,"unchanged",return_value=({"_binding":self.binding},"fake",None)):
            self.assertEqual(self.grants.perform(self.sch,access,self.run),"call")
            access.unlock.assert_not_called()
            self.assertTrue(self.grants.authorized(self.plan["id"],self.run["epoch"]))
            access.ready.side_effect=AccessError("locked","normal keyguard","challenge")
            access.unlock.return_value={"ready":True}
            self.assertEqual(self.grants.perform(self.sch,access,self.run),"ready")
            args=access.unlock.call_args.args[0]
            self.assertEqual(args["challenge"],"challenge")
            self.assertEqual(args["pin"],self.pin)
            self.assertTrue(self.grants.authorized(self.plan["id"],self.run["epoch"]))
    def test_real_access_contract_accepts_same_bound_phone_and_unlocks(self):
        # Exercise actual Access.target/ready/unlock and runtime.check_binding,
        # rather than mocking the whole Access object as the initial tests did.
        from phoneflow.device.queue import Foreground
        access=Access({"lab":(self.work/"phone.toml",None)})
        locked=SimpleNamespace(status="locked",awake=True,locked=True,obstructed=False)
        spec={"_binding":self.binding,"_lock_key":"test-phone","device":{"input_mode":"adb_compat"}}
        with patch.object(wechat_watch,"unchanged",return_value=(spec,"fake",None)), \
             patch("phoneflow.console.access.live.binding",return_value=(spec,"fake",None)), \
             patch("phoneflow.console.access.Foreground",side_effect=lambda key:Foreground(key,self.work/"locks")), \
             patch("phoneflow.console.access.screen.connected_phone") as phone, \
             patch("phoneflow.console.access.screen.prepare",side_effect=[locked,locked]), \
             patch("phoneflow.console.access.screen.recognize_pin_screen",return_value=True), \
             patch("phoneflow.console.access.screen.enter_pin",return_value=True) as enter:
            self.assertEqual(self.grants.perform(self.sch,access,self.run),"ready")
            enter.assert_called_once()
            self.assertEqual(enter.call_args.args,(phone.return_value,self.pin))
            self.assertTrue(callable(enter.call_args.kwargs["on_attempt"]))
            self.assertTrue(self.grants.authorized(self.plan["id"],self.run["epoch"]))

    def test_transient_before_pin_preserves_grant_and_no_extra_dismiss(self):
        access=Mock()
        access.ready.side_effect=AccessError("manual","not a confirmed PIN page")
        with patch.object(wechat_watch,"unchanged",return_value=({"_binding":self.binding},"fake",None)):
            self.assertEqual(self.grants.perform(self.sch,access,self.run),"lock_screen_unavailable")
            access.unlock.assert_not_called()
            self.assertTrue(self.grants.authorized(self.plan["id"],self.run["epoch"]))
            self.assertNotIn("prompted",access.ready.call_args.kwargs)
            access.ready.side_effect=AccessError("locked","normal","challenge")
            access.unlock.return_value={"ready":True}
            self.assertEqual(self.grants.perform(self.sch,access,self.run),"ready")
            access.unlock.assert_called_once()

    def test_second_pin_check_can_fail_before_any_entry_without_revoking(self):
        access=Mock()
        access.ready.side_effect=AccessError("locked","normal","challenge")
        access.unlock.side_effect=AccessError("manual","layout changed before entry")
        with patch.object(wechat_watch,"unchanged",return_value=({"_binding":self.binding},"fake",None)):
            self.assertEqual(self.grants.perform(self.sch,access,self.run),"lock_screen_unavailable")
            self.assertTrue(self.grants.authorized(self.plan["id"],self.run["epoch"]))
            access.unlock.side_effect=None
            access.unlock.return_value={"ready":True}
            self.assertEqual(self.grants.perform(self.sch,access,self.run),"ready")

    def test_failed_entry_revokes_and_never_guesses_again(self):
        access=Mock()
        access.ready.side_effect=AccessError("locked","normal","challenge")
        def failed(*args,**kwargs):
            kwargs["on_attempt"]()
            raise AccessError("manual","failed")
        access.unlock.side_effect=failed
        with patch.object(wechat_watch,"unchanged",return_value=({"_binding":self.binding},"fake",None)):
            self.assertEqual(self.grants.perform(self.sch,access,self.run),"unlock_failed")
            self.assertFalse(self.grants.authorized(self.plan["id"],self.run["epoch"]))
            self.assertEqual(self.grants.perform(self.sch,access,self.run),"authorization_required")
        access.unlock.assert_called_once()
    def test_scope_change_and_pause_stop_before_touching(self):
        access=Mock()
        with patch.object(wechat_watch,"unchanged",return_value=({"_binding":{"stable":True,"key":"changed"}},"fake",None)):
            self.assertEqual(self.grants.perform(self.sch,access,self.run),"unlock_binding_changed")
        access.ready.assert_not_called()
        self.grants.authorize(self.plan["id"],self.run["epoch"],"lab",self.binding,self.pin,self.run["spec"]["end"])
        self.sch.enable(self.plan["id"],False)
        self.assertEqual(self.grants.perform(self.sch,access,self.run),"authorization_required")
        access.ready.assert_not_called()
    def test_backend_can_resume_locked_plan_through_broker_without_pin(self):
        stop=wechat_watch.Stop(lambda:True,time.monotonic()+20)
        seen=[]
        self.sch.unlock_broker=lambda run,stop:seen.append(run["id"]) or "ready"
        with patch.object(wechat_watch,"recover_ready",side_effect=AssertionError("valid session must own recovery")):
            self.assertTrue(wechat_watch.action_ready_for_plan(self.sch,self.run,stop))
        self.assertEqual(seen,[self.run["id"]])

    def test_missing_session_grant_falls_back_only_to_no_password_recovery(self):
        stop=wechat_watch.Stop(lambda:True,time.monotonic()+20)
        self.sch.unlock_broker=lambda run,stop:"authorization_required"
        with patch.object(wechat_watch,"recover_ready",return_value="ready") as fallback:
            self.assertEqual(wechat_watch.recovery_for_plan(self.sch,self.run,stop),"ready")
            fallback.assert_called_once()
        with patch.object(wechat_watch,"recover_ready",return_value="locked"):
            self.assertEqual(wechat_watch.recovery_for_plan(self.sch,self.run,stop),"authorization_required")

class EnrollmentTest(unittest.TestCase):
    def test_ui_plan_enrollment_is_explicit_and_pause_revokes(self):
        from phoneflow.console import plans
        work=Path(self.enterContext(TemporaryDirectory()));sch=scheduler.Scheduler(work)
        cfg=model.save_settings(work,{"endpoint":"local://harness","provider":"harness","model":"fake","allow_private":True})
        spec={"kind":"wechat","task":None,"name":"test","mode":"adb","device":"lab","identity":"fake","account":"main","names":["fake test"],"config":"fake","knowledge_scope":None,"wake_on_due":True}
        p=sch.create_spec(spec,"fake",{})
        access=Mock();grants=SessionUnlocks();self.addCleanup(grants.clear)
        app=SimpleNamespace(work=work,access=access,session_unlocks=grants,unlock_broker_url="http://127.0.0.1:8765")
        pin="".join(secrets.choice("0123456789") for _ in range(8))
        body={"op":"enable","id":p["id"],"device":"lab","authorized":True,"authorize_auto":False,"authorize_unlock":True,"unlock_pin":pin}
        access.target.return_value=nullcontext((Mock(),{"stable":True}))
        access.ready.side_effect=AssertionError("enrollment must not prepare lock screen")
        access.unlock.side_effect=AssertionError("enrollment must not enter credentials")
        with patch.object(wechat_watch,"unchanged",return_value=({"_binding":{"stable":True}},"fake",None)),patch.object(plans,"launch_worker"),patch.object(plans,"view",return_value={}):
            plans.change(app,body)
            access.target.assert_called_once_with("lab",original={"mode":"adb","binding":{"stable":True}})
            access.ready.assert_not_called()
            access.unlock.assert_not_called()
            self.assertNotIn("unlock_pin",body)
            live=sch.get(p["id"])
            self.assertTrue(live["session_unlock"])
            self.assertTrue(grants.authorized(p["id"],live["epoch"]))
            self.assertNotIn(pin,str(sch.spec(p["id"])))
            plans.change(app,{"op":"pause","id":p["id"]})
            self.assertFalse(grants.authorized(p["id"],live["epoch"]))

class BrokerTest(unittest.TestCase):
    def test_socket_loopback_worker_only_sends_current_run_identity(self):
        work=Path(self.enterContext(TemporaryDirectory()))
        with Desktop(work,[],0) as server:
            thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
            try:
                sch=scheduler.Scheduler(work)
                cfg=model.save_settings(work,{"endpoint":"local://harness","provider":"harness","model":"fake","allow_private":True})
                spec={"kind":"wechat","task":None,"name":"fake","mode":"adb","device":"lab","identity":"fake","account":"main","names":["test"],"config":"fake","knowledge_scope":None,"wake_on_due":True}
                plan=sch.create_spec(spec,"fake",{"interval_minutes":1})
                sch.enable(plan["id"],True,authorized=True,configuration=cfg,session_unlock=True)
                run=sch.claim()
                stop=wechat_watch.Stop(lambda:True,time.monotonic()+10)
                broker=client(server.local.unlock_broker_url)
                with patch.object(server.local.session_unlocks,"perform",return_value="ready") as perform:
                    self.assertEqual(broker(run,stop),"ready")
                    perform.assert_called_once()
                    self.assertEqual(perform.call_args.args[2]["id"],run["id"])
                    self.assertEqual(broker({**run,"id":"wrong"},stop),"authorization_required")
                    self.assertEqual(perform.call_count,1)
                with self.assertRaises(ValueError):client("https://example.invalid")
            finally:server.shutdown();thread.join(3)

class CallRaceTests(unittest.TestCase):
    def test_call_begins_after_idle_before_actual_tap(self):
        tr=Scripted(b"mCallState=0\nMODE_NORMAL",b"mCallState=1\nMODE_RINGTONE")
        ph=Android(tr,Control(),guard_calls=True)
        ph.guard_call(force=True)
        with self.assertRaises(PhoneCallActive):ph.tap(20,30)
        self.assertEqual(len(tr.calls),2)
        self.assertTrue(all("dumpsys telephony.registry" in c[-1] for c in tr.calls))

    def test_idle_telephony_does_not_dismiss_still_occluded_keyguard(self):
        raw=b"mWakefulness=Awake\nshowing=true\noccluded=true\n"
        tr=Scripted(raw,raw)
        ph=Android(tr,Control())
        ph.pause=lambda _:None
        state=screen.prepare(ph)
        self.assertTrue(state.obstructed)
        self.assertEqual(tr.calls,[("shell","-T",screen.STATE),("shell","-T",screen.STATE)])

if __name__=="__main__":unittest.main()
