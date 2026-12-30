"""BLE hardware foundation. Synthetic phone, no connected devices or real PINs."""
from contextlib import nullcontext,contextmanager
from pathlib import Path
from types import SimpleNamespace
from threading import Event
from unittest import TestCase
from unittest.mock import patch,Mock
from xml.etree import ElementTree as ET
import tempfile
import shlex
import time
import tomllib

from phoneflow.__main__ import parse_args
from phoneflow.assistant import ble_navigation as nav, hid_setup as setup
from phoneflow.device import ble_navigation as ble, hid_calibration as cal, hid_control as hid
from phoneflow.device import hid_system, hid_ime, hid_progress, screen, human_priority
from phoneflow.device import ble_observation as obs
from phoneflow.device.commands import CommandTimeout,DeviceOffline,HidUncertain,PhoneOwnerActive,StopRequested
from phoneflow.device.hid_profile import Display, validate_binding
from tests.test_m53_hid import bound_phone, Radio, LINK, DY
from tests.test_console_access import PIN,FILLED,OTHER,digits

OFF=screen.Screen(False,True,False)
LOCK=screen.Screen(True,True,False)
READY=screen.Screen(True,False,False)
PREV="org.fixture/.Original"
MIRROR=(b"Display: mDisplayId=95555\nmCurrentFocus=null\nDisplay: mDisplayId=0\n"
        b"mCurrentFocus=Window{a2be u0 StatusBar}\nmTopFocusedDisplayId=0\n")

