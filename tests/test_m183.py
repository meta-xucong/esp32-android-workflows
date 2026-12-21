"""Recover gestures from simulated serial fragments, independent workers and fake time."""
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from phoneflow import board_profiles, buttons, entry, tasks
from phoneflow.storage import open_store
from test_button_replay import Port, line
from test_m181 import press, PROFILE


class GestureRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.work = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.store = self.enterContext(open_store(self.work))
        self.enterContext(patch("phoneflow.buttons.open_port", side_effect=AssertionError))
        self.enterContext(patch("phoneflow.live.execute", side_effect=AssertionError))
        self.calls = []

    def bridge(self, source="a", *, wait=False):
        def invoke(choice, cancel):
            self.calls.append(choice)
            if wait:
                return {"status": "interrupted" if cancel.wait(3) else "failed"}
            return {"status": "completed"}
        bridge = buttons.Buttons(self.store, source, "douyin_feed", invoke, profile=PROFILE)
        def close():
            if bridge.cancel:
                bridge.cancel.set()
            bridge.finish("elapsed", 1)
        self.addCleanup(close)
        return bridge

    def test_bounce_and_duplicate_claim_are_distinct(self):
        b = self.bridge()
        b.accept(press(1), now=0)
        b.accept(press(2), now=.021)
        b.accept(press(1), now=.15)
        b.tick(.36)
        self.assertEqual(b.finish("elapsed", 1)["events"], {"started": 1, "debounced": 1, "duplicates": 1})
        self.assertEqual(self.calls, ["douyin_feed"])
        self.bridge().accept(press(2), now=2)
        self.assertEqual(self.store.db.execute("SELECT COUNT(*) FROM button_events").fetchone()[0], 2)

    def test_stop_of_pending_press_or_bounce_starts_nothing(self):
        b = self.bridge()
        b.accept(press(1), now=0)
        b.accept(press(2), now=.01)
        b.accept(press(3, stop=2), now=.2)
        b.tick(1)
        self.assertEqual(b.counts["cancelled_press"], 1)
        self.assertFalse(self.calls)

    def test_busy_ack_loss_and_late_old_stop_do_not_cross_workers(self):
        b, other = self.bridge(wait=True), self.bridge("b", wait=True)
        for target in (b, other):
            target.accept(press(1), now=0)
            target.tick(.4)
        self.assertEqual(b.accept(press(2), now=1), b"busy one 2 1\n")
        b.accept(press(3, stop=2), now=1.1)
        self.assertEqual(b.finish("elapsed", 1)["last"]["status"], "interrupted")
        self.assertFalse(other.cancel.is_set())
        b.accept(press(4), now=2)
        b.tick(2.5)
        b.accept(press(5, stop=2), now=3)
        self.assertFalse(b.cancel.is_set())
        b.accept(press(6, stop=4), now=4)
        self.assertTrue(b.cancel.is_set())
        self.assertFalse(other.cancel.is_set())

    def test_dropped_pending_press_cannot_survive_unplug_or_new_boot(self):
        b = self.bridge()
        clock = SimpleNamespace(now=0)
        def advance(delay):
            clock.now += delay
        ports = [Port(line(press(1))), Port(line(press(1)))]
        inventory = [SimpleNamespace(device="mock", vid=1, pid=1, serial_number="example")]
        with patch("phoneflow.buttons.time", monotonic=lambda: clock.now, sleep=advance):
            buttons.monitor(b, "mock", 3, reconnect_s=1, opener=Mock(side_effect=[*ports, OSError(), OSError()]),
                            enumerate_ports=lambda: inventory)
        b.tick(10)
        self.assertEqual((b.counts["cancelled_press"], b.counts["duplicates"]), (1, 1))
        self.assertTrue(all(p.closed for p in ports))
        b.accept(press(2), now=11)
        b.accept(press(1, boot="next"), now=11.2)
        b.accept(press(2, boot="next"), now=11.4)
        self.assertEqual(b.selected, "weekly_feedback")
        self.assertEqual(b.counts["cancelled_press"], 2)
        self.assertFalse(self.calls)

    def test_rebooted_board_can_only_stop_its_own_busy_worker(self):
        b = self.bridge(wait=True)
        b.accept(press(1), now=0)
        b.tick(.5)
        b.accept(press(1, boot="two"), now=1)
        b.accept(press(2, boot="three", stop=1), now=1.1)
        self.assertFalse(b.cancel.is_set())
        b.accept(press(2, boot="two", stop=1), now=1.2)
        self.assertTrue(b.cancel.is_set())
        self.assertEqual(b.counts["started"], 1)

    def test_busy_double_never_becomes_a_deferred_start_after_release(self):
        b = self.bridge(wait=True)
        b.accept(press(1), now=0)
        b.tick(.4)
        b.accept(press(2), now=1)
        b.cancel.set()
        b.worker.join(1)
        b.accept(press(3), now=1.2)
        b.tick(2)
        self.assertEqual(b.counts["busy"], 2)
        self.assertEqual(len(self.calls), 1)

    def test_distinct_frames_in_one_read_are_not_contact_bounce(self):
        b = self.bridge()
        wire = Port(line(press(1), press(2)))
        buttons.monitor(b, "demo", 2, opener=lambda _: wire)
        self.assertEqual(b.selected, "weekly_feedback")
        self.assertFalse(self.calls)

    def test_second_listener_cannot_acquire_a_running_board(self):
        with tasks.ownership(self.work, "button-replay/desk-a"), self.assertRaises(tasks.AlreadyRunning):
            buttons.listen(self.work, None, None, 3, entry.EXAMPLES / "serial-gestures.json")
        self.assertEqual(self.store.db.execute("SELECT COUNT(*) FROM runs").fetchone()[0], 0)

    def test_listener_uses_same_wire_id_and_per_board_settings_after_reopen(self):
        config = self.work / "listener.toml"
        config.write_text('[trigger]\nenabled = true\nport = "sim"\nboard_id = "desk-a"\nworkflow = "douyin_feed"')
        board_profiles.Profiles(self.work).save(PROFILE)
        clock = SimpleNamespace(now=0)
        def advance():
            clock.now += .45
            return b""
        wire = Port(line(press(1), press(2)), advance, line(press(3)), advance)
        with patch("phoneflow.buttons.time", monotonic=lambda: clock.now), \
                patch("phoneflow.buttons.open_port", return_value=wire):
            first = buttons.listen(self.work, config, None, 3)
        self.assertEqual(first["selected"], "weekly_feedback")
        self.assertEqual(first["last"]["clue_count"], 3)
        self.assertEqual(first["events"], {"switched": 1, "started": 1})
        with patch("phoneflow.buttons.open_port", return_value=Port(line(press(3)), advance)):
            second = buttons.listen(self.work, config, None, 3)
        self.assertEqual(second["events"], {"duplicates": 1})
        self.assertEqual(second["selected"], "douyin_feed")

    def test_wrong_wire_and_old_boot_do_not_consume_a_new_double(self):
        b = self.bridge()
        b.accept(press(1), now=0)
        b.accept(press(1, boot="new"), now=.1)
        b.accept(dict(press(2, boot="new"), workflow="wechat.send"), now=.14)
        b.accept(press(2), now=.2)
        b.accept(press(2, boot="new"), now=.3)
        b.tick(1)
        self.assertFalse(self.calls)
        self.assertEqual(b.counts, {"cancelled_press": 1, "unmapped": 1, "duplicates": 1, "switched": 1})
