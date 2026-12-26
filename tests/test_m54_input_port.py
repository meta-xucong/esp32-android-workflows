import unittest
from unittest.mock import Mock

from phoneflow.device.android import Android
from phoneflow.device.commands import Control
from phoneflow.device.input_port import (
    ADB_COMPAT, HARDWARE, InputPort, CapabilityUnavailable,
    execution_mode, mode_generation, mode_options, require_input_ready,
)
from phoneflow.device import screen


class TestInputBoundary(unittest.TestCase):
    def test_modes_strict_and_legacy_explicit(self):
        self.assertEqual(execution_mode({}), ADB_COMPAT)
        self.assertEqual(mode_generation({}), 1)
        with self.assertRaises(ValueError):
            mode_generation({"input_generation": True})
        self.assertEqual(mode_options({"device": {"input_mode": HARDWARE}}), {"input_mode": HARDWARE})
        for value in (None, True, "Hardware", "other", 1, []):
            with self.subTest(value=value), self.assertRaises(ValueError):
                execution_mode({"input_mode": value})

    def test_pending_mode_no_writes_or_reconnect(self):
        transport, reconnect = Mock(), Mock()
        phone = Android(transport, Control(), reconnect, guard_calls=False, input_mode=HARDWARE)
        phone.disconnected = True
        for action in (
            lambda: phone.tap(4, 6),
            lambda: phone.swipe(4, 6, 7, 8),
            lambda: phone.key("HOME"),
            lambda: phone.text("hello"),
            lambda: phone.launch("com.example"),
            lambda: phone.write_editor(b"untrusted"),
            lambda: phone.exercise_draft(b"untrusted"),
            lambda: phone.shell("wm", "dismiss-keyguard"),
            lambda: phone.shell("sh", "-c", "input tap 1 2; input tap 1 2"),
            lambda: phone._send(("shell", "dumpsys window; input tap 1 2")),
            lambda: phone._send(("shell", "-T", screen.STATE), stdin=b"bad"),
        ):
            with self.subTest(action=action), self.assertRaises(CapabilityUnavailable):
                action()
        transport.run.assert_not_called()
        reconnect.assert_not_called()

    def test_pending_mode_read_only_exact(self):
        transport = Mock()
        transport.run.return_value.output = b""
        phone = Android(transport, Control(), guard_calls=False, input_mode=HARDWARE)
        self.assertEqual(phone.shell("dumpsys", "window"), b"")
        self.assertEqual(phone._send(("shell", "-T", screen.STATE)), b"")
        self.assertEqual(transport.run.call_count, 2)
        for word in ("dumpsys", "getprop", "am", "input", "sendevent"):
            with self.assertRaises(CapabilityUnavailable):
                phone.shell(word)
        self.assertEqual(transport.run.call_count, 2)

    def test_compatible_existing_semantics(self):
        transport = Mock()
        transport.run.return_value.output = b""
        phone = Android(transport, Control(), guard_calls=False)
        phone.tap(2, 3)
        self.assertEqual(transport.run.call_args.args[0], ("shell", "input tap 2 3"))
        self.assertTrue(phone.input_port.ready)

    def test_no_ready_from_client(self):
        with self.assertRaises(CapabilityUnavailable):
            require_input_ready({"device": {"input_mode": HARDWARE, "ready": True}})
        port = InputPort(HARDWARE)
        callback = Mock()
        with self.assertRaises(CapabilityUnavailable):
            port.execute(callback, ("shell", "input tap 1 1"))
        callback.assert_not_called()

    def test_console_frozen_mode_and_live_pending_gate(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from phoneflow import live, runtime
        from phoneflow.console.access import Access, AccessError
        from phoneflow.templates import device_catalog
        from unittest.mock import patch
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "profile.toml"
            path.write_text('[device]\nalias="lab"\ndriver="adb"\nserial="mock-phone"\ninput_mode="hardware"\n', encoding="utf8")
            devices, meta, errors = device_catalog([path])
            self.assertFalse(errors)
            self.assertEqual(meta["lab"]["input_mode"], HARDWARE)
            self.assertFalse(meta["lab"]["hardware_ready"])
            self.assertEqual(meta["lab"]["hardware_lab"]["scope"],"neutral_lab_only")
            self.assertFalse(meta["lab"]["hardware_lab"]["production_ready"])
            self.assertTrue(all(value=="unverified" for value in meta["lab"]["hardware_capabilities"].values()))
            compatible_config=Path(tmp)/"compatible.toml"
            compatible_config.write_text('[device]\nalias="other"\ndriver="adb"\nserial="mock-other"\ninput_mode="adb_compat"\n', encoding="utf-8")
            _, compatible, compat_errors=device_catalog([compatible_config])
            self.assertFalse(compat_errors)
            self.assertIsNone(compatible["other"]["hardware_lab"])
            access = Access(devices, identities={"lab":meta["lab"]["identity"]}, input_modes={"lab": HARDWARE}, input_generations={"lab":1})
            with patch("phoneflow.console.access.screen.connected_phone") as connect:
                with self.assertRaises(AccessError) as error:
                    with access.target("lab", writing=True):
                        self.fail("must not start")
                self.assertEqual(error.exception.status,"hardware_pending")
                connect.assert_not_called()
            with patch("phoneflow.live.Android.adb") as connect:
                with self.assertRaises(CapabilityUnavailable):
                    live.execute(Path(tmp), alias="lab", config=path)
                connect.assert_not_called()
            path.write_text(path.read_text(encoding="utf8").replace('"hardware"','"adb_compat"'),encoding="utf8")
            with self.assertRaises(runtime.DeviceMismatch):
                access.binding("lab")
            path.write_text(path.read_text(encoding="utf8").replace('"adb_compat"','"hardware"')+'input_generation=2\n',encoding="utf8")
            with self.assertRaises(runtime.DeviceMismatch):
                access.binding("lab")