class Board(TestCase):
    def setUp(self):
        self.radio=Radio()
        self.p=p=bound_phone()
        p.transport.package=DY
        p.hid.target(DY)
        patcher=patch.object(ble,"serial_link",side_effect=lambda port:nullcontext(self.radio))
        patcher.start()
        self.addCleanup(patcher.stop)
        p.layout=Mock(return_value=ET.fromstring(PIN))
        prev=p.transport.run
        self.ime=PREV
        self.activity=[]
        self.focus=MIRROR
        def run(args,*a,**kw):
            if args==("shell",shlex.join(("sh","-c",obs.LOCK_QUERY))):
                return SimpleNamespace(output=self.focus)
            if args[-1]=="settings get secure default_input_method":
                return SimpleNamespace(output=self.ime.encode())
            if args[-1].startswith("ime set "):
                self.ime=args[-1].split()[-1]
                self.activity.append(self.ime)
                return SimpleNamespace(output=b"")
            return prev(args,*a,**kw)
        p.transport.run=run

    def test_wake_and_reveal_only_hid(self):
        self.p.layout.return_value=ET.fromstring("<hierarchy/>")
        with patch.object(screen,"read_screen",side_effect=[OFF,OFF,LOCK,LOCK,READY]):
            self.assertEqual(screen.prepare(self.p).status,"ready")
        self.assertEqual(self.radio.ops,[["key","SHIFT_LEFT"],["key","SPACE"]])

    def test_already_visible_pin_is_never_given_space(self):
        with patch.object(screen,"read_screen",return_value=LOCK):
            self.assertEqual(screen.prepare(self.p).status,"locked")
        self.assertFalse(self.radio.ops)

    def test_hid_lock_rejects_active_mirror_ambiguous_or_app_focus(self):
        self.p.layout.return_value=ET.fromstring("<hierarchy/>")
        for self.focus in (MIRROR.replace(b"null",b"Window{de u0 StatusBar}"),
                           MIRROR.replace(b"DisplayId=0",b"DisplayId=1"),
                           MIRROR.replace(b"StatusBar",b"com.example/.StatusBar"),
                           MIRROR+b"mCurrentFocus=Window{fe u0 Keyguard}\n"):
            with patch.object(screen,"read_screen",return_value=LOCK):
                self.assertFalse(hid_system.reveal(self.p))
        self.assertFalse(self.radio.ops)

    def test_system_lock_temporarily_disables_app_snapshot(self):
        self.p._social_snapshot_package=DY
        self.p._social_snapshot_fast=True
        def read(**kw):
            self.assertIsNone(self.p._social_snapshot_package)
            raise DeviceOffline
        self.p.layout.side_effect=read
        with self.assertRaises(DeviceOffline):screen.lock_layout(self.p)
        self.assertEqual(self.p._social_snapshot_package,DY)
        self.assertTrue(self.p._social_snapshot_fast)

    def test_no_input_injection_even_system_arguments(self):
        for args,stdin,system in [(("shell","wm dismiss-keyguard"),None,False),
                (("shell","input keyevent KEYCODE_WAKEUP"),None,True),
                (("shell","input swipe 123 800 123 200 550"),None,True),
                (("shell","-T",screen.KEYS),b"",False),
                (("shell","input text example"),None,False)]:
            with self.assertRaises(hid.HidUnavailable):
                hid.auxiliary(args,stdin,system=system)

    def test_empty_confirmed_entry_once_no_extra_return(self):
        mark=Mock()
        progress=Mock()
        token=hid_progress.ACTIVE.set(progress)
        try:
            with patch.object(screen,"read_screen",side_effect=[LOCK,LOCK,READY]):
                self.assertTrue(screen.enter_pin(self.p,digits(),on_attempt=mark))
        finally:hid_progress.ACTIVE.reset(token)
        mark.assert_called_once()
        self.assertEqual([o[0] for o in self.radio.ops],["type"])
        progress.reserve.assert_not_called()

    def test_confirm_only_if_system_field_is_still_filled(self):
        self.p.layout.side_effect=[ET.fromstring(x) for x in (PIN,PIN,FILLED,FILLED)]
        with patch.object(screen,"read_screen",side_effect=[LOCK,LOCK,LOCK,LOCK,LOCK,READY]):
            self.assertTrue(screen.enter_pin(self.p,digits()))
        self.assertEqual([o[0] for o in self.radio.ops],["type","key"])
        self.assertEqual(self.radio.ops[-1],["key","ENTER"])

    def test_changed_or_nonempty_lock_before_input_never_attempts(self):
        mark=Mock()
        for second in (OTHER,FILLED):
            self.p.layout.side_effect=[ET.fromstring(PIN),ET.fromstring(second)]
            with patch.object(screen,"read_screen",return_value=LOCK):
                self.assertFalse(screen.enter_pin(self.p,digits(),on_attempt=mark))
        mark.assert_not_called()
        self.assertFalse(self.radio.ops)

    def test_uncertain_lock_submission_not_retried(self):
        mark=Mock()
        self.radio.partial=True
        with patch.object(screen,"read_screen",return_value=LOCK):
            with self.assertRaises(HidUncertain):screen.enter_pin(self.p,digits(),on_attempt=mark)
            with self.assertRaises(HidUncertain):screen.enter_pin(self.p,digits(),on_attempt=mark)
        mark.assert_called_once()
        self.assertEqual(len(self.radio.ops),1)

    def test_held_or_owner_stops_system_input(self):
        self.radio.s.update(held=1)
        with self.assertRaises(hid.HidUnavailable):hid_system.wake(self.p)
        self.radio.s.update(held=0)
        self.p.owner_state.guard.side_effect=PhoneOwnerActive
        with self.assertRaises(PhoneOwnerActive):hid_system.wake(self.p)
        self.assertFalse(self.radio.ops)

    def test_managed_ime_full_frame_then_restore(self):
        self.p.hid.link.update(keyboard="managed",ime_previous=PREV)
        self.p.layout.return_value=ET.fromstring(self.p.transport.editor.format(DY))
        self.p.hid.prepare_text("测试中文输入会自动恢复")()
        self.assertEqual(self.activity,[hid.IME,PREV])
        self.assertGreater(len(self.radio.ops),1)
        self.assertTrue(all(o[0]=="frame" for o in self.radio.ops))
        self.assertEqual(self.radio.ops[-1][1][0],"2")

    def test_ime_cancellation_releases_user_keyboard(self):
        self.p.hid.link.update(keyboard="managed",ime_previous=PREV)
        with self.assertRaises(StopRequested):
            with hid_ime.selected_decoder(self.p,self.p.hid.link):
                self.p.control.stop.set()
                self.p.control.remaining()
        self.assertEqual(self.ime,PREV)

    def test_ime_external_selection_not_clobbered(self):
        self.p.hid.link.update(keyboard="managed",ime_previous=PREV)
        self.ime="org.other/.Editor"
        with self.assertRaises(hid.HidUnavailable):
            with hid_ime.selected_decoder(self.p,self.p.hid.link):self.fail()
        self.assertFalse(self.activity)
        self.ime=PREV
        with hid_ime.selected_decoder(self.p,self.p.hid.link):
            self.ime="org.other/.Editor"
        self.assertEqual(self.ime,"org.other/.Editor")

    def test_reset_rebinds_after_known_receipt(self):
        self.p.key("TAB")
        self.radio.s.update(boot=888,window=99,count=0)
        self.p.key("DOWN")
        self.assertEqual(self.radio.ops,[["key","TAB"],["key","DOWN"]])
        self.assertEqual(self.p.hid._session[1],888)

    def test_cold_maintenance_releases_both_leases_before_retry(self):
        active=[]
        @contextmanager
        def lease(*args,**kwargs):
            active.append(True)
            try:yield self.p,{}
            finally:active.pop()
        @contextmanager
        def serial(*args):
            active.append(True)
            try:yield self.radio
            finally:active.pop()
        output={}
        def wait(delay):
            self.assertFalse(active)
            self.assertGreaterEqual(delay,5)
        with patch.object(self.p.hid,"_connect",side_effect=[ble.LinkError("connection_timeout"),{"v":3}]), \
             patch.object(ble,"bound_link",side_effect=serial),patch.object(setup.Control,"pause",side_effect=wait):
            setup._reconnect(SimpleNamespace(target=lease),"lab",LINK,output)
        self.assertTrue(output["connected"])
        self.assertEqual(output["recoveries"],1)
        self.assertFalse(self.radio.ops)

    def test_reconnect_never_overrides_stop_or_wrong_board(self):
        access=SimpleNamespace(target=lambda *a,**kw:nullcontext((self.p,{})))
        for failure in ("physical_stop","wrong_board","connection_timeout"):
            with patch.object(self.p.hid,"_connect",side_effect=ble.LinkError(failure)) as reconnect, \
                 patch.object(setup.Control,"pause") as wait:
                with self.assertRaisesRegex(ble.LinkError,failure):
                    setup._reconnect(access,"lab",LINK,{})
                count=2 if failure=="connection_timeout" else 1
                self.assertEqual(reconnect.call_count,count)
                self.assertEqual(wait.call_count,count-1)
        self.assertFalse(self.radio.ops)

    def test_reset_mid_batch_only_new_suffix(self):
        @contextmanager
        def target(*a,**kw):
            yield self.p,{}
        access=SimpleNamespace(target=target)
        orig=self.radio.write
        def write(line):
            count=orig(line)
            if line.startswith(b"nav do ") and len(self.radio.ops)==1:
                self.radio.s.update(boot=777,window=13,count=0)
            return count
        self.radio.write=write
        with patch.object(screen,"prepare",return_value=READY):
            result=nav._run_batch(access,LINK,"lab","douyin",("scroll","page"),stop=Event(),
                deadline=time.monotonic()+10,setup=False,diagnose=False)
        self.assertEqual(result["status"],"ok",result)
        self.assertEqual(result["recoveries"],1)
        self.assertEqual(self.radio.ops,[["scroll"],["page"]])

    def test_launch_rescue_not_counted_as_pending_action(self):
        cursor=Mock()
        token=hid_progress.ACTIVE.set(cursor)
        def recover(*args,**kwargs):
            self.assertIsNone(hid_progress.ACTIVE.get())
            self.assertTrue(kwargs["launcher_only"])
        try:
            with patch.object(nav.observe,"foreground",return_value=("com.android.launcher3",".Launcher")), \
                    patch.object(human_priority,"classify",return_value="launcher"), \
                    patch.object(self.p.hid,"open_app",side_effect=recover) as app:
                nav._resume_launcher(self.p,DY)
                app.assert_called_once()
            self.assertIs(hid_progress.ACTIVE.get(),cursor)
        finally:hid_progress.ACTIVE.reset(token)

    def test_unknown_wake_is_not_an_unknown_search_tap(self):
        @contextmanager
        def target(*a,**kw):
            yield self.p,{}
        with patch.object(screen,"prepare",side_effect=HidUncertain):
            row=nav.visual(SimpleNamespace(target=target),LINK,"lab","douyin","search",
                           click=True,diagnose=False,setup=False,stop=Event(),deadline=time.monotonic()+10)
        self.assertTrue(row["recovery_uncertain"])
        self.assertFalse(row.get("uncertain"))
        self.assertFalse(self.radio.ops)

    def test_error_after_open_cannot_reenter_port_context(self):
        with self.assertRaises(DeviceOffline):
            with ble.bound_link(LINK):
                raise DeviceOffline
        ble.serial_link.assert_called_once()

    def test_foreign_app_cannot_receive_recovery(self):
        with patch.object(nav.observe,"foreground",return_value=("org.other",".Camera")):
            with self.assertRaisesRegex(hid.HidUnavailable,"foreground_changed"):
                nav._resume_launcher(self.p,DY)
        self.assertFalse(self.radio.ops)

    def test_preexisting_ime_and_profile_reenrollment(self):
        self.p.hid.link.update(keyboard="managed",ime_previous=PREV)
        self.ime=hid.IME
        with hid_ime.selected_decoder(self.p,self.p.hid.link) as changed:
            self.assertFalse(changed)
        self.assertEqual(self.ime,PREV)
        self.assertEqual(self.activity,[PREV])

    def test_dropped_text_frame_still_restores_ime(self):
        self.radio.partial=True
        self.p.hid.link.update(keyboard="managed",ime_previous=PREV)
        self.p.layout.return_value=ET.fromstring(self.p.transport.editor.format(DY))
        with self.assertRaises(HidUncertain):
            self.p.hid.prepare_text("只测键盘")()
        self.assertEqual(self.ime,PREV)
        self.assertEqual(len(self.radio.ops),1)

    def test_calibration_is_read_only_on_foreign_activity(self):
        with patch.object(self.p,"focused_component",return_value=(b"0",b".Other")):
            self.p.transport.package=cal.PACKAGE
            with self.assertRaises(hid.HidUnavailable):
                cal.calibrate(self.p)
        self.assertFalse(self.radio.ops)

    def test_install_pending_does_not_request_a_second_install(self):
        with patch.object(setup,"_artifact",return_value=(Path("fixture.apk"),"0"*64)), \
             patch.object(setup,"_setup_call",side_effect=[b"",CommandTimeout(),b""]) as run:
            with self.assertRaisesRegex(ble.LinkError,"installation_pending"):
                setup._install(self.p,Path("."),cal.PACKAGE)
        self.assertEqual([c.args[1] for c in run.call_args_list],["shell","install","shell"])

    def test_install_late_result_still_checks_exact_apk(self):
        calls=[b"",CommandTimeout(),b"package:org.phoneflow.hidcal\n",
               b"package:/data/app/a/base.apk\n",b"different APK"]
        with patch.object(setup,"_artifact",return_value=(Path("fixture.apk"),"0"*64)), \
             patch.object(setup,"_setup_call",side_effect=calls):
            with self.assertRaisesRegex(ble.LinkError,"installed_apk_changed"):
                setup._install(self.p,Path("."),cal.PACKAGE)

    def test_calibration_keeps_failure_reason_for_maintenance(self):
        with patch.object(setup,"_install"),patch.object(setup,"_setup_call"), \
             patch.object(cal,"calibrate",side_effect=hid.HidUnavailable("foreground_changed")):
            with self.assertRaisesRegex(ble.LinkError,"foreground_changed"):
                setup._calibrate(self.p,Path("."))

    def test_calibration_slow_fallback_is_bounded_and_scoped(self):
        for reason,extended,retry in [("calibration_unstable",True,True),
                                      ("calibration_insufficient",True,True),
                                      ("foreground_changed",True,False),
                                      ("calibration_unstable",False,False)]:
            with patch.object(setup,"_install"),patch.object(setup,"_setup_call"), \
                 patch.object(cal,"calibrate",side_effect=[hid.HidUnavailable(reason),"fit"]) as fit:
                if retry:
                    self.assertEqual(setup._calibrate(self.p,Path("."),can_slow=extended),"fit")
                    self.assertEqual(fit.call_count,2)
                    fit.assert_called_with(self.p,precise=True)
                else:
                    with self.assertRaisesRegex(ble.LinkError,reason):
                        setup._calibrate(self.p,Path("."),can_slow=extended)
                    fit.assert_called_once_with(self.p)

    def test_precision_probes_do_not_copy_other_display_travel(self):
        self.p.hid.link["pointer"]=dict(width=720,height=1600,travel_x=321,travel_y=700,step=26)
        with patch.object(cal,"fit",return_value="tested") as sample:
            self.assertEqual(cal.calibrate(self.p,precise=True),"tested")
            profile=sample.call_args.args[0]
            self.assertEqual(profile.step,2)
            self.assertNotEqual(profile.travel_x,321)
            self.assertFalse(sample.call_args.kwargs["known"])

    def test_late_wake_does_not_issue_keyboard_action(self):
        with patch.object(screen,"read_screen",return_value=READY):
            self.assertFalse(hid_system.wake(self.p))
        self.assertFalse(self.radio.ops)


