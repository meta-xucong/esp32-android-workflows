import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from phoneflow.console.__main__ import default_configs
from phoneflow.device.android import SerialBoundTcp, configured_transport
from phoneflow.device.commands import Control, DeviceOffline, Result
from phoneflow.ownership import route
from phoneflow.templates import devices


class MultiDeviceTests(unittest.TestCase):
    def test_default_profiles_keep_separate_bindings_and_skip_examples(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for filename, alias, serial in (("local.toml", "lab", "usb-zte"),
                                             ("local.huawei.toml", "huawei", "192.0.2.1:5555"),
                                             ("local.example.toml", "example", "unused")):
                (root / filename).write_text(
                    f'[device]\nalias="{alias}"\ndriver="adb"\nserial="{serial}"\n'+('usb_serial="usb-huawei"\n' if alias=="huawei" else ""), encoding="utf8")
            profiles = devices(default_configs(root))
            self.assertEqual(set(profiles), {"lab", "huawei"})
            self.assertNotEqual(profiles["lab"][0], profiles["huawei"][0])

    def test_legacy_tcp_requires_physical_identity_for_stable_binding(self):
        base = {"serial": "192.0.2.1:5555", "usb_serial": "hw-1", "device_id": "phone-1"}
        tcp = route(base)
        usb = route({**base, "serial": "hw-1"})
        other = route({**base, "usb_serial": "hw-2", "device_id": "phone-2"})
        self.assertTrue(tcp[3]["stable"])
        self.assertEqual(tcp[2:], usb[2:])
        self.assertNotEqual(tcp[2], other[2])
        self.assertFalse(route({"serial": base["serial"]})[3]["stable"])

    def test_tcp_pins_transport_and_rejects_wrong_phone_before_action(self):
        calls = []
        actual = [b"other-phone"]

        class FakeProcess:
            def __init__(self, *prefix):
                self.prefix = prefix

            def run(self, args, control, *, stdin=None):
                calls.append((self.prefix, args))
                if args == ("devices", "-l"):
                    return Result(b"192.0.2.1:5555 device model:Phone transport_id:7\n", 0)
                if args == ("shell", "getprop", "ro.serialno"):
                    return Result(actual[0], 0)
                return Result(b"ok", 0)

        with patch("phoneflow.device.android.Process", FakeProcess):
            transport = configured_transport("adb", "192.0.2.1:5555", usb_serial="hw-1")
            self.assertIsInstance(transport, SerialBoundTcp)
            with self.assertRaises(DeviceOffline):
                transport.run(("shell", "input", "keyevent", "HOME"), Control())
            self.assertFalse(any("input" in args for _, args in calls))
            actual[0] = b"hw-1\n"
            transport.run(("shell", "input", "keyevent", "HOME"), Control())
            self.assertEqual(calls[-1][0], ("adb", "-t", "7"))
            transport.reset()
            actual[0] = b"other-phone"
            with self.assertRaises(DeviceOffline):
                transport.run(("shell", "input", "keyevent", "HOME"), Control())


if __name__ == "__main__":
    unittest.main()
