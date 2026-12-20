"""Bounded wireless keepalive, using only fake transports and isolated locks."""

import contextlib
import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from phoneflow import keepalive
from phoneflow.__main__ import dispatch, parse_args
from phoneflow.device.commands import CommandTimeout, DeviceOffline, Scripted
from phoneflow.device.queue import Foreground
from phoneflow.live import DeviceNotConfigured
from phoneflow.shortcut import describe


class Clock:
    def __init__(self):
        self.now = 0
        self.cancelled = False

    def is_set(self):
        return self.cancelled

    def wait(self, duration):
        self.now += duration
        return self.cancelled


class KeepaliveTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.config = self.root / "example.toml"
        self.config.write_text('[device]\ndriver="adb"\nalias="lab"\n'
                               'serial="paired._adb-tls-connect._tcp"\n', encoding="utf-8")
        self.clock = Clock()
        self.device, self.host, self.new = Scripted(), Scripted(), Scripted()
        self.locks = self.enterContext(patch("phoneflow.keepalive.Foreground",
                                             side_effect=lambda name: Foreground(name, self.root)))
        self.enterContext(patch("time.monotonic", side_effect=lambda: self.clock.now))
        self.process = self.enterContext(patch("phoneflow.device.android.Process", side_effect=self.process_for))

    def process_for(self, *args):
        return {("adb",): self.host, ("adb", "-s", "paired._adb-tls-connect._tcp"): self.device,
                ("adb", "-s", "fixture:changed"): self.new}[args]

    def session(self, seconds=125, interval=60):
        return keepalive.run(self.config, "lab", seconds=seconds, interval=interval, stop=self.clock)

    def test_default_shortcut_and_cli_no_preflight_no_display_calls(self):
        args = parse_args(["keepalive", "--configured", "--config", str(self.config)])
        self.assertEqual((args.seconds, args.interval), (7200, 60))
        with patch("threading.Event.wait", side_effect=self.clock.wait):
            result = dispatch(args)
        self.assertEqual((result["status"], result["pulses"], result["elapsed_s"]), ("completed", 120, 7200))
        self.assertEqual(self.device.calls, [("shell", "true")] * 120)
        self.assertFalse(self.host.calls)
        self.assertIn("120", describe(result))

    def test_no_implicit_device_or_unbounded_run(self):
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            parse_args(["keepalive"])
        with self.assertRaises(DeviceNotConfigured):
            keepalive.run(self.config, "different", seconds=1, interval=1)
        for seconds, interval in ((0, 5), (30, -1)):
            with self.assertRaises(ValueError):
                self.session(seconds, interval)
        self.process.assert_not_called()

    def test_busy_device_is_skipped_and_duplicate_session_exits(self):
        for key in ("paired", "keepalive/paired"):
            lock = Foreground(key, self.root)
            self.assertTrue(lock.try_acquire())
            try:
                result = self.session()
                if key == "paired":
                    self.assertEqual((result["busy"], result["pulses"]), (3, 0))
                else:
                    self.assertEqual(result["error"], "AlreadyRunning")
            finally:
                lock.release()
        self.assertFalse(self.device.calls)
        self.assertEqual(self.session()["pulses"], 3)

    def test_recovery_once_same_authorized_name_then_reuse(self):
        self.device = Scripted(DeviceOffline())
        self.host = Scripted(b"paired _adb-tls-connect._tcp. fixture:changed\n",
                             b"fixture:changed\tdevice\n")
        result = self.session()
        self.assertEqual((result["pulses"], result["retries"]), (3, 1))
        self.assertEqual(len(self.device.calls), 1)
        self.assertEqual(self.host.calls, [("mdns", "services"), ("devices",)])
        self.assertEqual(self.new.calls, [("shell", "true")] * 3)

    def test_opt_in_wait_for_port_does_not_own_the_foreground(self):
        with self.config.open("a", encoding="utf-8") as stream:
            stream.write('\n[execution]\nwireless_recovery_s=4\n')
        self.device = Scripted(DeviceOffline())
        self.host = Scripted(b"", b"", b"paired _adb-tls-connect._tcp. fixture:changed\n",
                             b"fixture:changed\tdevice\n")
        wait = self.clock.wait

        def idle(delay):
            lock = Foreground("paired", self.root)
            self.assertTrue(lock.try_acquire())
            lock.release()
            return wait(delay)

        with patch.object(self.clock, "wait", side_effect=idle):
            result = self.session(seconds=1)
        self.assertEqual((result["status"], result["pulses"], result["retries"]), ("completed", 1, 1))
        self.assertEqual(len(self.host.calls), 4)
        self.assertEqual(self.new.calls, [("shell", "true")])

    def test_disconnected_or_timeout_stops_no_other_phone_or_polling(self):
        self.device = Scripted(DeviceOffline())
        self.host = Scripted(b"unrelated _adb-tls-connect._tcp. fixture:changed\n",
                             b"fixture:changed\tdevice\n")
        result = self.session()
        self.assertEqual((result["error"], result["retries"]), ("DeviceOffline", 1))
        self.assertFalse(self.new.calls)
        self.assertIn("无线调试", describe(result))
        self.device = Scripted(CommandTimeout(), CommandTimeout())
        result = self.session()
        self.assertEqual((result["error"], len(self.device.calls)), ("CommandTimeout", 2))
        self.assertEqual(self.clock.now, 0)

    def test_wait_is_cancellable_and_does_not_hold_the_device(self):
        def stop(_):
            lock = Foreground("paired", self.root)
            self.assertTrue(lock.try_acquire())
            lock.release()
            return True
        with patch.object(self.clock, "wait", side_effect=stop):
            result = self.session()
        self.assertEqual((result["status"], result["pulses"]), ("interrupted", 1))
        self.assertEqual(self.session(seconds=1)["pulses"], 1)
