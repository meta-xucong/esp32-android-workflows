"""Offline tests for the real-only console. Neither ADB nor a real PIN is used."""
import json
import secrets
import shutil
import subprocess
import tempfile
import threading
import unittest
from http.client import HTTPConnection
from pathlib import Path
from unittest.mock import patch

from phoneflow.console.__main__ import Desktop
from phoneflow.console.access import AccessError
from phoneflow.console.catalog import RequestError
from phoneflow.console.service import Console
from phoneflow.device import screen
from phoneflow.device.android import Android
from phoneflow.device.commands import CommandError, CommandTimeout, Control, DeviceOffline, Result, Scripted
from phoneflow.device.queue import Foreground

AWAKE = b"  mWakefulness=Awake\n   showing=false\n   occluded=false\n"
LOCK = AWAKE.replace(b"showing=false", b"showing=true")
ASLEEP = LOCK.replace(b"Awake", b"Dozing")
PIN = b'<hierarchy><node package="com.android.systemui" resource-id="com.android.systemui:id/pinEntry"/></hierarchy>'
FILLED = PIN.replace(b'pinEntry"', b'pinEntry" text="masked"')
OTHER = PIN.replace(b"com.android.systemui", b"com.example.app")


def phone(*outputs):
    device = Android(Scripted(*outputs), Control())
    device.pause = lambda _: None
    return device


def digits():
    return "".join(secrets.choice("0123456789") for _ in range(6))


