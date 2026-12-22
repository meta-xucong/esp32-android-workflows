"""M9.6. Simulate disappearance and delayed re-enumeration without using hardware."""

import json
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from phoneflow import buttons, live, tasks
from phoneflow.__main__ import dispatch, parse_args
from phoneflow.device.commands import Control, DeviceOffline, Scripted
from phoneflow.device.queue import Foreground
from phoneflow.storage import open_store

NAME = "lab._adb-tls-connect._tcp"
SERVICE = b"lab _adb-tls-connect._tcp. test:new\n"
ONLINE = b"test:new\tdevice\n"
FLOW = {"flow": {"name": "checkpoint", "steps": [
    {"id": "first", "action": "android.home"},
    {"id": "second", "action": "android.home"},
    {"id": "third", "action": "android.home"},
]}}


class WirelessTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.config = self.root / "settings.toml"
        self.configure(2)
        self.old = Scripted(b"", DeviceOffline())
        self.new, self.host = Scripted(), Scripted()
        self.lock = Foreground("lab", self.root)
        self.enterContext(patch("phoneflow.live.Foreground", return_value=self.lock))
        self.enterContext(patch("phoneflow.device.android.Process", side_effect=self.process))

    def process(self, path, *args):
        return {(): self.host, ("-s", NAME): self.old, ("-s", "test:new"): self.new}[args]

    def configure(self, seconds, timeout=10):
        self.config.write_text(f'[device]\nalias="test"\ndriver="adb"\nserial="{NAME}"\n'
                               f'[execution]\nwireless_recovery_s={seconds}\nrun_timeout_s={timeout}\n',
                               encoding="utf-8")

    def execute(self, run_id=None, **kwargs):
        return live.execute(self.root, alias="test", config=self.config,
                            snapshot=None if run_id else FLOW, run_id=run_id, **kwargs)

    def test_rebind_after_delayed_port_change_releases_phone_and_preserves_checkpoint(self):
        self.host = Scripted(b"", b"", SERVICE, ONLINE)
        observed = []

        def pause(_, seconds):
            self.assertIsNone(self.lock.owner)
            other = Foreground("lab", self.root)
            self.assertTrue(other.try_acquire())
            other.release()
            active = tasks.status(self.root, active=True)["active"]
            self.assertEqual(len(active), 1)
            observed.append(active[0]["run_id"])
            with open_store(self.root) as store:
                _, steps = store.load(observed[0])
            self.assertEqual(steps["first", "-"].status, "completed")
            self.assertEqual(steps["second", "-"].attempts, 1)
            self.assertNotIn(("third", "-"), steps)

        with patch.object(Control, "pause", pause):
            result = self.execute()
        self.assertEqual(observed, [result["run_id"]])
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["recovered"], 1)
        self.assertEqual((len(self.old.calls), len(self.new.calls)), (2, 2))
        self.assertEqual(self.host.calls, [("mdns", "services"), ("devices",)] * 2)
        counts = tasks.stats(self.root)
        self.assertEqual((counts["reconnects"], counts["retries"], counts["wireless_rebindings"]), (1, 1, 1))
        self.assertIsNone(self.lock.owner)
        self.assertNotIn(NAME, json.dumps(result))

    def test_cancellation_during_wait_works_from_another_process(self):
        self.host = Scripted(b"", b"", SERVICE, ONLINE)
        previous = Control.pause

        def pause(control, seconds):
            stopped = tasks.stop(self.root)
            self.assertEqual(stopped["status"], "stop_requested")
            previous(control, seconds)

        with patch.object(Control, "pause", pause):
            result = self.execute()
        self.assertEqual(result["status"], "interrupted")
        self.assertIsNone(self.lock.owner)
        self.assertFalse(self.new.calls)
        self.assertEqual(len(self.host.calls), 2)
        self.assertEqual(tasks.status(self.root, active=True)["active"], [])
        with open_store(self.root) as store:
            _, steps = store.load(result["run_id"])
        self.assertEqual(steps["second", "-"].status, "deferred")

    def test_stays_offline_and_manual_resume_does_not_replay_completed_work(self):
        self.configure(1)
        self.host = Scripted(*([SERVICE, b"test:new\tunauthorized\nother\tdevice\n"] * 8))
        before = time.monotonic()
        result = self.execute()
        self.assertLess(time.monotonic() - before, 4)
        self.assertEqual((result["status"], result["reason"]), ("interrupted", "DeviceOffline"))
        self.assertFalse(self.new.calls)
        self.assertLessEqual(len(self.host.calls), 8)
        with open_store(self.root) as store:
            _, steps = store.load(result["run_id"])
        self.assertEqual(steps["second", "-"].status, "deferred")
        self.old.calls.clear()
        self.assertEqual(self.execute(result["run_id"])["status"], "completed")
        self.assertEqual(len(self.old.calls), 2)

    def test_global_deadline_beats_long_recovery_window(self):
        self.configure(90, timeout=.18)
        result = self.execute()
        self.assertEqual((result["status"], result["reason"]), ("interrupted", "BudgetExpired"))
        self.assertIsNone(self.lock.owner)
        self.assertFalse(self.new.calls)

    def test_ambiguous_and_other_service_do_not_get_device_commands(self):
        self.host = Scripted(SERVICE + b"lab _adb-tls-connect._tcp other:port\n", ONLINE,
                             SERVICE.replace(b"lab ", b"lab2 "), ONLINE, SERVICE, ONLINE)
        with patch.object(Control, "pause"):
            self.assertEqual(self.execute()["status"], "completed")
        self.assertEqual(len(self.host.calls), 6)
        self.assertEqual(len(self.new.calls), 2)
        self.assertNotIn("connect", {args[0] for args in self.host.calls})

    def test_expired_mdns_allows_only_the_original_online_tls_name(self):
        self.host = Scripted(b"", ONLINE, b"", (NAME + "\toffline\n").encode(),
                             b"", (NAME + "\tdevice\n").encode())
        with patch.object(Control, "pause"):
            result = self.execute()
        self.assertEqual(result["status"], "completed")
        self.assertEqual(len(self.host.calls), 6)
        self.assertEqual(len(self.old.calls), 4)
        self.assertFalse(self.new.calls)

    def test_link_drops_twice_no_second_recovery_or_extra_step(self):
        self.host = Scripted(SERVICE, ONLINE)
        self.new = Scripted(DeviceOffline())
        result = self.execute()
        self.assertEqual(result["status"], "interrupted")
        self.assertEqual((len(self.host.calls), len(self.new.calls)), (2, 1))

    def test_nonrepeatable_unknown_and_healthy_path_do_not_wait(self):
        self.old = Scripted()
        self.assertEqual(self.execute()["status"], "completed")
        self.assertFalse(self.host.calls)
        self.old = Scripted(DeviceOffline())
        one = {"flow": {"name": "once", "steps": [{"id": "back", "action": "android.back"}]}}
        result = live.execute(self.root, alias="test", config=self.config, snapshot=one)
        self.assertEqual((result["status"], result["unknown"]), ("partial", 1))
        self.assertFalse(self.host.calls)
        self.assertEqual(len(self.old.calls), 1)

    def test_zero_wait_and_invalid_recovery_limit(self):
        self.configure(0)
        self.assertEqual(self.execute()["reason"], "DeviceOffline")
        self.assertEqual(len(self.host.calls), 2)
        self.configure(121)
        with self.assertRaises(ValueError):
            self.execute()


