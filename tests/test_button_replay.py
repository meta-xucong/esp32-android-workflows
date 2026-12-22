"""Simulated transport only. Exercise complete multi-outage sequences."""
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from phoneflow import buttons
from phoneflow.storage import open_store


def press(seq, boot="first", *, stop=None):
    event = {"origin": "button", "v": 1, "seq": seq, "boot": boot}
    if stop is not None:
        return dict(event, event="stop", start_seq=stop)
    return dict(event, event="start", workflow="douyin_feed")


def line(*events):
    return b"".join(json.dumps(event).encode() + b"\n" for event in events)


class Port:
    in_waiting = 0

    def __init__(self, *chunks):
        self.chunks = iter(chunks)
        self.closed = False
        self.writes = []

    def read(self, size):
        chunk = next(self.chunks, None)
        if chunk is None:
            raise OSError("simulated unplug")
        return chunk() if callable(chunk) else chunk

    def close(self):
        self.closed = True

    def write(self, data):
        self.writes.append(data)


class ButtonReplayTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.store = self.enterContext(open_store(root))
        self.invoke = Mock(return_value={"status": "completed"})
        self.enterContext(patch("phoneflow.buttons.open_port", side_effect=AssertionError))
        self.enterContext(patch("phoneflow.buttons.usb_ports", side_effect=AssertionError))
        self.enterContext(patch("phoneflow.entry.launch", side_effect=AssertionError))

    def bridge(self, source="alpha", invoke=None):
        return buttons.Buttons(self.store, "simulated/" + source, "douyin_feed", invoke or self.invoke)

    def once(self, message, source="alpha"):
        bridge = self.bridge(source)
        bridge.accept(message)
        return bridge.finish("replayed", 1)["events"]

    def test_unseen_late_start_and_stop_before_start(self):
        self.once(press(7))
        self.once(press(4))
        self.once(press(10, stop=9))
        self.once(press(9))
        self.assertEqual(self.invoke.call_count, 1)
        self.assertEqual(self.once(press(11)), {"started": 1})

    def test_retired_boot_cannot_restart_after_listener_recreation(self):
        self.once(press(3))
        self.once(press(1, "reboot"))
        self.once(press(4))
        self.assertEqual(self.invoke.call_count, 2)
        self.assertEqual(self.once(press(2, "reboot")), {"started": 1})
        self.assertEqual(self.once(press(4), "beta"), {"started": 1})

    def test_history_persists_across_connections_without_retiring_on_duplicate(self):
        self.once(press(9))
        self.once(press(1, "next"))
        with open_store(self.store.work_dir) as reopened:
            bridge = buttons.Buttons(reopened, "simulated/alpha", "douyin_feed", self.invoke)
            bridge.accept(press(9))
            bridge.accept(press(11))
            bridge.accept(press(2, "next"))
            self.assertEqual(bridge.finish("replayed", 1)["events"], {"duplicates": 2, "started": 1})
        self.assertEqual(self.invoke.call_count, 3)

    def test_pre_upgrade_event_ids_still_fence_delayed_starts(self):
        with self.store.db as db:
            db.execute("INSERT INTO button_events VALUES ('simulated/alpha','first',7)")
        self.assertEqual(self.once(press(5)), {"duplicates": 1})
        self.assertEqual(self.once(press(7)), {"duplicates": 1})
        self.assertEqual(self.once(press(8)), {"started": 1})
        self.invoke.assert_called_once()

    def test_unmatched_stop_does_not_retire_active_boot(self):
        self.once(press(1))
        self.once(press(3, "unrelated", stop=1))
        self.assertEqual(self.once(press(2)), {"started": 1})

    def test_unknown_result_survives_duplicates_and_out_of_order_events(self):
        self.invoke.return_value = {"status": "partial", "unknown": 1}
        bridge = self.bridge()
        bridge.accept(press(1))
        result = bridge.finish("disconnected", 1)
        self.assertEqual(result["last"]["unknown"], 1)
        self.once(press(1))
        self.once(press(0))
        self.assertEqual(self.invoke.call_count, 1)

    def test_split_frame_new_port_busy_stop_then_independent_queue(self):
        clock = SimpleNamespace(now=0)
        def advance(delay):
            clock.now += delay

        def wait_for_stop(preset, cancel):
            return {"status": "interrupted" if cancel.wait(2) else "failed"}

        bridge = self.bridge(invoke=wait_for_stop)
        other = self.bridge("beta", wait_for_stop)
        other.accept(press(1))
        self.addCleanup(other.worker.join, 3)
        self.addCleanup(other.cancel.set)
        fragment = line(press(8))
        first = Port(line(press(1)), fragment[:17])
        second = Port(fragment[17:], line(press(1), press(3), press(4, stop=3)))
        def after_reconnect():
            self.assertFalse(bridge.cancel.is_set())
            self.assertFalse(other.cancel.is_set())
            return line(press(3), press(5, stop=1), press(5, stop=1))
        last = Port(after_reconnect)
        ports = iter(["sim0", "sim1", "sim2"])
        def inventory():
            name = next(ports, None)
            return [SimpleNamespace(device=name, vid=1, pid=2, serial_number="demo")] if name else []
        opener = Mock(side_effect=[first, second, last])
        with patch("phoneflow.buttons.time", monotonic=lambda: clock.now, sleep=advance):
            reason = buttons.monitor(bridge, "sim0", 8, opener=opener, enumerate_ports=inventory, reconnect_s=2)
        report = bridge.finish(reason, 1)
        self.assertTrue(all(p.closed for p in (first, second, last)))
        self.assertEqual(second.writes, [b"busy first 3 1\n"])
        self.assertEqual(report["last"]["status"], "interrupted")
        self.assertEqual(report["events"], dict(started=1, busy=1, unmatched=1, stop_requested=1,
            invalid=1, disconnects=3, reopened=2, port_changes=2, duplicates=3))
        self.assertFalse(other.cancel.is_set())
        other.accept(press(2, stop=1))
        self.assertEqual(other.finish("elapsed", 1)["events"]["stop_requested"], 1)
        self.assertEqual(self.once(press(3)), {"duplicates": 1})
