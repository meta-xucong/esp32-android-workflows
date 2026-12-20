"""T9. Simulate UART splits, duplicate input, cancellation and disconnects."""

import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from phoneflow import buttons, entry
from phoneflow.__main__ import dispatch, parse_args
from phoneflow.device.commands import Control, Scripted
from phoneflow.storage import open_store

START, STOP = json.loads((entry.EXAMPLES / "serial-events.json").read_text(encoding="utf-8"))


class Wire:
    def __init__(self, chunks):
        self.chunks = iter(chunks)
        self.closed = False
        self.writes = []

    @property
    def in_waiting(self):
        return 0

    def read(self, size):
        for chunk in self.chunks:
            return chunk
        raise OSError("unplugged")

    def close(self):
        self.closed = True

    def write(self, data):
        self.writes.append(data)


class ButtonTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.release = threading.Event()
        self.addCleanup(self.release.set)
        self.started = threading.Event()
        self.calls = []
        self.db = self.enterContext(open_store(self.root))
        self.bridge = buttons.Buttons(self.db, "test", START["workflow"], self.launch)

    def launch(self, preset, cancel):
        self.calls.append((preset, cancel))
        self.started.set()
        while not self.release.wait(.01):
            if cancel.is_set():
                return {"status": "interrupted"}
        return {"status": "completed"}

    def test_uart_duplicates_wrong_stop_and_unplug(self):
        encode = lambda event: json.dumps(event).encode() + b"\r\n"
        start = encode(START)
        wire = Wire([b"board startup\n" + start[:5], start[5:] + start,
                     encode({**STOP, "boot": "other"}), encode({**STOP, "seq": 7, "start_seq": 2}),
                     encode({**START, "seq": 8}), encode(STOP), encode(STOP)])
        reason = buttons.monitor(self.bridge, "fake", 3, opener=lambda _: wire)
        self.assertTrue(wire.closed)
        self.assertEqual(reason, "disconnected")
        result = self.bridge.finish(reason, 1)
        self.assertEqual(result["events"], {"invalid": 1, "started": 1, "duplicates": 2,
                                            "stop_requested": 1, "unmatched": 2, "busy": 1})
        self.assertEqual(result["last"]["status"], "interrupted")
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(wire.writes, [b"busy demo-1 8 5\n"])
        reopened = buttons.Buttons(self.db, "test", START["workflow"], self.launch)
        reopened.accept(START)
        self.assertEqual(reopened.counts, {"duplicates": 1})

    def test_disconnect_releases_port_without_cancelling_job_or_blocking_cli(self):
        wire = Wire([json.dumps(START).encode() + b"\n"])
        reason = buttons.monitor(self.bridge, "fake", 2, opener=lambda _: wire)
        self.assertTrue(wire.closed)
        self.assertTrue(self.started.wait(1))
        self.assertFalse(wire.writes)
        self.assertFalse(self.calls[0][1].is_set())
        result = entry.launch(self.root, preset="douyin_feed")
        self.assertEqual(result["status"], "completed")
        self.release.set()
        self.assertEqual(self.bridge.finish(reason, 1)["last"]["status"], "completed")

    def test_unknown_names_payloads_noise_and_invalid_numbers_never_launch(self):
        for change in ({"origin": "other"}, {"seq": True}, {"seq": -1}, {"v": 2},
                       {"boot": "a/b"}, {"workflow": "wechat.send"}, {"params": {"text": "test"}}):
            self.bridge.accept({**START, **change})
        stream = buttons.Frames()
        self.assertEqual(list(stream.feed(b"\xff\n" + b"x"*600 + b"\n{}\n")), [None, None, {}])
        self.assertEqual(self.bridge.counts, {"invalid": 6, "unmapped": 1})
        self.assertEqual(self.calls, [])

    def test_delayed_stop_cannot_cancel_next_press(self):
        self.bridge.accept(START)
        self.bridge.accept(STOP)
        first = self.bridge.finish("elapsed", 1)
        self.assertEqual(first["last"]["status"], "interrupted")
        self.started.clear()
        self.bridge.accept({**START, "seq": 7})
        self.assertTrue(self.started.wait(1))
        self.bridge.accept({**STOP, "seq": 8})
        self.assertFalse(self.calls[-1][1].is_set())
        self.bridge.accept({**STOP, "seq": 9, "start_seq": 7})
        final = self.bridge.finish("elapsed", 1)
        self.assertEqual(final["last"]["status"], "interrupted")
        self.assertEqual(final["recent"], [{"status": "interrupted"}] * 2)

    def test_job_limit_never_launches_a_late_press_and_keeps_stop_target(self):
        self.bridge.accept(START)
        self.assertTrue(self.started.wait(1))
        busy = self.bridge.accept({**START, "seq": 9}, allow_start=False)
        self.assertEqual(busy, b"busy demo-1 9 5\n")
        self.bridge.accept(STOP, allow_start=False)
        self.bridge.finish("elapsed", 1)
        self.bridge.accept({**START, "seq": 10}, allow_start=False)
        self.assertEqual(self.bridge.counts["over_limit"], 1)
        self.assertEqual(len(self.calls), 1)
        wire = Wire([])
        self.assertEqual(buttons.monitor(self.bridge, "demo", 3, jobs=1,
                                         opener=lambda _: wire), "jobs_finished")
        self.assertTrue(wire.closed)

    def test_fixture_is_offline_only_and_deduplication_survives_a_restart(self):
        path = self.root / "events.json"
        path.write_text(json.dumps([START, START]), encoding="utf-8")
        with patch("phoneflow.buttons.open_port") as port, patch("phoneflow.live.execute") as phone:
            with self.assertRaises(PermissionError):
                buttons.listen(self.root, None, "device", 3, path)
            demo = buttons.listen(self.root, None, None, 3, path)
            self.assertEqual(demo["events"], {"started": 1, "duplicates": 1})
            self.assertEqual(demo["last"]["rows"], 4)
            self.assertEqual(buttons.listen(self.root, None, None, 3, path)["events"], {"duplicates": 2})
            phone.assert_not_called()
            port.assert_not_called()

    def test_optional_port_opens_without_reset_signals(self):
        serial = Mock()
        with patch.dict("sys.modules", {"serial": serial}):
            port = buttons.open_port("demo")
            self.assertEqual(port.port, "demo")
            self.assertFalse(port.dtr or port.rts)
            port.open.assert_called_once()
            port.write.assert_not_called()

    def test_short_buffered_stop_is_read_immediately(self):
        data = json.dumps(STOP).encode() + b"\n"
        class Buffered(Wire):
            in_waiting = len(data)

            def read(self, size):
                self.last_size = size
                return super().read(size)

        wire = Buffered([data])
        buttons.monitor(self.bridge, "fake", 1, opener=lambda _: wire)
        self.assertEqual(wire.last_size, len(data))
        self.assertEqual(self.bridge.counts["unmatched"], 1)

    def test_disabled_listener_never_opens_hardware(self):
        with self.assertRaises(buttons.TriggerDisabled):
            buttons.listen(self.root, entry.EXAMPLES.parent / "config/local.example.toml", None, 1)

    def test_quiet_bounded_check_never_claims_requested_starts_succeeded(self):
        config = self.root / "listener.toml"
        config.write_text('[trigger]\nenabled=true\nport="test"\nworkflow="douyin_feed"\n',
                          encoding="utf-8")
        with patch("phoneflow.buttons.monitor", return_value="elapsed"):
            result = buttons.listen(self.root, config, None, 10, jobs=2)
        self.assertEqual((result["status"], result["missing_starts"]), ("partial", 2))
        self.assertIsNone(result["last"])

    def test_optional_board_diagnostic_ignores_start_noise_and_private_fields(self):
        config = self.root / "board.toml"
        config.write_text('[trigger]\nenabled=true\nport="test"\nworkflow="douyin_feed"\n',
                          encoding="utf-8")
        response = {"v": 1, "event": "info", "firmware": "phoneflow-m6", "workflow": START["workflow"],
                    "gpio": 0, "flash_mb": 16, "psram_mb": 8, "extra": "hidden"}
        wire = Wire([b"garbage\n", json.dumps(START).encode() + b"\n",
                     json.dumps(response).encode() + b"\n"])
        with patch("phoneflow.buttons.open_port", return_value=wire), patch("phoneflow.entry.launch") as run:
            result = buttons.board_info(config)
            self.assertFalse(result["mapped"])
            self.assertEqual(result["psram_heap_mib_floor"], 8)
            self.assertNotIn("extra", result)
            self.assertEqual(wire.writes, [b"info\n"])
            self.assertTrue(wire.closed)
            run.assert_not_called()

    def test_configured_button_and_quick_call_the_same_bounded_device_sequence(self):
        config = self.root / "test.toml"
        config.write_text('[device]\nalias="test"\ndriver="adb"\nserial="fake"\n'
                          '[trigger]\nenabled=true\nport="test"\nworkflow="douyin_feed"\n'
                          '[presets.douyin_feed]\ncount=2\ndwell_ms=0\n', encoding="utf-8")
        argv = ["--configured", "--config", str(config), "--work-dir", str(self.root)]
        event = {**START, "workflow": "douyin_feed"}
        wire = Wire([json.dumps(event).encode() + b"\n"])
        fake = Scripted()
        with patch("phoneflow.buttons.open_port", return_value=wire), \
                patch("phoneflow.device.android.Process", return_value=fake), \
                patch("phoneflow.live.Foreground"), patch.object(Control, "pause"):
            quick = dispatch(parse_args(["quick", "douyin_feed", *argv]))
            calls = list(fake.calls)
            fake.calls.clear()
            via_board = dispatch(parse_args(["listen", *argv]))
        self.assertEqual((quick["visited"], via_board["last"]["visited"]), (2, 2))
        self.assertEqual(fake.calls, calls)
        self.assertEqual(len(calls), 2)  # launch + one swipe, no auxiliary screen reads
        self.assertEqual(via_board["reason"], "disconnected")
        self.assertTrue(wire.closed)