def port(name="testA", serial="unit", vid=11, pid=22):
    return SimpleNamespace(device=name, serial_number=serial, vid=vid, pid=pid)


def message(boot="demo", seq=1):
    return json.dumps(dict(v=1, event="start", origin="button", boot=boot,
                           seq=seq, workflow="douyin_feed")).encode() + b"\n"


class Wire:
    in_waiting = 0

    def __init__(self, *chunks):
        self.chunks = iter(chunks)
        self.closed = False

    def read(self, size):
        block = next(self.chunks, None)
        if block is None:
            raise OSError("gone")
        return block

    def close(self):
        self.closed = True


class Clock:
    now = 0

    def advance(self, delay):
        self.now += delay


class HotplugTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        store = self.enterContext(open_store(self.root))
        self.launch = Mock(return_value={"status": "completed"})
        self.bridge = buttons.Buttons(store, "synthetic", "douyin_feed", self.launch)
        self.clock = Clock()
        self.enterContext(patch("phoneflow.buttons.time", monotonic=lambda: self.clock.now,
                                sleep=self.clock.advance))

    def run_wires(self, inventory, responses, *, seconds=5, reconnect_s=2):
        self.opener = Mock(side_effect=responses)
        self.inventory = Mock(side_effect=inventory)
        return buttons.monitor(self.bridge, "testA", seconds, opener=self.opener,
                               reconnect_s=reconnect_s, enumerate_ports=self.inventory)

    def test_unplug_mid_frame_then_new_port_and_new_boot(self):
        data = message()
        a, b = Wire(data[:12]), Wire(data[12:], message("new"), message("new"))
        inventory = [[port()], [], [port(serial="other")], [port("testB")]]
        reason = self.run_wires(lambda: inventory.pop(0) if inventory else [], [a, b])
        report = self.bridge.finish(reason, 1)
        self.assertEqual([c.args for c in self.opener.call_args_list], [("testA",), ("testB",)])
        self.assertTrue(a.closed and b.closed)
        self.assertEqual(report["events"], dict(disconnects=2, reopened=1, port_changes=1,
                                                invalid=1, started=1, duplicates=1))
        self.launch.assert_called_once()

    def test_ambiguous_wrong_serial_or_product_never_reopened(self):
        for wrong in ([port("new"), port("duplicate")], [port(serial="second")],
                      [port(vid=33)], [port(pid=44)], []):
            self.clock.now = 0
            reason = self.run_wires([[port()]] + [wrong] * 10, [Wire()], seconds=1)
            self.assertEqual(reason, "disconnected")
            self.assertEqual(self.clock.now, 1)
            self.opener.assert_called_once()
        self.launch.assert_not_called()

    def test_unknown_identity_fails_closed_and_disabled_mode_never_enumerates(self):
        self.assertEqual(self.run_wires([[port(serial=None)]], [Wire()]), "disconnected")
        self.assertEqual(self.bridge.counts["identity_missing"], 1)
        self.assertEqual(self.run_wires([], [Wire()], reconnect_s=0), "disconnected")
        self.inventory.assert_not_called()

    def test_driver_flapping_cannot_extend_the_recovery_deadline(self):
        class LostHandle(Wire):
            def close(self):
                super().close()
                raise OSError("invalid handle")

        opened = [LostHandle() for _ in range(10)]
        result = self.run_wires(lambda: [port()], opened, seconds=60, reconnect_s=2)
        self.assertEqual(result, "disconnected")
        self.assertAlmostEqual(self.clock.now, 2)
        self.assertTrue(all(wire.closed for wire in opened[:self.opener.call_count]))
        self.assertLessEqual(self.opener.call_count, 6)
        self.launch.assert_not_called()

    def test_serial_driver_becomes_available_late_and_duplicate_survives(self):
        a, b = Wire(message()), Wire(message())
        inventory = [[port()], [port()], OSError(), [port()]]
        reason = self.run_wires(lambda: self.inventory_step(inventory), [a, OSError(), b])
        result = self.bridge.finish(reason, 1)
        self.assertEqual(result["events"]["duplicates"], 1)
        self.assertEqual(result["events"]["reopened"], 1)
        self.launch.assert_called_once()

    @staticmethod
    def inventory_step(states):
        if not states:
            return []
        result = states.pop(0)
        if isinstance(result, Exception):
            raise result
        return result

    def test_cli_replay_cannot_open_hardware_and_rejects_invalid_wait(self):
        config = self.root / "demo.toml"
        config.write_text('[trigger]\nenabled=true\nport="testA"\nworkflow="douyin_feed"\n',
                          encoding="utf-8")
        with patch("phoneflow.buttons.open_port") as opener:
            for args in (["--reconnect-seconds", "181"],
                         ["--replay", "never", "--reconnect-seconds", "1"]):
                with self.assertRaises(ValueError):
                    dispatch(parse_args(["listen", "--config", str(config), *args]))
            opener.assert_not_called()
