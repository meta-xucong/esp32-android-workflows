"""Foreground execution, cross-process cancellation and lease recovery."""

import json
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from phoneflow import entry, runtime, tasks, workflows
from phoneflow.runner import Action
from phoneflow.storage import open_store


class TaskTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def cli(self, *args):
        completed = subprocess.run([sys.executable, "-m", "phoneflow", *args, "--work-dir", str(self.root)],
                                   text=True, capture_output=True, timeout=20)
        self.assertEqual(len(completed.stdout.splitlines()), 1, completed.stderr)
        return completed.returncode, json.loads(completed.stdout)

    def test_cli_quick_status_resume_single_summary(self):
        code, first = self.cli("quick", "cross_platform_review", "--param", "posts=5")
        self.assertEqual((code, first["rows"]), (0, 7))
        code, status = self.cli("status")
        self.assertEqual(status, {**first, "workflow": "cross_platform_review"})
        self.assertEqual(self.cli("resume", first["run_id"]), (0, first))
        self.assertEqual(self.cli("stop", first["run_id"])[1]["status"], "not_running")

    def test_presets_cannot_publish_even_in_child_definitions(self):
        def actions(flow):
            for step in flow["steps"]:
                if "workflow" in step:
                    yield from actions(step["workflow"])
                else:
                    yield step["action"]
        catalog = json.loads((entry.EXAMPLES.parent / "contracts/actions.json").read_text(encoding="utf-8"))
        for name, filename in entry.PRESETS.items():
            flow = workflows.load(entry.EXAMPLES / filename)
            self.assertEqual(name, flow["name"])
            self.assertNotIn("publish", [catalog["actions"][a]["kind"] for a in actions(flow)])
        with self.assertRaises(PermissionError):
            entry.launch(self.root, preset="douyin_feed", permit=object())

    def test_local_preset_overrides_and_cli_params_apply_to_device_only(self):
        config = self.root / "test.toml"
        config.write_text('[presets.douyin_feed]\ncount=3\nseconds=6\n', encoding="utf-8")
        with patch("phoneflow.entry.live.execute") as execute:
            entry.launch(self.root, preset="douyin_feed", config=config, device="demo", params={"count": "2"})
            params = execute.call_args.kwargs["snapshot"]["flow"]["params"]
            self.assertEqual((params["count"], params["seconds"]), (2, 6))
        offline = entry.launch(self.root, preset="douyin_feed", config=config)
        with open_store(self.root) as store:
            snapshot, _ = store.load(offline["run_id"])
        self.assertEqual(snapshot["flow"]["params"]["seconds"], 0)

    def test_external_stop_does_not_cancel_another_run_and_lease_is_released(self):
        workers, results, started = [], [], []
        def work(signal):
            def hold(ctx):
                signal.set()
                ctx.control.pause(30)
                return {}
            flow = {"name": "test_hold", "steps": [{"id": "hold", "action": "hold"}]}
            results.append(runtime.execute(self.root, snapshot={"flow": flow},
                                            build_actions=lambda _: {"hold": Action(hold)}))
        try:
            for _ in range(2):
                signal = threading.Event()
                worker = threading.Thread(target=work, args=(signal,), daemon=True)
                workers.append(worker)
                worker.start()
                self.assertTrue(signal.wait(5))
                started.append(tasks.status(self.root)["run_id"])
            self.assertEqual(len(tasks.status(self.root, active=True)["active"]), 2)
            self.assertEqual(tasks.stop(self.root)["status"], "ambiguous")
            with self.assertRaises(tasks.AlreadyRunning):
                runtime.execute(self.root, run_id=started[0], build_actions=lambda _: {})
            code, result = self.cli("stop", started[0])
            self.assertEqual((code, result["status"]), (0, "stop_requested"))
            workers[0].join(2)
            self.assertFalse(workers[0].is_alive())
            self.assertTrue(workers[1].is_alive())
            self.assertEqual(tasks.stop(self.root)["run_id"], started[1])
            workers[1].join(2)
            self.assertEqual([r["status"] for r in results], ["interrupted"] * 2)
            resumed = runtime.execute(self.root, run_id=started[0],
                                      build_actions=lambda _: {"hold": Action(lambda ctx: {})})
            self.assertEqual(resumed["status"], "completed")
            self.assertEqual(tasks.status(self.root, active=True)["active"], [])
        finally:
            for rid in started:
                tasks.stop(self.root, rid)
            for worker in workers:
                worker.join(2)

    def test_ended_worker_cannot_leave_a_phantom_active_run(self):
        with open_store(self.root) as store:
            rid = store.create({"flow": {"name": "abandoned", "steps": []}, "fixture": {}})
        self.assertEqual(tasks.status(self.root, rid)["status"], "interrupted")
        self.assertEqual(tasks.stop(self.root)["status"], "not_running")
        self.assertEqual(entry.launch(self.root, run_id=rid)["status"], "completed")

    def test_same_clock_tick_returns_last_inserted_task(self):
        with patch("phoneflow.storage.timestamp", return_value="same"), open_store(self.root) as store:
            snapshot = {"flow": {"name": "sample", "steps": []}, "fixture": {}}
            store.create(snapshot, "older")
            store.create(snapshot, "newer")
        self.assertEqual(tasks.status(self.root)["run_id"], "newer")
