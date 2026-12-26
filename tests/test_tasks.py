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
        workers, started, finished = [], [], []
        results, errors = {}, {}
        def work(index, signal, done):
            try:
                def hold(ctx):
                    signal.set()
                    ctx.control.pause(30)
                    return {}
                flow = {"name": "test_hold", "steps": [{"id": "hold", "action": "hold"}]}
                results[index] = runtime.execute(self.root, snapshot={"flow": flow},
                                                 build_actions=lambda _: {"hold": Action(hold)})
            except BaseException as exc:
                errors[index] = exc
            finally:
                done.set()
        def await_interrupted(index):
            # A stop marker is an acknowledgement, not a durable completion receipt.
            # SQLite can itself wait up to three seconds on a busy Windows disk.
            rid = started[index]
            self.assertTrue(finished[index].wait(15),
                            f"worker {index} did not finalize; status={tasks.status(self.root, rid)}")
            workers[index].join(1)
            self.assertFalse(workers[index].is_alive(), f"worker {index} did not exit")
            self.assertNotIn(index, errors, f"worker {index} failed: {errors.get(index)!r}")
            result = results[index]
            self.assertEqual((result["run_id"], result["status"], result["stop_result"]),
                             (rid, "interrupted", "interrupted"))
            stored = tasks.status(self.root, rid)
            self.assertEqual((stored["status"], stored["stop_result"]), ("interrupted", "interrupted"))
        try:
            for index in range(2):
                signal, done = threading.Event(), threading.Event()
                worker = threading.Thread(target=work, args=(index, signal, done), daemon=True)
                workers.append(worker)
                finished.append(done)
                worker.start()
                self.assertTrue(signal.wait(15))
                started.append(tasks.status(self.root)["run_id"])
            self.assertEqual(len(tasks.status(self.root, active=True)["active"]), 2)
            self.assertEqual(tasks.stop(self.root)["status"], "ambiguous")
            with self.assertRaises(tasks.AlreadyRunning):
                runtime.execute(self.root, run_id=started[0], build_actions=lambda _: {})
            code, result = self.cli("stop", started[0])
            self.assertEqual((code, result["status"]), (0, "stop_requested"))
            await_interrupted(0)
            self.assertTrue(workers[1].is_alive())
            self.assertFalse(finished[1].is_set())
            self.assertEqual(tasks.status(self.root, started[1])["status"], "running")
            result = tasks.stop(self.root)
            self.assertEqual((result["run_id"], result["status"]), (started[1], "stop_requested"))
            await_interrupted(1)
            self.assertEqual(set(results), {0, 1})
            self.assertEqual(errors, {})
            resumed = runtime.execute(self.root, run_id=started[0],
                                      build_actions=lambda _: {"hold": Action(lambda ctx: {})})
            self.assertEqual(resumed["status"], "completed")
            self.assertEqual(tasks.status(self.root, active=True)["active"], [])
        finally:
            for rid in started:
                tasks.stop(self.root, rid)
            for worker in workers:
                worker.join(15)

    def test_stop_ack_waits_for_actual_terminal_receipt_and_lease(self):
        entered, finalizing, release, done = (threading.Event() for _ in range(4))
        results, errors = [], []
        complete = tasks.complete
        def gated_complete(store, result, elapsed, counters):
            finalizing.set()
            if not release.wait(30):
                raise RuntimeError("finalization fixture not released")
            return complete(store, result, elapsed, counters)
        def work():
            try:
                def hold(ctx):
                    entered.set()
                    ctx.control.pause(30)
                    return {}
                flow = {"name": "test_hold", "steps": [{"id": "hold", "action": "hold"}]}
                results.append(runtime.execute(self.root, snapshot={"flow": flow},
                                               build_actions=lambda _: {"hold": Action(hold)}))
            except BaseException as exc:
                errors.append(exc)
            finally:
                done.set()
        worker = threading.Thread(target=work, daemon=True)
        with patch.object(tasks, "complete", side_effect=gated_complete):
            try:
                worker.start()
                self.assertTrue(entered.wait(15))
                rid = tasks.status(self.root)["run_id"]
                self.assertEqual(tasks.stop(self.root, rid)["status"], "stop_requested")
                self.assertTrue(finalizing.wait(15))
                # Model the real window between stop detection and persisted completion,
                # without sleeping or changing the production runtime/stop latency.
                self.assertTrue(worker.is_alive())
                self.assertFalse(done.is_set())
                self.assertEqual(results, [])
                self.assertEqual(tasks.status(self.root, rid)["status"], "stop_requested")
                with self.assertRaises(tasks.AlreadyRunning):
                    runtime.execute(self.root, run_id=rid, build_actions=lambda _: {})
            finally:
                release.set()
                worker.join(15)
        self.assertTrue(done.is_set())
        self.assertFalse(worker.is_alive())
        self.assertEqual(errors, [])
        self.assertEqual(len(results), 1)
        self.assertEqual((results[0]["run_id"], results[0]["status"], results[0]["stop_result"]),
                         (rid, "interrupted", "interrupted"))
        self.assertEqual(tasks.status(self.root, rid)["status"], "interrupted")
        with tasks.ownership(self.root, rid):
            pass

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
