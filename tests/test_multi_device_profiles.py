import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from phoneflow.console.__main__ import default_configs
from phoneflow.device.android import Android, SerialBoundTcp, configured_transport, verified_endpoint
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


    def test_standard_tls_checks_physical_serial_on_regular_and_collision_paths(self):
        service = "adb-PHONE123-abc"
        endpoint = "192.0.2.9:5555"
        services = f"{service} _adb-tls-connect._tcp {endpoint}\n".encode()
        rows = f"{endpoint} device\n".encode()
        reads = []
        def reader(name):
            reads.append(name)
            return b"PHONE123\n"
        self.assertEqual(verified_endpoint(service, services, rows, reader), endpoint)
        self.assertEqual(reads, [endpoint])
        collision = service + " (2)._adb-tls-connect._tcp"
        both = rows + f"{collision} device\n".encode()
        for wrong in (b"OTHER", b"", b"PHONE123\xff", None):
            # A stale exact endpoint is not rescued by a different alias after
            # physical identity checks have failed.
            seen = []
            def bad(name):
                seen.append(name)
                return wrong
            with self.assertRaises(DeviceOffline):
                verified_endpoint(service, services, both, bad)
            self.assertEqual(seen, [endpoint])
        self.assertEqual(verified_endpoint(service, b"", f"{collision} device\n".encode(), reader), collision)
        with self.assertRaises(DeviceOffline):
            verified_endpoint(service, b"", f"{collision} device\n".encode(), lambda _: b"OTHER")
        with self.assertRaises(DeviceOffline):
            verified_endpoint(service, services, rows, reader, usb_serial="OTHER")

    def test_nonstandard_service_preserves_legacy_route_but_no_inferred_serial(self):
        service = "paired-lab"
        endpoint = "192.0.2.9:5555"
        services = f"{service} _adb-tls-connect._tcp {endpoint}\n".encode()
        rows = f"{endpoint} device\n".encode()
        reads = []
        def reader(name):
            reads.append(name)
            return b"PHONE123"
        self.assertEqual(verified_endpoint(service, services, rows, reader), endpoint)
        self.assertEqual(reads, [])
        # A configured physical serial is real evidence even if the service
        # spelling does not allow extracting it.
        self.assertEqual(verified_endpoint(service, services, rows, reader, usb_serial="PHONE123"), endpoint)
        self.assertEqual(reads, [endpoint])
        with self.assertRaises(DeviceOffline):
            verified_endpoint(service, services, rows, reader, usb_serial="OTHER")
        with self.assertRaises(DeviceOffline):
            verified_endpoint(service, b"", f"{service} (2)._adb-tls-connect._tcp device\n".encode(), reader)

    def test_standard_tls_transport_pins_exact_endpoint_and_collision_name(self):
        service = "adb-PHONE123-abc"
        names = ("192.0.2.9:5555", service+"._adb-tls-connect._tcp",
                 service+" (2)._adb-tls-connect._tcp")
        for name in names:
            with self.subTest(name=name):
                calls = []
                actual = [b"OTHER"]
                rows = [f"{name} device model:Phone transport_id:9\n".encode()]
                class FakeProcess:
                    def __init__(self, *prefix):
                        self.prefix = prefix
                    def run(self, args, control, *, stdin=None):
                        calls.append((self.prefix, args))
                        if args == ("devices", "-l"):
                            return Result(rows[0], 0)
                        if args == ("shell", "getprop", "ro.serialno"):
                            return Result(actual[0], 0)
                        return Result(b"device", 0)

                with patch("phoneflow.device.android.Process", FakeProcess):
                    transport = configured_transport("adb", name, wireless_service=service)
                    self.assertIsInstance(transport, SerialBoundTcp)
                    # A formerly resolved endpoint has since re-enumerated as
                    # another phone; no actual action may use the remapped name.
                    with self.assertRaises(DeviceOffline):
                        transport.run(("get-state",), Control())
                    self.assertFalse(any(args == ("get-state",) for _, args in calls))
                    actual[0] = b"PHONE123"
                    transport.run(("get-state",), Control())
                    self.assertEqual(calls[-1], (("adb", "-t", "9"), ("get-state",)))
                    transport.reset()
                    # Duplicate exact rows, even with only one usable ID, are
                    # not unambiguous physical admission.
                    rows[0] += f"{name} device model:Phone\n".encode()
                    with self.assertRaises(DeviceOffline):
                        transport.run(("get-state",), Control())
                    rows[0] = (f"{name} device transport_id:9\n"
                               f"{name} offline transport_id:10\n").encode()
                    with self.assertRaises(DeviceOffline):
                        transport.run(("get-state",), Control())

    def test_reconnected_standard_tls_endpoint_is_pinned_before_use(self):
        service = "adb-PHONE123-abc"
        initial = service + "._adb-tls-connect._tcp"
        endpoint = "192.0.2.9:5555"
        calls = []
        class FakeProcess:
            def __init__(self, *prefix):
                self.prefix = prefix
            def run(self, args, control, *, stdin=None):
                calls.append((self.prefix, args))
                if args == ("mdns", "services"):
                    return Result(f"{service} _adb-tls-connect._tcp {endpoint}\n".encode(), 0)
                if args == ("devices",):
                    return Result(f"{endpoint} device\n".encode(), 0)
                if args == ("devices", "-l"):
                    return Result(f"{endpoint} device transport_id:15\n".encode(), 0)
                if args in (("shell", "getprop", "ro.serialno"),
                            ("-s", endpoint, "shell", "getprop", "ro.serialno")):
                    return Result(b"PHONE123\n", 0)
                return Result(b"device", 0)
        with patch("phoneflow.device.android.Process", FakeProcess):
            phone = Android.adb("adb", initial, Control(), wireless_service=service)
            phone.disconnected = True
            phone.reconnect_once()
            self.assertIsInstance(phone.transport, SerialBoundTcp)
            phone.transport.run(("get-state",), Control())
            self.assertEqual(calls[-1], (("adb", "-t", "15"), ("get-state",)))
            self.assertIn((("adb",), ("-s", endpoint, "shell", "getprop", "ro.serialno")), calls)
            self.assertIn((("adb", "-t", "15"), ("shell", "getprop", "ro.serialno")), calls)

    def test_server_transport_id_reuse_blocks_changing_shell_but_not_poll_overhead(self):
        from phoneflow.device.text_input import SNAPSHOT_COMMAND, WRITE_COMMAND
        calls, changes = [], []
        actual = [b"PHONE123"]
        endpoint = "192.0.2.9:5555"
        class FakeProcess:
            def __init__(self, *prefix):
                self.prefix = prefix
            def run(self, args, control, *, stdin=None):
                calls.append((self.prefix, args, stdin is not None))
                if args == ("devices", "-l"):
                    return Result(f"{endpoint} device transport_id:7\n".encode(), 0)
                if args == ("shell", "getprop", "ro.serialno"):
                    return Result(actual[0], 0)
                cmd = args[-1]
                if cmd.startswith('if [ "$(getprop ro.serialno)" = PHONE123 ]; then'):
                    if actual[0] != b"PHONE123":
                        return Result(SerialBoundTcp.WRONG_SERIAL+b"\n", 0)
                    changes.append(cmd.split("\n")[1])
                return Result(b"ok", 0)
        with patch("phoneflow.device.android.Process", FakeProcess):
            transport = configured_transport("adb", endpoint, usb_serial="PHONE123")
            transport.run(("get-state",), Control())
            # Repeated read-only polls and native snapshot stay as-is.
            before = len(calls)
            for args in (("exec-out", "screencap", "-p"), ("shell", "-tt", "uiautomator dump /dev/tty"),
                         ("shell", "-T", SNAPSHOT_COMMAND)):
                transport.run(args, Control(), stdin=b"fixture" if args[-1]==SNAPSHOT_COMMAND else None)
            self.assertEqual(len(calls)-before, 3)
            transport.run(("shell", "input tap 1 1"), Control())
            self.assertEqual(changes, ["input tap 1 1"])
            # A new server reuses ID 7. Even if the cached transport appears
            # healthy, a single-shell guard blocks the app change on the other
            # phone; the same response clears our cached trusted transport.
            actual[0] = b"OTHER"
            with self.assertRaises(DeviceOffline):
                transport.run(("shell", "am start -a fixture"), Control())
            self.assertIsNone(transport.transport)
            self.assertEqual(changes, ["input tap 1 1"])
            # Re-pin to the correct device, then swap before an editor write.
            actual[0] = b"PHONE123"
            transport.run(("get-state",), Control())
            actual[0] = b"OTHER"
            with self.assertRaises(DeviceOffline):
                transport.run(("shell", "-T", WRITE_COMMAND), Control(), stdin=b"fixture")
            self.assertFalse(calls[-1][2])
            self.assertEqual(changes, ["input tap 1 1"])

    def test_screen_reconnect_requires_explicit_serial_on_legacy_service(self):
        from phoneflow.device.screen import connected_phone
        endpoint = "192.0.2.9:5555"
        service = "paired-lab"
        actual = [b"OTHER"]
        class FakeProcess:
            def __init__(self, *prefix):
                self.prefix = prefix
            def run(self, args, control, *, stdin=None):
                if args == ("devices",):
                    return Result(f"{endpoint} device\n".encode(), 0)
                if args == ("mdns", "services"):
                    return Result(f"{service} _adb-tls-connect._tcp {endpoint}\n".encode(), 0)
                if args == ("shell", "getprop", "ro.serialno"):
                    return Result(actual[0], 0)
                raise AssertionError(args)
        settings = {"device": {"usb_serial": "PHONE123"}}
        with patch("phoneflow.device.screen.Process", FakeProcess):
            with self.assertRaises(DeviceOffline):
                connected_phone(settings, "old", service)
            actual[0] = b"PHONE123"
            phone = connected_phone(settings, "old", service)
            self.assertIsInstance(phone.transport, SerialBoundTcp)
            self.assertEqual(phone.transport.usb_serial, "PHONE123")

    def test_fleet_rejects_usb_and_inferred_tls_same_physical_lock_only(self):
        from phoneflow import fleet, fleet_store
        from phoneflow.storage import open_store
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            entries = {
                "A": "PHONE123",
                "B": "adb-PHONE123-abc._adb-tls-connect._tcp",
                "C": "OTHER999",
            }
            for alias, serial in entries.items():
                (root/(alias+".toml")).write_text(
                    f'[device]\ndriver="adb"\nalias="{alias}"\nserial="{serial}"\n',
                    encoding="utf8")
            plan = root/"fleet.json"
            plan.write_text(json.dumps({
                "devices": {alias: alias+".toml" for alias in entries},
                "jobs": [{"device": alias, "preset": "xhs_note_review",
                          "params": {"keyword": "fixture"}} for alias in entries],
            }), encoding="utf8")
            # Admission only, no workers, no mock or live device activity.
            def inspect(root, fid, **kwargs):
                with open_store(root) as store:
                    _, stored = fleet_store.load(store, fid)
                return stored["profiles"]
            with patch.object(fleet, "resume", side_effect=inspect):
                profiles = fleet.run(root, plan, configured=True)
            self.assertEqual(profiles["A"], "DeviceMismatch")
            self.assertEqual(profiles["B"], "DeviceMismatch")
            self.assertIsInstance(profiles["C"], dict)


if __name__ == "__main__":
    unittest.main()