class ScreenTests(unittest.TestCase):
    def test_screen_on_and_unlocked_are_independent(self):
        cases = [(ASLEEP, "locked"), (LOCK, "locked"), (AWAKE, "ready"),
                 (AWAKE.replace(b"Awake", b"Asleep"), "sleeping"),
                 (AWAKE.replace(b"occluded=false", b"occluded=true"), "locked")]
        for raw, value in cases:
            d = phone(raw)
            self.assertEqual(screen.read_screen(d).status, value)
            self.assertEqual(len(d.transport.calls), 1)
        for raw in (b"", b"mWakefulness=Awake\n", b"showing=false", AWAKE.replace(b"false", b"unknown")):
            with self.assertRaises(CommandError):
                screen.read_screen(phone(raw))

    def test_wake_and_dismiss_once_then_confirm(self):
        d = phone(ASLEEP, b"", LOCK, b"", AWAKE)
        self.assertEqual(screen.prepare(d).status, "ready")
        self.assertEqual(d.transport.calls[1::2],
                         [("shell", "input keyevent KEYCODE_WAKEUP"), ("shell", "wm dismiss-keyguard")])
        d = phone(AWAKE)
        self.assertEqual(screen.prepare(d).status, "ready")
        self.assertEqual(len(d.transport.calls), 1)

    def test_app_sim_and_lost_focus_never_receive_digits(self):
        for raw in (OTHER, PIN.replace(b"pinEntry", b"passwordEntry"),
                    PIN.replace(b"</hierarchy>", b'<node package="com.android.systemui" resource-id="simPinEntry"/></hierarchy>')):
            d = phone(raw)
            self.assertFalse(screen.enter_pin(d, digits()))
            self.assertFalse(any(d.transport.inputs))
        d = phone(PIN, LOCK, CommandError())
        with self.assertRaises(CommandError):
            screen.enter_pin(d, digits())
        self.assertFalse(any(d.transport.inputs))

    def test_pin_input_marker_fires_only_after_system_focus_and_before_digits(self):
        marks=[]
        d=phone(OTHER)
        self.assertFalse(screen.enter_pin(d,digits(),on_attempt=lambda:marks.append("started")))
        self.assertEqual(marks,[])
        d=phone(PIN,LOCK,b"",b"",AWAKE)
        def mark():
            self.assertFalse(any(d.transport.inputs))
            marks.append("started")
        self.assertTrue(screen.enter_pin(d,digits(),on_attempt=mark))
        self.assertEqual(marks,["started"])

    def test_pin_recognition_timeout_recovers_once_before_digits(self):
        d=phone(CommandTimeout(),LOCK,b"",LOCK,PIN,LOCK,b"",b"",AWAKE)
        self.assertTrue(screen.enter_pin(d,digits()))
        self.assertEqual(sum(bool(p) for p in d.transport.inputs),1)
        d=phone(CommandTimeout(),LOCK,b"",LOCK,CommandTimeout())
        with self.assertRaises(CommandTimeout):screen.enter_pin(d,digits())
        self.assertFalse(any(d.transport.inputs))

    def test_pin_screen_sleeps_before_input_recovers_once(self):
        d=phone(PIN,ASLEEP,ASLEEP,b"",LOCK,b"",LOCK,PIN,LOCK,b"",b"",AWAKE)
        marks=[]
        self.assertTrue(screen.enter_pin(d,digits(),on_attempt=lambda:marks.append("started")))
        self.assertEqual(marks,["started"])
        self.assertEqual(sum(bool(x) for x in d.transport.inputs),1)
        self.assertEqual(repr(d.transport.calls).count("KEYCODE_WAKEUP"),1)

    def test_second_sleep_never_repeats_recovery_or_enters_digits(self):
        d=phone(PIN,ASLEEP,ASLEEP,b"",LOCK,b"",LOCK,PIN,ASLEEP)
        self.assertFalse(screen.enter_pin(d,digits()))
        self.assertFalse(any(d.transport.inputs))
        self.assertEqual(repr(d.transport.calls).count("KEYCODE_WAKEUP"),1)

    def test_delayed_auto_confirm_does_not_press_enter_or_resend(self):
        d=phone(PIN,LOCK,b"",b"",LOCK,PIN,LOCK,AWAKE)
        stages=[]
        self.assertTrue(screen.enter_pin(d,digits(),on_stage=stages.append))
        self.assertEqual(stages,["recognize_pin","credential_input","verify_unlock"])
        self.assertNotIn("KEYCODE_ENTER",repr(d.transport.calls))
        self.assertEqual(sum(bool(x) for x in d.transport.inputs),1)

    def test_filled_draft_never_reveals_wallpaper_or_overwrites(self):
        tree=FILLED.replace(b"</hierarchy>",b'<node package="com.android.systemui" resource-id="com.android.systemui:id/keyguard_root_view"/></hierarchy>')
        d=phone(tree)
        self.assertFalse(screen.enter_pin(d,digits()))
        self.assertFalse(any(d.transport.inputs))
        self.assertNotIn("dismiss-keyguard",repr(d.transport.calls))

    def test_no_enter_after_auto_confirmation_and_nothing_in_host_arguments(self):
        pin = digits()
        d = phone(PIN, LOCK, b"", b"", AWAKE)
        self.assertTrue(screen.enter_pin(d, pin))
        self.assertNotIn(pin, repr(d.transport.calls))
        self.assertNotIn("KEYCODE_ENTER", repr(d.transport.calls))
        self.assertEqual([p for p in d.transport.inputs if p], [("\n".join(pin) + "\n").encode()])

    def test_confirmation_only_while_still_on_original_system_screen(self):
        for final, result in ((AWAKE, True), (LOCK, False)):
            d = phone(PIN, LOCK, b"", b"", LOCK, FILLED, LOCK, b"", b"", final, final, final)
            self.assertEqual(screen.enter_pin(d, digits()), result)
            self.assertEqual(repr(d.transport.calls).count("KEYCODE_ENTER"), 1)
            self.assertEqual(sum(bool(p) for p in d.transport.inputs), 1)
        d = phone(PIN, LOCK, b"", b"", LOCK, OTHER, LOCK, LOCK)
        self.assertFalse(screen.enter_pin(d, digits()))
        self.assertNotIn("KEYCODE_ENTER", repr(d.transport.calls))

    def test_shell_reads_each_digit_and_stops_on_focus_change(self):
        bash = shutil.which("bash") if not Path("C:/Program Files/Git/bin/bash.exe").is_file() else "C:/Program Files/Git/bin/bash.exe"
        if not bash:
            self.skipTest("POSIX test shell unavailable")
        # Shell functions stand in for Android commands. No device, no network.
        setup = ("count=0; input() { count=$((count+1)); echo sent; }; "
                 "dumpsys() { if [ \"$1\" = power ]; then echo 'mWakefulness=Awake'; return; fi; if [ \"$1\" = telephony.registry ]; then echo 'mCallState=0'; return; fi; "
                 "if [ \"$1\" = audio ]; then printf 'Audio mode:\nMODE_NORMAL\n'; return; fi; "
                 "if [ $count -lt $limit ]; then echo 'mCurrentFocus=Window{abc u0 NotificationShade}'; "
                 "else echo 'mCurrentFocus=Window{abc u0 com.other/App}'; fi; }; ")
        for limit in (0, 2, 6):
            run = subprocess.run([bash, "--noprofile", "--norc", "-c", f"limit={limit}; " + setup + screen.KEYS],
                                 input=("\n".join(digits()) + "\n").encode("ascii"), capture_output=True, timeout=8)
            self.assertEqual(run.stdout.count(b"sent"), limit)
            self.assertEqual(run.returncode == 0, limit == 6)

    def test_offline_unauthorized_and_other_phones_cannot_be_substituted(self):
        for state in ("offline", "unauthorized", "missing"):
            data = f"List of devices attached\nA\t{state}\nB\tdevice\n".encode()
            with patch("phoneflow.device.screen.Process.run", return_value=Result(data, 0)) as run:
                with self.assertRaises(DeviceOffline):
                    screen.connected_phone({"device": {}}, "A", None)
                self.assertEqual(run.call_count, 1)

    def test_only_paired_service_can_follow_changed_port(self):
        with patch("phoneflow.device.screen.Process.run", side_effect=[
            Result(b"endpoint\tdevice\n", 0), Result(b"paired _adb-tls-connect._tcp. endpoint\n", 0)
        ]):
            d = screen.connected_phone({"device":{}}, "old", "paired")
            self.assertEqual(d.transport.prefix, ("adb", "-s", "endpoint"))


