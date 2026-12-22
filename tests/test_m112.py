"""Durable plans with isolated temporary stores and synthetic tasks only."""

import json
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event
from unittest.mock import patch

from phoneflow import entry, fleet, fleet_store, runtime, tasks
from phoneflow.__main__ import dispatch, parse_args
from phoneflow.storage import open_store


class FleetRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.plan = self.root / "plan.json"
        self.jobs = [{"device": name, "preset": "douyin_feed", "params": {"count": 1}}
                     for name in "ababab"]
        self.write()

    def write(self, **options):
        plan = {"devices": {"a": "a.toml", "b": "b.toml"}, "jobs": self.jobs, "workers": 1}
        self.plan.write_text(json.dumps({**plan, **options}), encoding="utf8")

    def cli(self, *args):
        return dispatch(parse_args([*args, "--work-dir", str(self.root)]))

    def latest(self):
        return self.cli("fleet-status")["fleets"][0]["fleet_id"]

    def recover(self, when):
        real = entry.launch

        def simulate(*args, **kwargs):
            if when == "before":
                raise SystemExit
            if when == "created":
                with patch("phoneflow.tasks.managed", side_effect=SystemExit):
                    return real(*args, **kwargs)
            real(*args, **kwargs)
            raise SystemExit

        with patch("phoneflow.entry.launch", side_effect=simulate), self.assertRaises(SystemExit):
            fleet.run(self.root, self.plan)
        self.plan.unlink()
        fid = self.latest()
        old = self.cli("fleet-status", fid)
        self.assertEqual(old["status"], "interrupted")
        self.assertEqual(old["completed"], int(when == "finished"))
        with patch("phoneflow.entry.launch", wraps=real) as launch:
            result = self.cli("fleet-resume", fid)
            self.assertEqual(launch.call_count, 5 if when == "finished" else 6)
            self.assertEqual(self.cli("fleet-resume", fid), result)
            self.assertEqual(launch.call_count, 5 if when == "finished" else 6)
        self.assertEqual(result["completed"], 6)
        self.assertEqual([r["device"] for r in result["jobs"]], ["mock/" + x for x in "ababab"])
        if when != "before":
            self.assertEqual(result["jobs"][0]["run_id"], old["jobs"][0]["run_id"])
        with open_store(self.root) as store:
            self.assertEqual(store.db.execute("SELECT count(*) FROM runs").fetchone()[0], 6)
            self.assertEqual(store.db.execute("SELECT count(*) FROM run_attempts").fetchone()[0], 6)
            self.assertEqual(store.db.execute("SELECT count(*) FROM dispatches").fetchone()[0], 0)
        self.assertEqual(tasks.status(self.root, active=True)["active"], [])

    def test_interrupted_before_child_created(self):
        self.recover("before")

    def test_interrupted_after_child_created(self):
        self.recover("created")

    def test_interrupted_before_result_recorded(self):
        self.recover("finished")

    def test_stop_restores_unassigned_and_does_not_cancel_next_attempt(self):
        started = Event()
        real = entry.launch

        def hold(*args, **kwargs):
            started.set()
            if not kwargs["stop"].wait(3):
                raise TimeoutError
            return real(*args, **kwargs)

        with patch("phoneflow.entry.launch", side_effect=hold), ThreadPoolExecutor(1) as pool:
            pending = pool.submit(fleet.run, self.root, self.plan)
            self.assertTrue(started.wait(3))
            fid = self.latest()
            self.assertEqual(self.cli("fleet-status", fid)["status"], "running")
            with self.assertRaises(tasks.AlreadyRunning):
                self.cli("fleet-resume", fid)
            with open_store(self.root) as store:
                token = fleet_store.generation(store, fid)
            self.assertEqual(self.cli("fleet-stop", fid)["status"], "stop_requested")
            result = pending.result(timeout=4)
        self.assertEqual(result["status"], "interrupted")
        self.assertEqual([r["status"] for r in result["jobs"]], ["interrupted"] + ["queued"] * 5)
        self.assertEqual(self.cli("fleet-stop", fid)["status"], "not_running")
        tasks.marker(self.root, token).touch()
        resumed = self.cli("fleet-resume", fid)
        self.assertEqual(resumed["completed"], 6)
        self.assertEqual(resumed["jobs"][0]["run_id"], result["jobs"][0]["run_id"])

    def test_one_stopped_child_pauses_only_that_queue(self):
        self.write(workers=2)
        started, run_ids = Event(), []

        def hold(ctx, **kwargs):
            run_ids.append(ctx.output_dir.name)
            if ctx.output_dir.name == run_ids[0]:
                started.set()
                ctx.control.pause(3)
            return {"items": []}

        with patch("phoneflow.offline.douyin.browse", side_effect=hold), ThreadPoolExecutor(1) as pool:
            pending = pool.submit(fleet.run, self.root, self.plan)
            self.assertTrue(started.wait(3))
            fid = self.latest()
            active = self.cli("fleet-status", fid)
            first = next(r for r in active["jobs"] if r.get("run_id") == run_ids[0])
            self.assertEqual(tasks.stop(self.root, first["run_id"])["status"], "stop_requested")
            result = pending.result(timeout=4)
        self.assertEqual(result["completed"], 3)
        self.assertEqual(result["remaining"], 3)
        for job in result["jobs"]:
            if job["device"] != first["device"]:
                self.assertEqual(job["status"], "completed")

    def test_unknown_gesture_not_repeated_on_resume(self):
        self.write(jobs=self.jobs[:1])
        with patch("phoneflow.offline.douyin.browse", side_effect=SystemExit), self.assertRaises(SystemExit):
            fleet.run(self.root, self.plan)
        fid = self.latest()
        with patch("phoneflow.offline.douyin.browse") as action:
            result = self.cli("fleet-resume", fid)
            self.assertEqual(result["status"], "partial")
            self.assertEqual(result["jobs"][0]["unknown"], 1)
            self.assertEqual(self.cli("fleet-resume", fid), result)
            action.assert_not_called()

    def test_disconnected_queue_and_other_device(self):
        original = entry.launch
        def drop(*args, **kwargs):
            if kwargs["mock_alias"] == "mock/a":
                return {"status": "interrupted", "reason": "DeviceOffline"}
            return original(*args, **kwargs)
        with patch("phoneflow.entry.launch", side_effect=drop):
            result = fleet.run(self.root, self.plan)
        self.assertEqual([r["status"] for r in result["jobs"]], [
            "interrupted", "completed", "queued", "completed", "queued", "completed"])
        with patch("phoneflow.entry.launch", wraps=original) as launch:
            self.assertEqual(fleet.resume(self.root, result["fleet_id"])["completed"], 6)
            self.assertEqual([c.kwargs["mock_alias"] for c in launch.call_args_list], ["mock/a"] * 3)

    def test_expired_jobs_stay_skipped_and_do_not_get_children(self):
        self.write(jobs=self.jobs[:3], queue_seconds=1)
        with patch("phoneflow.fleet.time") as clock:
            clock.monotonic.side_effect = [0, .1, 1, 2]
            result = fleet.run(self.root, self.plan)
        self.assertEqual([row["status"] for row in result["jobs"]], ["completed", "skipped", "skipped"])
        self.assertEqual(result["jobs"][1]["error"], "QueueTimeout")
        self.assertNotIn("run_id", result["jobs"][1])
        with patch("phoneflow.entry.launch") as start:
            self.assertEqual(fleet.resume(self.root, result["fleet_id"]), result)
            start.assert_not_called()

    def test_configured_mode_and_original_binding_required_even_if_file_disappears(self):
        config = self.root / "a.toml"
        template = '[device]\nalias="a"\ndriver="adb"\nserial="test-usb-{}"\n'
        config.write_text(template.format(1), encoding="utf8")
        self.write(jobs=self.jobs[::2])
        with patch("phoneflow.entry.launch", side_effect=SystemExit), self.assertRaises(SystemExit):
            fleet.run(self.root, self.plan, configured=True)
        fid = self.latest()
        with patch("phoneflow.live.Android.adb") as adb:
            with self.assertRaises(runtime.DeviceMismatch):
                self.cli("fleet-resume", fid)
            config.unlink()
            missing = self.cli("fleet-resume", fid, "--configured")
            self.assertEqual(missing["remaining"], 3)
            config.write_text(template.format(2), encoding="utf8")
            changed = self.cli("fleet-resume", fid, "--configured")
            self.assertEqual(changed["jobs"][0]["error"], "DeviceMismatch")
            self.assertEqual(changed["remaining"], 3)
            self.assertNotIn("test-usb", json.dumps(changed))
            adb.assert_not_called()
        with open_store(self.root) as store:
            self.assertNotIn("test-usb", json.dumps(fleet_store.load(store, fid)))

    def test_crashed_owner_and_stale_stop_token(self):
        with patch("phoneflow.fleet.schedule", side_effect=SystemExit), self.assertRaises(SystemExit):
            fleet.run(self.root, self.plan)
        fid = self.latest()
        with open_store(self.root) as store:
            fleet_store.set_generation(store, fid, "a" * 32)
        self.assertFalse(self.cli("fleet-status")["fleets"][0]["active"])
        self.assertEqual(self.cli("fleet-stop", fid)["status"], "not_running")
        self.assertEqual(self.cli("fleet-status", fid)["remaining"], 6)
        with self.assertRaises(runtime.DeviceMismatch):
            self.cli("fleet-resume", fid, "--configured")
        self.assertEqual(self.cli("fleet-resume", fid)["completed"], 6)

    def test_batch_snapshot_keeps_its_original_order_without_the_plan_file(self):
        self.write(jobs=[{"device": "b", "batch": {"platforms": ["xhs"], "keywords": ["demo"],
                                                  "posts": 1}}, self.jobs[0]])
        with patch("phoneflow.tasks.managed", side_effect=SystemExit), self.assertRaises(SystemExit):
            fleet.run(self.root, self.plan)
        fid = self.latest()
        rid = self.cli("fleet-status", fid)["jobs"][0]["run_id"]
        self.plan.unlink()
        result = self.cli("fleet-resume", fid)
        self.assertEqual(result["jobs"][0]["run_id"], rid)
        self.assertEqual([r["device"] for r in result["jobs"]], ["mock/b", "mock/a"])
        self.assertEqual(result["completed"], 2)
        self.assertEqual(tasks.status(self.root, rid)["parts"][0]["status"], "completed")

    def test_same_alias_in_two_plans_has_separate_stop_scope(self):
        self.write(jobs=self.jobs[:1])
        started = Event()
        events, requests = [], []
        def run_child(*args, **kwargs):
            event = kwargs["stop"]
            events.append(event)
            if len(events) == 1:
                started.set()
                return {"status": "interrupted" if event.wait(3) else "failed"}
            requests.append(fleet_store.stop(self.root, first_id)["status"])
            events[0].wait(2)
            return {"status": "interrupted" if event.is_set() else "completed"}

        with patch("phoneflow.entry.launch", side_effect=run_child), ThreadPoolExecutor(1) as pool:
            first = pool.submit(fleet.run, self.root, self.plan)
            self.assertTrue(started.wait(3))
            first_id = self.latest()
            second = fleet.run(self.root, self.plan)
            self.assertEqual(first.result(timeout=4)["status"], "interrupted")
        self.assertEqual(requests, ["stop_requested"])
        self.assertEqual(second["status"], "completed")
        self.assertNotEqual(first_id, second["fleet_id"])
        self.assertEqual(self.cli("fleet-status", "--limit", "1")["fleets"][0]["fleet_id"], first_id)
        done = self.cli("fleet-status", "--status", "completed")
        self.assertEqual(done["fleets"][0]["fleet_id"], second["fleet_id"])

    def test_single_child_recovered_manually_is_not_dispatched_again(self):
        self.write(jobs=self.jobs[:2])
        with patch("phoneflow.tasks.managed", side_effect=SystemExit), self.assertRaises(SystemExit):
            fleet.run(self.root, self.plan)
        fid = self.latest()
        rid = self.cli("fleet-status", fid)["jobs"][0]["run_id"]
        self.assertEqual(self.cli("resume", rid)["status"], "completed")
        with patch("phoneflow.entry.launch", wraps=entry.launch) as launch:
            self.assertEqual(self.cli("fleet-resume", fid)["completed"], 2)
            self.assertEqual(launch.call_count, 1)
            self.assertEqual(launch.call_args.kwargs["mock_alias"], "mock/b")
        self.assertEqual(tasks.stats(self.root, rid)["invocations"], 1)

    def test_keyboard_interrupt_returns_recoverable_plan_id(self):
        with patch("phoneflow.entry.launch", side_effect=KeyboardInterrupt):
            result = self.cli("fleet", str(self.plan))
        self.assertEqual((result["status"], result["remaining"]), ("interrupted", 6))
        self.assertEqual(result["fleet_id"], self.latest())
        self.assertEqual(self.cli("fleet-resume", result["fleet_id"])["completed"], 6)

    def test_stop_between_claim_and_launch_does_not_issue_a_task(self):
        original = fleet_store.claim
        def cancel(store, fid, index, ms):
            rid = original(store, fid, index, ms)
            self.assertEqual(fleet_store.stop(self.root, fid)["status"], "stop_requested")
            return rid
        with patch("phoneflow.fleet_store.claim", side_effect=cancel), patch("phoneflow.entry.launch") as start:
            result = self.cli("fleet", str(self.plan))
            start.assert_not_called()
        self.assertEqual(result["remaining"], 6)
        self.assertEqual(self.cli("fleet-resume", result["fleet_id"])["completed"], 6)
