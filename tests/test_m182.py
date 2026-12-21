import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from phoneflow import board_status, buttons, entry
from phoneflow.console.service import Console
from phoneflow.storage import open_store
from test_m181 import PROFILE, press


class StatusTests(unittest.TestCase):
    def setUp(self):
        self.work = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.store = self.enterContext(open_store(self.work))
        self.app = Console(self.work)
        self.pulse = board_status.Pulse(self.work, "desk-a", "serial", "adb")
        self.enterContext(patch("phoneflow.buttons.open_port", side_effect=AssertionError))
        self.enterContext(patch("phoneflow.live.execute", side_effect=AssertionError))

    def state(self):
        return self.app.boards()["states"][0]

    def test_waiting_selected_busy_stop_and_completed(self):
        def wait(choice, cancel):
            return {"status": "interrupted" if cancel.wait(3) else "failed", "private": "secret"}
        b = buttons.Buttons(self.store, "sim", "douyin_feed", wait, profile=PROFILE, pulse=self.pulse)
        b.report("connected")
        b.accept(press(1), now=0)
        self.assertEqual(self.state()["state"], "waiting")
        b.accept(press(2), now=.17)
        self.assertEqual(self.state()["selected"], "weekly_feedback")
        b.accept(press(3), now=1)
        b.tick(2)
        self.assertEqual(self.state()["state"], "running")
        b.accept(press(4), now=3)
        self.assertEqual(self.state()["state"], "busy")
        b.accept(press(5, stop=3), now=4)
        b.finish("elapsed", 1)
        self.assertEqual(self.state()["state"], "interrupted")
        self.assertNotIn("secret", json.dumps(self.state()))

    def test_replay_report_links_to_a_real_offline_task(self):
        result = buttons.listen(self.work, None, None, 2, entry.EXAMPLES / "serial-gestures.json")
        self.assertFalse(self.app.boards()["states"])
        s = board_status.overview(self.work)["states"][0]
        self.assertEqual((s["channel"], s["link"], s["mode"]), ("replay", "idle", "mock"))
        self.assertEqual(s["run_id"], result["last"]["run_id"])
        self.assertGreater(s["done"], 0)
        self.assertFalse(self.app.history()["runs"])
        self.assertNotIn("城市骑行", json.dumps(s, ensure_ascii=False))

    def test_expired_listener_and_malformed_status(self):
        b = buttons.Buttons(self.store, "sim", "douyin_feed", None, profile=PROFILE, pulse=self.pulse)
        b.report("connected")
        self.pulse.path.with_name("broken.json").write_text("{", encoding="utf-8")
        self.assertEqual(self.state()["link"], "connected")
        stale = board_status.overview(self.work, now=10**10)["states"]
        self.assertEqual([i["link"] for i in stale], ["stale"])
        self.assertFalse(Console(self.work / "other").boards()["states"])

    def test_write_failure_does_not_prevent_a_gesture(self):
        b = buttons.Buttons(self.store, "sim", "douyin_feed", None, profile=PROFILE, pulse=self.pulse)
        with patch("pathlib.Path.replace", side_effect=PermissionError):
            b.accept(press(1), now=0)
            b.accept(press(2), now=.23)
        self.assertEqual(b.selected, "weekly_feedback")
        self.assertFalse(self.app.boards()["states"])
        b.report("disconnected")
        self.assertEqual(self.state()["link"], "disconnected")

    def test_listener_crash_keeps_separate_offline_and_serial_views(self):
        b = buttons.Buttons(self.store, "sim", "douyin_feed", None, profile=PROFILE, pulse=self.pulse)
        b.report("connected")
        b.accept(press(1), now=0)
        buttons.listen(self.work, None, None, 2, entry.EXAMPLES / "serial-gestures.json")
        old = board_status.overview(self.work, now=10**10)["states"]
        by_channel = {i["channel"]: i for i in old}
        self.assertEqual(by_channel["replay"]["state"], "completed")
        self.assertEqual(by_channel["serial"]["state"], "stale")
        self.assertEqual(by_channel["serial"]["link"], "stale")
        self.assertNotIn("run_id", by_channel["serial"])

    def test_unknown_status_fields_are_not_returned_to_the_browser(self):
        b = buttons.Buttons(self.store, "sim", "douyin_feed", None, profile=PROFILE, pulse=self.pulse)
        b.report("connected")
        record = json.loads(self.pulse.path.read_text(encoding="utf-8"))
        record.update(debug="private", run_id={"bad": 1})
        self.pulse.path.write_text(json.dumps(record), encoding="utf-8")
        self.assertNotIn("debug", self.state())
        self.assertNotIn("run_id", self.state())
