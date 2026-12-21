"""Device-local scheduling with no ADB calls, serial ports, or external effects."""

import json
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event, Lock
from unittest.mock import patch

from phoneflow import buttons, entry, tasks
from phoneflow.__main__ import dispatch, parse_args
from phoneflow.storage import open_store


class FleetTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.plan = self.root / "demo.json"
        self.jobs = [{"device": k, "preset": "cross_platform_review"} for k in "aab"]
        self.write()

    def write(self, **changes):
        settings = {"devices": {"a": "a.toml", "b": "b.toml"}, "jobs": self.jobs, "workers": 2}
        self.plan.write_text(json.dumps({**settings, **changes}), "utf8")

    def cli(self, *args):
        return dispatch(parse_args([*args, "--work-dir", str(self.root)]))

    def test_simulation_ignores_profile_files_filters_history_and_reexports(self):
        with patch("phoneflow.live.Android.adb") as adb:
            result = self.cli("fleet", str(self.plan))
            self.assertEqual((result["status"], result["completed"]), ("completed", 3))
            a, _, b = [job["run_id"] for job in result["jobs"]]
            self.assertEqual(len(self.cli("history", "--device", "mock/a")["runs"]), 2)
            self.assertEqual(self.cli("status", "--device", "mock/b")["run_id"], b)
            self.assertEqual(self.cli("stats", "--device", "mock/b")["run_id"], b)
            self.assertEqual(self.cli("export", "--latest", "--device", "mock/b")["rows"], 4)
            with self.assertRaises(LookupError):
                self.cli("export", a, "--device", "mock/b")
            self.assertEqual(self.cli("resume", a)["run_id"], a)
            adb.assert_not_called()

    def test_no_overtaking_bounded_concurrency_and_one_failure(self):
        from phoneflow import fleet
        started, order = Event(), []
        counts = {"live": 0, "peak": 0}
        guard = Lock()

        def execute(*args, **kwargs):
            name = kwargs["mock_alias"]
            with guard:
                order.append(name)
                counts["live"] += 1
                counts["peak"] = max(counts["live"], counts["peak"])
            try:
                if name == "mock/b":
                    started.set()
                    raise TimeoutError
                self.assertTrue(started.wait(2))
                return {"status": "completed"}
            finally:
                with guard:
                    counts["live"] -= 1

        with patch("phoneflow.entry.launch", side_effect=execute):
            result = fleet.run(self.root, self.plan)
        self.assertEqual([r["status"] for r in result["jobs"]], ["completed", "completed", "failed"])
        self.assertEqual(order[-1], "mock/a")
        self.assertEqual(result["status"], "partial")

    def test_stopping_one_alias_cannot_stop_other(self):
        from phoneflow import runtime
        from phoneflow.runner import Action
        gates = [Event(), Event()]
        release = Event()

        def run(i):
            def hold(ctx):
                gates[i].set()
                while not release.is_set():
                    ctx.control.pause(.02)
                return {}
            return runtime.execute(self.root, snapshot={"flow": {"name": "probe", "steps": [
                {"id": "hold", "action": "hold"}]}}, alias=str(i),
                build_actions=lambda _: {"hold": Action(hold, device=True)})
        with ThreadPoolExecutor(2) as pool:
            a, b = [pool.submit(run, i) for i in (0, 1)]
            try:
                self.assertTrue(all(e.wait(5) for e in gates))
                self.assertEqual(self.cli("stop", "--only-active", "--device", "0")["status"], "stop_requested")
                self.assertEqual(a.result(timeout=3)["status"], "interrupted")
                self.assertFalse(b.done())
            finally:
                release.set()
            self.assertEqual(b.result(timeout=3)["status"], "completed")

    def test_duplicate_profiles_are_isolated_from_other_queues(self):
        for key, serial in (("a", "shared"), ("b", "shared"), ("c", "other")):
            (self.root / (key + ".toml")).write_text(
                f'[device]\nalias="{key}"\ndriver="adb"\nserial="{serial}"\n', encoding="utf8")
        self.write(devices={k: k + ".toml" for k in "abc"},
                   jobs=[{"preset": "douyin_feed", "device": k} for k in "abc"])
        with patch("phoneflow.entry.launch", return_value={"status": "completed"}) as launch:
            result = self.cli("fleet", str(self.plan), "--configured")
        launch.assert_called_once()
        self.assertEqual(launch.call_args.kwargs["device"], "c")
        self.assertEqual([row.get("error") for row in result["jobs"]], ["DeviceMismatch", "DeviceMismatch", None])

    def test_two_board_sources_do_not_share_frame_ids(self):
        with open_store(self.root) as store:
            def accept(board):
                source = buttons.event_source({"board_id": board}, "desk")
                bridge = buttons.Buttons(store, source, "douyin_feed", lambda *_: {"status": "completed"})
                bridge.accept(dict(v=1, event="start", origin="button", boot="testBoot", seq=1,
                                   workflow="douyin_feed"))
                return bridge.finish("elapsed", 1)["events"]
            self.assertEqual([accept(k) for k in ("one", "two", "one")],
                             [{"started": 1}, {"started": 1}, {"duplicates": 1}])

    def test_fleet_never_accepts_a_permit_and_config_drift_is_rejected(self):
        from phoneflow import fleet
        self.write(jobs=[dict(self.jobs[0], permit="unused")])
        with patch("phoneflow.entry.launch") as launch, self.assertRaises(ValueError):
            fleet.run(self.root, self.plan)
        launch.assert_not_called()
        config = self.root / "a.toml"
        template = '[device]\nalias="a"\ndriver="adb"\nserial="usb-{}"\n'
        config.write_text(template.format(1), encoding="utf8")
        self.write(devices={"a": "a.toml"}, jobs=[self.jobs[0]])
        def change(*args, **kw):
            config.write_text(template.format(2), encoding="utf8")
            return real(*args, **kw)
        real = entry.launch
        with patch("phoneflow.entry.launch", side_effect=change), patch("phoneflow.live.Android.adb") as adb:
            result = fleet.run(self.root, self.plan, configured=True)
        self.assertEqual(result["jobs"][0]["error"], "DeviceMismatch")
        adb.assert_not_called()
