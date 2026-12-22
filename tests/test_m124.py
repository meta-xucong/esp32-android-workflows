"""Offline fleet plan snapshots, discovery and recovery boundaries."""
import json
import tempfile
import unittest
from pathlib import Path
from threading import Event
from unittest.mock import patch

from phoneflow import entry, fleet, fleet_store, tasks, workflows
from phoneflow.__main__ import dispatch, parse_args
from phoneflow.storage import open_store
from phoneflow.summary import compact


class PlanTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.plan = self.root / "plan.json"
        self.jobs = [{"device": "a", "preset": "douyin_feed"} for _ in range(2)]
        self.write()

    def write(self, **kwargs):
        self.plan.write_text(json.dumps({"workers": 1, "devices": {"a": "a.toml"}, "jobs": self.jobs,
                                         **kwargs}), encoding="utf8")

    def counts(self, result):
        with open_store(self.root) as store:
            return [store.snapshot(j["run_id"])["flow"]["params"]["count"] for j in result["jobs"]]

    def test_queued_preset_has_original_template(self):
        template = self.root / "flow.yaml"
        data = workflows.load(entry.EXAMPLES / "douyin-browse.yaml")
        data["params"]["count"] = 1
        template.write_text(json.dumps(data), encoding="utf8")
        original = entry.launch
        calls = []

        def pause(*args, **kwargs):
            if calls:
                raise KeyboardInterrupt
            calls.append(1)
            return original(*args, **kwargs)

        with patch.dict(entry.PRESETS, {"douyin_feed": str(template)}):
            with patch("phoneflow.entry.launch", side_effect=pause):
                result = fleet.run(self.root, self.plan)
            data["params"]["count"] = 3
            template.write_text(json.dumps(data), encoding="utf8")
            done = fleet.resume(self.root, result["fleet_id"])
            self.assertEqual(self.counts(done), [1, 1])
            self.assertEqual(self.counts(fleet.run(self.root, self.plan)), [3, 3])
        with open_store(self.root) as store:
            _, plan = fleet_store.load(store, done["fleet_id"])
            self.assertEqual(len(plan["templates"]), 1)
            self.assertEqual(done["snapshot_mode"], "frozen")

    def test_oldest_active_and_interrupted_are_visible_across_pages(self):
        with open_store(self.root) as store:
            ids = [fleet_store.create(store, {"jobs": self.jobs}, "mock") for _ in range(24)]
            with store.db:
                store.db.execute("UPDATE fleet_jobs SET state='completed' WHERE fleet_id<>?", (ids[1],))
            with tasks.ownership(self.root, "fleet/" + ids[0]):
                fleet_store.set_generation(store, ids[0], "a" * 32)
                first = compact(fleet_store.status(self.root))
                self.assertEqual([r["fleet_id"] for r in first["fleets"][:2]], ids[:2])
                self.assertEqual((first["active_count"], first["interrupted_count"], first["total"]), (1, 1, 24))
                self.assertEqual(first["fleets"][2]["status"], "completed")
                self.assertEqual(first["next_before"], first["fleets"][-1]["fleet_id"])
                page = fleet_store.status(self.root, before=first["next_before"])
                self.assertEqual(len(page["fleets"]), 19)
                out = dispatch(parse_args(["fleet-status", "--status", "interrupted", "--work-dir", str(self.root)]))
                self.assertEqual([p["fleet_id"] for p in out["fleets"]], [ids[1]])
                self.assertEqual(fleet_store.status(self.root, ids[1])["snapshot_mode"], "legacy")
                self.assertTrue(fleet_store.status(self.root, ids[0])["active"])
                self.assertEqual(fleet_store.stop(self.root, ids[0])["status"], "stop_requested")
                self.assertEqual(fleet_store.status(self.root)["fleets"][0]["status"], "stop_requested")

    def test_safe_config_defaults_and_batch_inputs(self):
        self.write(jobs=[{**self.jobs[0], "params": {"pin": "redacted"}},
                         {"device": "a", "batch": {"keywords": ["demo"], "pin": "redacted"}}])
        config = self.root / "a.toml"
        config.write_text('[device]\nalias="a"\ndriver="adb"\nserial="private"\n'
                          '[presets.douyin_feed]\ncount=7\npassword="redacted"\n', encoding="utf8")
        with patch("phoneflow.entry.launch", return_value={"status": "completed"}) as launch:
            result = fleet.run(self.root, self.plan, configured=True)
        with open_store(self.root) as store:
            _, plan = fleet_store.load(store, result["fleet_id"])
        self.assertNotIn("redacted", json.dumps(plan))
        self.assertNotIn("private", json.dumps(plan))
        self.assertEqual(launch.call_args_list[0].kwargs["frozen"]["flow"]["params"]["count"], 7)
        self.assertIn("templates", launch.call_args_list[1].kwargs["frozen"]["batch"])

    def test_unresponsive_worker_keeps_ownership_until_exit(self):
        release, finished = Event(), Event()
        active = []
        original = fleet.start_worker

        def delayed(*args, **kwargs):
            active.append(kwargs["stop"])
            release.wait(3)
            return {"status": "interrupted"}

        def capture(*args, **kwargs):
            future = original(*args, **kwargs)
            future.add_done_callback(lambda _: finished.set())
            return future

        self.write(worker_seconds=1)
        with patch("phoneflow.entry.launch", side_effect=delayed), patch("phoneflow.fleet.STOP_GRACE", 0):
            try:
                with patch("phoneflow.fleet.monotonic", side_effect=[0, 2]), \
                        patch("phoneflow.fleet.start_worker", side_effect=capture):
                    blocked = fleet.run(self.root, self.plan)
                self.assertEqual(blocked["jobs"][0]["reason"], "WorkerUnresponsive")
                self.assertTrue(active[0].is_set())
                self.assertEqual(blocked["jobs"][1]["reason"], "QueuePaused")
                again = fleet.resume(self.root, blocked["fleet_id"])
                self.assertEqual(again["jobs"][0]["reason"], "WorkerUnresponsive")
                self.assertEqual(len(active), 1)
            finally:
                release.set()
                self.assertTrue(finished.wait(2))
        self.assertEqual(fleet.resume(self.root, blocked["fleet_id"])["completed"], 2)

    def test_stop_after_claim_and_lost_worker_are_distinct(self):
        original = fleet_store.claim

        def stop(store, fid, index, queued):
            rid = original(store, fid, index, queued)
            fleet_store.stop(self.root, fid)
            return rid

        with patch("phoneflow.fleet_store.claim", side_effect=stop), patch("phoneflow.entry.launch") as start:
            interrupted = fleet.run(self.root, self.plan)
            self.assertEqual(interrupted["jobs"][0]["reason"], "QueueCancelled")
            start.assert_not_called()
        with patch("phoneflow.fleet.execute", side_effect=RuntimeError):
            lost = fleet.resume(self.root, interrupted["fleet_id"])
            self.assertEqual(lost["jobs"][0]["reason"], "WorkerLost")
            self.assertEqual(compact(lost)["issues"][0]["reason"], "WorkerLost")

    def test_compact_prioritizes_a_sixth_active_row(self):
        rows = [{"active": i == 5, "fleet_id": str(i) * 32} for i in range(6)]
        self.assertEqual(compact({"status": "ok", "fleets": rows})["fleets"][0]["status"], "running")

    def test_batch_templates_survive_removal_of_current_flow_files(self):
        self.write(jobs=[{"device": "a", "batch": {"keywords": ["demo"], "platforms": ["xhs"]}}] * 2)
        with patch("phoneflow.fleet.schedule", side_effect=KeyboardInterrupt):
            result = fleet.run(self.root, self.plan)
        with open_store(self.root) as store:
            _, plan = fleet_store.load(store, result["fleet_id"])
            self.assertEqual(set(plan["templates"]), {"batch", "source/xhs"})
        with patch("phoneflow.workflows.load", side_effect=FileNotFoundError):
            resumed = fleet.resume(self.root, result["fleet_id"])
            self.assertEqual(resumed["completed"], 2)

    def test_legacy_plan_uses_previous_loading_convention(self):
        definition = {"jobs": self.jobs, "profiles": {}, "workers": 1, "queue_seconds": 180}
        with open_store(self.root) as store:
            fid = fleet_store.create(store, definition, "mock")
        done = fleet.resume(self.root, fid)
        self.assertEqual((done["snapshot_mode"], done["completed"]), ("legacy", 2))
