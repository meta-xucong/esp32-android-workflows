"""Offline tests for the device boundary. No bridge, board or phone required."""
import os
from unittest import TestCase
from unittest.mock import Mock, patch

from phoneflow.assistant import hid_onboarding, hid_setup
from phoneflow.device import adb_observation as policy
from phoneflow.device import call_state, human_priority, hid_control, hid_ime, screen
from phoneflow.device.android import Android, SerialBoundTcp
from phoneflow.device.commands import Control, DeviceOffline, Process


class Bridge(TestCase):
    def setUp(self):
        self.child = self.enterContext(patch("phoneflow.device.commands.subprocess.Popen"))
        self.child.return_value = Mock(returncode=0)
        self.child.return_value.communicate.return_value = (b"ready", b"")
        self.enterContext(patch.dict(os.environ, PHONEFLOW_CAST_ONLY="0"))
        self.transport = Process("adb", "-s", "unit")
        self.ctl = Control()
        self.phone = Android(self.transport, self.ctl, guard_calls=False)


class Product(Bridge):
    def test_screen_status_and_identity(self):
        for args in (("shell", "-T", screen.STATE), ("shell", "-T", screen.FOCUS),
                     ("shell", "-T", call_state.QUERY), ("exec-out", "screencap", "-p"),
                     ("shell", "-tt", "uiautomator dump /dev/tty"), ("shell", "wm size"),
                     ("shell", "getprop", "ro.serialno"), ("shell", "dumpsys input"),
                     ("shell", "settings get secure default_input_method")):
            with self.subTest(args=args):
                self.assertEqual(self.transport.run(args, self.ctl).output, b"ready")
                self.assertEqual(self.child.call_args.args[0], [*self.transport.prefix, *args])

    def test_actions_are_routed_to_hid_including_explicit_bench_launch(self):
        p = self.phone
        p.hid = Mock()
        p.tap(21, 43)
        p.swipe(4, 1, 8, 3, 420)
        p.text("测试")
        p.launch("com.xingin.xhs")
        p.start("-W", "-n", "com.xingin.xhs/.Main", _test_launch=True)
        self.assertEqual(p.hid.open_app.call_count, 2)
        p.hid.pointer.assert_any_call("tap", 21, 43)
        p.hid.pointer.assert_any_call("drag", 4, 1, end=(8, 3), ms=420)
        p.hid.prepare_text.assert_called_once_with("测试")
        p.hid.prepare_text.return_value.assert_called_once_with()
        self.child.assert_not_called()

    def test_host_discovery_and_authorized_local_endpoint(self):
        host = Process("adb")
        for args in (("mdns", "services"), ("devices",), ("devices", "-l"),
                     ("connect", "192.168.1.10:37519"),
                     ("-s", "device._adb-tls-connect._tcp", "shell", "getprop", "ro.serialno")):
            self.assertEqual(host.run(args, self.ctl).output, b"ready")


class Compatibility(Bridge):
    def test_old_tcp_transport_rejects_input_before_discovery(self):
        t = SerialBoundTcp("adb", "192.168.3.2:5555", "phone1")
        with self.assertRaises(policy.ObservationOnly):
            t.run(("shell", "input tap 8 9"), self.ctl)
        self.child.assert_not_called()
        self.child.return_value.communicate.side_effect = [
            (b"192.168.3.2:5555 device transport_id:6\n", b""), (b"phone1", b""), (b"device", b"")]
        self.assertEqual(t.run(("get-state",), self.ctl).output, b"device")
        self.assertEqual(self.child.call_args.args[0], ["adb", "-t", "6", "get-state"])

    def test_old_managed_profile_never_changes_current_ime(self):
        with patch.object(hid_ime,"guard"), patch.object(hid_ime,"current",return_value=hid_control.IME):
            with hid_ime.selected_decoder(self.phone, {"keyboard":"managed"}) as changed:
                self.assertFalse(changed)
            self.assertEqual(hid_setup._keyboard(self.phone, {}, None, True)["keyboard"], "phoneflow")
        with patch.object(hid_ime,"guard"), patch.object(hid_ime,"current",return_value="other"):
            with self.assertRaises(hid_control.HidUnavailable):
                with hid_ime.selected_decoder(self.phone, {}):
                    self.fail("a different keyboard was used")
        self.child.assert_not_called()

    def test_neutral_calibration_never_starts_or_installs_an_apk(self):
        with patch.object(hid_onboarding, "_neutral") as neutral:
            hid_onboarding._open(self.phone, None)
            neutral.assert_called_once_with(self.phone)
        self.child.assert_not_called()

    def test_cast_only_also_denies_status_and_parallel_observers(self):
        self.assertEqual(human_priority.transport_prefix(self.phone), self.transport.prefix)
        with patch.dict(os.environ, PHONEFLOW_CAST_ONLY="1"):
            with self.assertRaises(DeviceOffline):
                self.transport.run(("get-state",), self.ctl)
            self.assertIsNone(human_priority.transport_prefix(self.phone))
        self.child.assert_not_called()


class Counterexamples(Bridge):
    def test_no_hid_cannot_silently_fall_back_to_adb(self):
        p = self.phone
        for fn, args in ((p.tap, (1,2)), (p.swipe, (1,2,3,4)), (p.key, ("HOME",)),
                         (p.text, ("private",)), (p.write_editor, (b"private",)),
                         (p.launch, ("com.xingin.xhs",)), (p.exercise_draft, (b"private",))):
            with self.assertRaisesRegex(policy.ObservationOnly, "^adb_observation_only$"):
                fn(*args)
        self.child.assert_not_called()

    def test_no_maintenance_or_shell_escape(self):
        for args in (("shell", "ime set a"), ("shell", "pm grant a x"), ("shell", "am force-stop app"),
                     ("shell", "am start -W -n com.xingin.xhs/.Main"), ("shell","wm size; input tap 1 1"),
                     ("shell", "wm size\ninput keyevent HOME"), ("shell", "wm size > /sdcard/q"),
                     ("shell", "content query --uri content://media/file --projection _id:mime_type:_size"),
                     ("shell", "settings put system x y"), ("exec-out","screencap","-p","x"),
                     ("exec-out","cat","/data/foo"), ("shell", "-tt","uiautomator dump /sdcard/data"),
                     ("shell","'"), ("push","x","y"), ("install","x"), ("uninstall","y"),
                     ("shell", "input", "tap", "1", "1"), ("reboot",), ("tcpip","5555")):
            with self.subTest(args=args), self.assertRaises(policy.ObservationOnly):
                self.transport.run(args, self.ctl)
        with self.assertRaises(policy.ObservationOnly):
            self.transport.run(("shell","wm size"), self.ctl, stdin=b"other")
        self.child.assert_not_called()

    def test_invalid_host_and_transport_selectors(self):
        host = Process("adb")
        for args in (("connect","8.8.8.8:5555"),("connect","192.168.0.1:65536"),("connect","192.168.0.1:0"),
                     ("-s","x","shell","input","text"),("shell","input tap 1 1"), ("tcpip","5555")):
            with self.assertRaises(policy.ObservationOnly):
                host.run(args, self.ctl)
        for selector in (("-s","-d"),("-t","abc"),("-s","a","shell"),("-d",),("-s","")):
            t = Process("adb", *selector)
            with self.assertRaises(policy.ObservationOnly):
                t.run(("shell","wm size"), self.ctl)
            self.assertIsNone(human_priority.transport_prefix(Android(t, self.ctl)))
        self.child.assert_not_called()
