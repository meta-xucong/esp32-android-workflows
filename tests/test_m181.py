"""M18.1. No serial devices, phone connections or wall-clock gesture waits."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from phoneflow import board_profiles as boards, buttons, entry
from phoneflow.storage import open_store
from phoneflow.templates import RequestError, Templates

PROFILE = dict(id="desk-a", title="桌面", enabled=True, double_ms=350,
               slots=["douyin_feed", "weekly_feedback", "open_primary_wechat"])


def press(seq, boot="one", *, stop=None):
    frame = dict(v=1, boot=boot, seq=seq, origin="button")
    if stop is not None:
        return dict(frame, event="stop", start_seq=stop)
    return dict(frame, event="start", workflow="douyin_feed")


class ProfilesTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.store = self.enterContext(open_store(self.root))
        self.profiles = boards.Profiles(self.root)
        self.invoke = Mock(return_value={"status": "completed"})
        self.enterContext(patch("phoneflow.buttons.open_port", side_effect=AssertionError))
        self.enterContext(patch("phoneflow.live.execute", side_effect=AssertionError))

    def bridge(self, profile=PROFILE):
        return buttons.Buttons(self.store, profile["id"], "douyin_feed", self.invoke, profile=profile)

    def test_only_one_launch_after_the_window(self):
        b = self.bridge()
        b.accept(press(1), now=1)
        b.tick(1.349)
        self.invoke.assert_not_called()
        b.tick(1.351)
        b.tick(2)
        self.assertEqual(b.finish("elapsed", 1)["events"], {"started": 1})
        self.invoke.assert_called_once_with("douyin_feed", b.cancel)

    def test_double_switches_only_and_wraps_without_crossing_boards(self):
        a = self.bridge()
        b = self.bridge(dict(PROFILE, id="other"))
        for i, choice in enumerate(PROFILE["slots"][1:] + ["douyin_feed"]):
            a.accept(press(2*i+1), now=i)
            a.accept(press(2*i+2), now=i+.2)
            a.tick(i+.7)
            self.assertEqual(a.selected, choice)
            self.assertEqual(b.selected, "douyin_feed")
        self.assertEqual(a.counts, {"switched": 3})
        self.invoke.assert_not_called()

    def test_disabled_uses_original_firmware_workflow_immediately(self):
        b = self.bridge(dict(PROFILE, enabled=False, slots=["weekly_feedback"]))
        b.accept(press(1))
        self.assertFalse(b.pending)
        self.assertEqual(b.finish("elapsed", 1)["events"], {"started": 1})
        self.invoke.assert_called_once_with("douyin_feed", b.cancel)

    def test_only_named_read_only_choices_and_template_parameters(self):
        library = Templates(self.root)
        row = library.update(dict(title="周报", preset="weekly_feedback", params={"posts": 1}))[0]
        key = "template:" + row["id"]
        self.profiles.save(dict(PROFILE, slots=[key]))
        self.profiles.save(dict(PROFILE, id="other"))
        self.assertEqual(self.profiles.get("desk-a")["slots"], [key])
        self.assertEqual(boards.launch_settings(self.root, key)["params"]["posts"], 1)
        for value in ("wechat.send", "wechat_recent", "custom.yaml", "douyin.like", "template:absent"):
            with self.assertRaises(RequestError):
                self.profiles.save(dict(PROFILE, slots=[value]))
        library.update(row, remove=True)
        with self.assertRaises(RequestError):
            boards.launch_settings(self.root, key)
        self.assertEqual(self.profiles.get("other")["slots"], PROFILE["slots"])

    def test_offline_fixture_switches_then_runs_once(self):
        fixture = entry.EXAMPLES / "serial-gestures.json"
        result = buttons.listen(self.root, None, None, 3, fixture)
        self.assertEqual(result["events"], {"switched": 1, "started": 1})
        self.assertEqual(result["selected"], "weekly_feedback")
        self.assertEqual(result["last"]["mode"], "mock")
        self.assertEqual(result["last"]["clue_count"], 3)
        self.assertEqual(buttons.listen(self.root, None, None, 3, fixture)["events"], {"duplicates": 3})
        with self.assertRaises(PermissionError):
            buttons.listen(self.root, None, "real", 3, fixture)

    def test_replay_by_board_uses_saved_template(self):
        row = Templates(self.root).update(dict(title="周报", preset="weekly_feedback", params={"keyword": "周末徒步"}))[0]
        self.profiles.save(dict(PROFILE, slots=["template:" + row["id"]]))
        path = self.root / "input.json"
        path.write_text(json.dumps(dict(board_id="desk-a", workflow="douyin_feed", events=[press(1)])))
        outcome = buttons.listen(self.root, None, None, 2, path)
        self.assertEqual(outcome["last"]["weekly_state"], "coverage")
        self.assertEqual(self.store.db.execute("SELECT COUNT(*) FROM dispatches").fetchone()[0], 0)

    def test_invalid_mixed_timeline_never_leaves_a_worker(self):
        path = self.root / "time.json"
        for at in (-1, 2500, False, "20"):
            events = [dict(press(1), at_ms=100), dict(press(2), at_ms=at)]
            path.write_text(json.dumps(dict(board_id="desk-a", workflow="douyin_feed", events=events)))
            with self.assertRaises(ValueError):
                buttons.listen(self.root, None, None, 2, path)
        self.assertEqual(self.store.db.execute("SELECT count(*) FROM runs").fetchone()[0], 0)