class AccessTests(unittest.TestCase):
    def setUp(self):
        self.work = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.config = self.work / "test.toml"
        self.config.write_text('[device]\ndriver="adb"\nalias="A"\nserial="bound-test"\n', encoding="utf-8")
        self.app = Console(self.work, [self.config])
        self.device = self.enterContext(patch("phoneflow.console.access.screen.connected_phone"))
        self.enterContext(patch("phoneflow.console.access.Foreground", lambda key: Foreground(key, self.work / "locks")))
        self.launch = self.enterContext(patch("phoneflow.entry.launch", side_effect=AssertionError("must not run")))
        self.job = dict(preset="xhs_feedback", device="A", params={"keyword":"AI培训"})

    def tearDown(self):
        self.launch.assert_not_called()
        self.assertFalse(self.app.busy)
        self.assertFalse(self.app.history()["runs"])

    def challenge(self):
        self.device.return_value = phone(LOCK, b"", LOCK, PIN, LOCK, b"")
        with self.assertRaises(AccessError) as exc:
            self.app.start(self.job)
        self.assertEqual(exc.exception.status, "locked")
        self.assertFalse(self.app.busy)
        return exc.exception.token

    def test_business_errors_are_not_misreported_as_offline(self):
        for error in (PermissionError, ValueError):
            with self.assertRaises(error):
                with self.app.access.target("A"):
                    raise error
        with self.assertRaises(AccessError) as exc:
            with self.app.access.target("A"):
                raise DeviceOffline
        self.assertEqual(exc.exception.status, "offline")

    def test_legacy_fallbacks_or_pin_in_task_rejected(self):
        for job in ({"preset":"douyin_feed"}, dict(self.job, device="mock"), dict(self.job, pin=digits()),
                    dict(self.job, mode="mock"), dict(self.job, params={}), dict(self.job, device=None)):
            with self.assertRaises(RequestError):
                self.app.start(job)
        self.device.assert_not_called()

    def test_unavailable_start_resume_and_repair_never_enqueue(self):
        self.device.side_effect = DeviceOffline
        self.assertEqual(self.app.access.phones(), [{"alias":"A", "status":"offline"}])
        with self.assertRaises(AccessError):
            self.app.start(self.job)
        identity = screen_identity(self.config)
        snapshot = {"mode":"adb","device":"A","binding":identity,
                    "source_input":{"mode":"adb_compat","generation":1},
                    "source_profiles":{"xhs":"current","douyin":"current","wechat":"main"},
                    "flow":{"steps":[]}}
        for action, state in (("resume", "interrupted"), ("repair","completed")):
            info = {"mode":"adb", "device":"A", "status":state}
            with patch.object(self.app, "_load", return_value=(info,snapshot)), self.assertRaises(AccessError):
                self.app.action(action, dict(device="A", run_id="test", ref="abc", platform="xhs"))

    def test_bound_ready_accepts_snapshot_from_same_device_and_rejects_change_before_touch(self):
        from phoneflow import runtime
        identity=screen_identity(self.config)
        snapshot={"mode":"adb","binding":identity}
        self.device.return_value=phone(AWAKE)
        self.assertEqual(self.app.access.ready("A",original=snapshot),identity)
        self.device.reset_mock()
        self.config.write_text(self.config.read_text().replace("bound-test","new-test"),encoding="utf-8")
        with self.assertRaises(runtime.DeviceMismatch):
            self.app.access.ready("A",original=snapshot)
        self.device.assert_not_called()

    def test_poll_never_wakes_and_unknown_screen_cannot_run(self):
        d = phone(ASLEEP, b"unknown")
        self.device.return_value = d
        self.assertEqual(self.app.access.phones()[0]["status"], "locked")
        self.assertEqual(len(d.transport.calls), 1)
        with self.assertRaises(AccessError) as err:
            self.app.start(self.job)
        self.assertEqual(err.exception.status, "unknown")

    def test_one_use_code_wrong_pin_manual_only(self):
        token = self.challenge()
        d = phone(LOCK, PIN, LOCK, b"", b"", LOCK, PIN, LOCK, LOCK)
        self.device.return_value = d
        pin = digits()
        for _ in range(2):
            request = dict(device="A", challenge=token, pin=pin)
            with self.assertRaises(AccessError) as exc:
                self.app.access.unlock(request)
            self.assertEqual(exc.exception.status, "manual")
            self.assertNotIn("pin", request)
            self.assertNotIn(pin, str(exc.exception))
        self.assertEqual(sum(bool(i) for i in d.transport.inputs), 1)

    def test_disconnected_mid_unlock_spends_code_no_automatic_retries(self):
        token = self.challenge()
        self.device.return_value = phone(LOCK, PIN, LOCK, b"", DeviceOffline())
        with self.assertRaises(AccessError) as exc:
            self.app.access.unlock(dict(device="A", challenge=token, pin=digits()))
        self.assertEqual(exc.exception.status, "offline")
        self.assertFalse(self.app.access.prompts)

    def test_manual_unlock_while_prompt_open_never_types(self):
        token = self.challenge()
        d = phone(AWAKE)
        self.device.return_value = d
        result = self.app.access.unlock(dict(device="A",challenge=token,pin=digits()))
        self.assertEqual(result, {"ready":True})
        self.assertFalse(any(d.transport.inputs))

    def test_expired_or_rebound_prompt_never_types(self):
        token = self.challenge()
        with patch("phoneflow.console.access.time.monotonic", return_value=10**13), self.assertRaises(AccessError):
            self.app.access.unlock(dict(device="A", challenge=token, pin=digits()))
        token = self.challenge()
        self.config.write_text(self.config.read_text().replace("bound-test","new-test"), encoding="utf-8")
        d = phone(LOCK)
        self.device.return_value = d
        with self.assertRaises(RequestError):
            self.app.access.unlock(dict(device="A",challenge=token,pin=digits()))
        self.assertFalse(d.transport.calls)

    def test_http_unlock_is_separate_and_failed_checks_leave_no_run(self):
        server = self.enterContext(Desktop(self.work, [self.config], 0))
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.shutdown)
        def post(action, payload):
            conn = HTTPConnection("127.0.0.1", server.server_port, timeout=4)
            try:
                conn.request("POST", "/api/"+action, body=json.dumps(payload),
                             headers={"Content-Type":"application/json","X-PhoneFlow":"console"})
                res = conn.getresponse()
                return res.status, json.loads(res.read())
            finally:
                conn.close()
        self.device.return_value = phone(LOCK, b"", LOCK, PIN, LOCK, b"")
        code, data = post("start", self.job)
        self.assertEqual((code,data["phone"]), (409,"locked"))
        pin = digits()
        self.device.return_value = phone(LOCK, PIN, LOCK, b"", b"", AWAKE)
        self.assertEqual(post("unlock", dict(device="A",pin=pin,challenge=data["challenge"])), (200,{"ready":True}))
        self.device.side_effect = DeviceOffline
        self.assertEqual(post("start", self.job)[0], 409)
        for action in ("save","delete","board-create","board-save","board-remove"):
            self.assertEqual(post(action, self.job)[0], 409)
        self.assertEqual(post("export", self.job)[0], 400) # invalid run still rejected offline
        self.assertEqual(post("open", self.job)[0], 400) # no valid local download token
        self.assertNotIn(pin, json.dumps(server.local.options()))


def screen_identity(path):
    from phoneflow import live
    return live.binding(path, "A")[0]["_binding"]