class Calibration(TestCase):
    def test_residual_correction_pass_is_bounded(self):
        d=Display(1080,2400,400,900,26)
        calls=[]
        def measure(profile,point):
            calls.append(point)
            a,b=profile.travel(*point)
            # Simulate drift in the first measurements and a stable holdout.
            gain=1.045 if len(calls) in (1,2,3) else 1
            return round(a*1079/415*gain),round(b*2399/915)
        profile,report=cal.fit(d,measure,known=True)
        self.assertTrue(report["corrected"])
        self.assertEqual(len(calls),10)
        self.assertLess(report["max_percent"],4)
    def test_residual_and_cold_start_do_not_require_existing_calibration(self):
        d=Display(1080,2400,1079,2399,26)
        def measure(profile,point):
            a,b=profile.travel(*point)
            return round(a*1079/410),round(b*2399/902)
        profile,details=cal.fit(d,measure,known=False)
        self.assertLessEqual(abs(profile["travel_x"]-410),1)
        self.assertLessEqual(abs(profile["travel_y"]-902),2)
        self.assertLess(details["max_percent"],1)

    def test_stale_and_unstable_not_saved(self):
        d=Display(720,1600,335,800,26)
        with self.assertRaises(hid.HidUnavailable):
            cal.fit(d,lambda p,pt:(59,300),known=True)
        with self.assertRaises(hid.HidUnavailable):
            cal.fit(d,lambda p,pt:(720-pt[0],1600-pt[1]),known=True)

    def test_profile_isolation_and_change_race(self):
        with tempfile.TemporaryDirectory() as folder:
            src=Path(folder)/"a.toml"
            other=Path(folder)/"b.toml"
            raw=("[device]\r\nalias='a'\r\n[ble_navigation]\r\n"+
                 "".join(k+"='"+v+"'\r\n" for k,v in LINK.items())+"[other]\r\nkey=3\r\n").encode()
            src.write_bytes(raw)
            other.write_bytes(raw)
            changes=dict(pointer=dict(width=1080,height=2400,travel_x=411,travel_y=905,step=26))
            setup.update_config(src,raw,LINK,changes)
            profile=tomllib.loads(src.read_text())["ble_navigation"]
            self.assertEqual(profile,{**LINK,**changes})
            self.assertEqual(other.read_bytes(),raw)
            with self.assertRaises(ble.LinkError):
                setup.update_config(src,raw,LINK,dict(keyboard="managed",ime_previous=PREV))
            setup.update_config(src,src.read_bytes(),profile,dict(keyboard="managed",ime_previous=PREV))
            self.assertEqual(tomllib.loads(src.read_text())["other"]["key"],3)

    def test_relocated_port_matches_only_original_chip(self):
        p=SimpleNamespace(vid=0x303a,pid=0x1001,device="COM12",serial_number="01:02:03:04:05:06")
        self.assertEqual(ble.relocated_port([p],LINK["board_sha256"]),"COM12")
        self.assertIsNone(ble.relocated_port([p,p],LINK["board_sha256"]))
        self.assertIsNone(ble.relocated_port([p],"0"*64))

    def test_no_generic_hardware_command(self):
        a=parse_args(["ble-device","--configured","--device","lab","calibrate"])
        self.assertEqual(a.operation,"calibrate")
        for previous in ("bad;cmd","x","org.phoneflow.hid/.PhysicalInput"):
            with self.assertRaises(ble.LinkError):validate_binding({**LINK,"keyboard":"managed","ime_previous":previous})
