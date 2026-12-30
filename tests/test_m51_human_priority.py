"""M51 no-phone tests: physical activity, conservative fallback and resume."""
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock,patch
from phoneflow.device import human_priority as h
from phoneflow.device import screen
from phoneflow.device.android import Android
from phoneflow.device.commands import Control,PhoneOwnerActive,Result,Scripted


class HumanPriority(unittest.TestCase):
    def setUp(self):
        self.directory=Path(self.enterContext(TemporaryDirectory()))
        self.now=1000.
        self.state=h.State("a",self.directory,lambda:self.now)

    def advance(self,s):self.now+=s

    def test_accidental_single_touch_recovers_after_quiet_window(self):
        self.state.event("down")
        self.assertEqual(self.state.view(),"observe")
        with self.assertRaises(PhoneOwnerActive):self.state.guard()
        self.advance(.2);self.state.event("up")
        self.advance(3);self.assertEqual(self.state.view(),"observe")
        self.advance(1.1);self.state.guard()

    def test_continuous_touch_requires_30_seconds_after_last_release(self):
        self.state.event("down");self.advance(.1);self.state.event("up")
        self.advance(2);self.state.event("down")
        self.assertEqual(self.state.view(),"human")
        self.advance(.2);self.state.event("up");self.advance(29.5)
        with self.assertRaises(PhoneOwnerActive):self.state.guard()
        self.advance(.6);self.state.guard()

    def test_long_press_and_no_release_not_idle(self):
        self.state.event("down");self.advance(60)
        self.assertEqual(self.state.view(),"human")
        self.state.event("up");self.advance(29)
        with self.assertRaises(PhoneOwnerActive):self.state.guard()
        self.advance(2);self.state.guard()

    def test_disconnect_in_touch_is_not_an_up_event(self):
        self.state.event("down");self.state.event("lost")
        self.assertEqual(self.state.view(),"human")
        self.advance(31);self.state.guard()

    def test_two_physical_devices_isolated_and_reopened_state_durable(self):
        self.state.event("down")
        other=h.State("b",self.directory,lambda:self.now);other.guard()
        with self.assertRaises(PhoneOwnerActive):h.State("a",self.directory,lambda:self.now).guard()

    def test_exact_touchscreen_filter_no_keyboard_or_ambiguous_source(self):
        touch=b"add device 1: /dev/input/event6\n BTN_TOUCH ABS_MT_POSITION_X ABS_MT_POSITION_Y\n"
        keyboard=b"add device 2: /dev/input/event0\n KEY_A KEY_ENTER\n"
        self.assertEqual(h.touch_node(touch+keyboard),"/dev/input/event6")
        self.assertIsNone(h.touch_node(keyboard))
        self.assertIsNone(h.touch_node(touch+touch.replace(b"event6",b"event8")))
        self.assertIsNone(h.touch_node(touch.replace(b"ABS_MT_POSITION_Y",b"BTN_TOOL_FINGER")))

    def test_focus_exact_component_and_no_screen_content_needed(self):
        data=b"  mCurrentFocus=Window{abc u0 com.tencent.mm/com.tencent.mm.ui.LauncherUI}\n"
        self.assertEqual(h.focus(data),("com.tencent.mm","com.tencent.mm.ui.LauncherUI"))
        self.assertIsNone(h.focus(data+data))
        self.assertIsNone(h.focus(b"mCurrentFocus=Window{abc u0 NotificationShade}"))
        self.assertEqual(h.classify(("com.tencent.mm","CameraUI"),"com.tencent.mm"),"human")
        self.assertEqual(h.classify(("com.tencent.mm","ReaderUI"),"com.tencent.mm"),"human")
        self.assertEqual(h.classify(("com.tencent.mm","VideoPlayerUI"),"com.tencent.mm",during=True),"target")
        self.assertEqual(h.classify(("com.android.camera","Camera"),"com.tencent.mm"),"human")
        self.assertEqual(h.classify(("com.android.launcher3","Launcher"),"com.tencent.mm"),"launcher")
        self.assertEqual(h.classify(("com.zte.cn.doubleapp","Chooser"),"com.tencent.mm",during=True),"chooser")

    def test_zte_observed_default_home_not_false_human_pause(self):
        p=Mock()
        p.shell.return_value=b"mCurrentFocus=Window{aa u0 com.zte.mifavor.launcher/com.android.launcher3.uioverrides.QuickstepLauncher}"
        p.keyboard_visible.return_value=False
        self.state.pause_foreground()
        self.advance(31)
        h.foreground_guard(p,self.state,"com.tencent.mm",admit=True)
        self.assertFalse(self.state.was_human())
        self.assertEqual(h.classify(("com.zte.mifavor.launcher","com.android.launcher3.uioverrides.QuickstepLauncher"),"com.ss.android.ugc.aweme"),"launcher")
        self.assertEqual(h.classify(("com.zte.mifavor.launcher",".Settings"),"com.tencent.mm"),"human")
        self.assertEqual(h.classify(("com.other","com.android.launcher3.uioverrides.QuickstepLauncher"),"com.tencent.mm"),"human")
        p.tap.assert_not_called();p.capture.assert_not_called()

    def test_foreign_foreground_renews_pause_without_any_gesture(self):
        p=Mock()
        p.shell.return_value=b"mCurrentFocus=Window{aa u0 com.other/.Main}"
        for _ in range(2):
            with self.assertRaises(PhoneOwnerActive):h.foreground_guard(p,self.state,"com.tencent.mm",admit=True)
            self.advance(31)
        p.shell.return_value=b"mCurrentFocus=Window{aa u0 com.tencent.mm/.LauncherUI}"
        p.keyboard_visible.return_value=False
        h.foreground_guard(p,self.state,"com.tencent.mm",admit=True)
        p.tap.assert_not_called();p.key.assert_not_called();p.capture.assert_not_called()

    def test_open_editor_at_admission_yields_even_without_touch_source(self):
        p=Mock();p.shell.return_value=b"mCurrentFocus=Window{aa u0 com.tencent.mm/.ChattingUI}"
        p.keyboard_visible.return_value=True
        with self.assertRaises(PhoneOwnerActive):h.foreground_guard(p,self.state,"com.tencent.mm",admit=True)
        p.key.assert_not_called()

    def test_sleeping_allows_normal_unlock_only_when_no_human(self):
        p=Mock();p.shell.return_value=b"TouchStates: <no displays touched>"
        locked=screen.Screen(False,True,False)
        with patch.object(screen,"read_screen",return_value=locked):
            self.assertEqual(h.admission(p,self.state,"com.tencent.mm"),locked)
            self.state.event("down")
            with self.assertRaises(PhoneOwnerActive):h.admission(p,self.state,"com.tencent.mm")
        p.key.assert_not_called()

    def test_aggregate_current_touch_blocks_before_evdev_starts(self):
        p=Mock();p.shell.return_value=b"TouchStates:"
        with patch.object(screen,"read_screen",return_value=screen.Screen(True,False,False)):
            with self.assertRaises(PhoneOwnerActive):h.admission(p,self.state,"com.tencent.mm")
        self.assertEqual(self.state.view(),"human")

    def test_automation_commands_do_not_synthesize_physical_activity(self):
        transport=Scripted();p=Android(transport,Control());p.owner_state=self.state
        p.tap(1,2);self.assertEqual(self.state.view(),"clear")
        self.state.event("down")
        with self.assertRaises(PhoneOwnerActive):p.tap(3,4)
        self.assertEqual(len(transport.calls),1)
        # Read-only status queries remain permitted; no image reads.
        p.shell("true")
        with self.assertRaises(PhoneOwnerActive):p._send(("exec-out","screencap","-p"))
        self.assertEqual(len(transport.calls),2)

    def test_inflight_command_is_interrupted_not_replayed(self):
        outer=self
        class Interrupted:
            def run(self,args,control,stdin=None):
                outer.state.event("down")
                control.remaining()
                return Result(b"",0)
        p=Android(Interrupted(),Control());p.owner_state=self.state
        with self.assertRaises(PhoneOwnerActive):p.key("BACK")

    def test_no_new_background_tap_when_focus_changes_inside_same_app(self):
        p=Android(Scripted(b"mCurrentFocus=Window{abc u0 com.tencent.mm/.CameraUI}"),Control())
        p.owner_state=self.state;p.owner_package="com.tencent.mm"
        with self.assertRaises(PhoneOwnerActive):p.tap(10,10)
        self.assertEqual(len(p.transport.calls),1)

    def test_unknown_transient_then_repeated_foreground_change(self):
        from phoneflow.device.commands import PhoneOwnerObserve
        p=Mock();p.shell.return_value=b"mCurrentFocus=null"
        with self.assertRaises(PhoneOwnerObserve):h.foreground_guard(p,self.state,"com.tencent.mm",admit=True)
        self.advance(5)
        with self.assertRaises(PhoneOwnerActive):h.foreground_guard(p,self.state,"com.tencent.mm",admit=True)
        self.assertEqual(self.state.view(),"human")

    def test_reading_static_chat_after_human_use_is_not_idle(self):
        self.state.pause_foreground();self.advance(31)
        p=Mock();p.shell.return_value=b"mCurrentFocus=Window{aa u0 com.tencent.mm/.ChattingUI}";p.keyboard_visible.return_value=False
        with self.assertRaises(PhoneOwnerActive):h.foreground_guard(p,self.state,"com.tencent.mm",admit=True)
        self.advance(31)
        p.shell.return_value=b"mCurrentFocus=Window{aa u0 com.tencent.mm/.LauncherUI}"
        h.foreground_guard(p,self.state,"com.tencent.mm",admit=True)
        self.assertFalse(self.state.was_human())

    def test_intercepted_process_transport_never_starts_physical_observer(self):
        from phoneflow.device.commands import Process
        p=Android(Process("fixture-adb"),Control())
        with patch.object(Process,"run",side_effect=AssertionError("no real adb")),patch.object(h.Observer,"start") as start:
            with h.observe(p,"fixture") as owner:self.assertIsNone(owner)
            start.assert_not_called()

    def test_paused_app_camera_is_common_to_non_wechat_workflow(self):
        phone=Android(Scripted(b"mCurrentFocus=Window{abc u0 com.xingin.xhs/.CameraUI}"),Control())
        phone.owner_state=self.state
        with self.assertRaises(PhoneOwnerActive):phone.capture("com.xingin.xhs")
        self.assertEqual(len(phone.transport.calls),1)

    def test_worker_observer_stops_when_original_switch_disabled(self):
        sch=Mock();sch.work=self.directory
        sch.spec.side_effect=lambda ident:{"customer_service":True,"identity":ident}
        def unchanged(work,spec):
            return {"_lock_key":spec["identity"],"device":{"driver":"adb"}},"fake",None
        from phoneflow.assistant import wechat_watch
        a={"enabled":True,"kind":"wechat","id":"a"}
        b={"enabled":True,"kind":"wechat","id":"b"}
        items={}
        def observer(key,factory):
            item=Mock();item.thread.is_alive.return_value=True;item.start.return_value=item;items[key]=item
            return item
        with patch.object(wechat_watch,"unchanged",side_effect=unchanged),patch.object(h,"Observer",side_effect=observer):
            group=h.PlanObservers();group.sync(sch,[a,b])
            self.assertEqual(set(group.items),{"a","b"})
            group.sync(sch,[{**a,"enabled":False},b])
            items["a"].close.assert_called_once()
            items["b"].close.assert_not_called()
            group.close();items["b"].close.assert_called_once()

    def test_observer_storage_failure_does_not_stop_other_phone(self):
        import sqlite3
        sch=Mock();sch.work=self.directory
        sch.spec.side_effect=lambda ident:{"customer_service":True,"identity":ident}
        from phoneflow.assistant import wechat_watch
        b=Mock();b.start.return_value=b
        def observer(key,factory):
            if key=="a":raise sqlite3.OperationalError("simulated")
            return b
        with patch.object(wechat_watch,"unchanged",side_effect=lambda work,spec:({"_lock_key":spec["identity"],"device":{"driver":"adb"}},"fake",None)),patch.object(h,"Observer",side_effect=observer):
            group=h.PlanObservers()
            group.sync(sch,[{"enabled":True,"kind":"wechat","id":"a"},{"enabled":True,"kind":"wechat","id":"b"}])
            self.assertEqual(set(group.items),{"b"})
            group.close()

    def test_cast_observation_never_creates_a_legacy_input_observer(self):
        from phoneflow.assistant import wechat_watch
        sch=Mock()
        sch.spec.return_value={"customer_service":True}
        with patch.object(h,"Observer") as observer:
            for settings in ({"_lock_key":"a","device":{"driver":"cast"}},{"_lock_key":"a"}):
                with patch.object(wechat_watch,"unchanged",return_value=(settings,"fake",None)):
                    group=h.PlanObservers()
                    group.sync(sch,[{"enabled":True,"kind":"wechat","id":"a"}])
                    self.assertFalse(group.items)
                    group.close()
            observer.assert_not_called()

    def test_old_lease_cannot_resume_after_long_ai_wait(self):
        p=Android(Scripted(),Control());p.owner_state=self.state;p.owner_stamp=self.state.stamp()
        self.state.event("down");self.advance(.2);self.state.event("up")
        self.advance(45);self.state.guard()
        # The old execution has no new foreground authorization.
        with self.assertRaises(PhoneOwnerActive):p.tap(3,4)
        self.assertEqual(p.transport.calls,[])
        # A new occurrence can be admitted using current state.
        p.owner_stamp=self.state.stamp();p.tap(3,4)
        self.assertEqual(len(p.transport.calls),1)

    def test_generation_migrates_old_state_without_releasing_active_contact(self):
        import sqlite3
        from phoneflow.device.queue import Foreground
        path=Foreground("human-priority/legacy",self.directory).path
        from contextlib import closing
        with closing(sqlite3.connect(path)) as db,db:
            db.execute("CREATE TABLE activity(id INTEGER PRIMARY KEY,down REAL,last REAL,until REAL,mode TEXT)")
            db.execute("INSERT INTO activity VALUES(1,1000,1000,1004,'observe')")
        state=h.State("legacy",self.directory,lambda:self.now)
        with self.assertRaises(PhoneOwnerActive):state.guard()
        initial=state.stamp();state.event("up");self.assertGreater(state.stamp(),initial)

    def test_video_animation_never_updates_touch_state(self):
        p=Android(Scripted(b"video frame 1",b"video frame 2"),Control());p.owner_state=self.state
        p._send(("exec-out","screencap","-p"));p._send(("exec-out","screencap","-p"))
        self.state.guard()

if __name__=="__main__":unittest.main()
