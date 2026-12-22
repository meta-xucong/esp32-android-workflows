"""T8. Synthetic gestures, interrupts and constrained dispatch."""

import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import Mock
from uuid import uuid4

from phoneflow import offline, runtime, workflows
from phoneflow.device.commands import CommandTimeout, DeviceOffline, StopRequested
from phoneflow.publishing import Permit, TargetUnavailable
from phoneflow.runner import Action
from phoneflow.storage import Outcome, SCHEMA, open_store

ROOT = Path(__file__).resolve().parents[1]


class SubmissionTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.root = Path(tmp.name)
        self.addCleanup(tmp.cleanup)
        self.permit = Permit.load(ROOT / "examples/fixtures/demo-permit.json")
        self.flow = workflows.load(ROOT / "examples/publish/wechat-send.yaml")
        self.flow["steps"].append({"id": "rest", "action": "other"})
        self.tap, self.rest = Mock(), Mock(return_value={})
        self.prepare = Mock(return_value=self.tap)

    def start(self, run_id=None, *, permit=True):
        actions = {"wechat.send": Action(self.prepare, device=True, publish=True),
                   "other": Action(self.rest)}
        return runtime.execute(self.root, snapshot={"flow": self.flow}, build_actions=lambda _: actions,
                               run_id=run_id, mode="test", permit=self.permit if permit else None)

    def test_normal_submit_never_repeats_or_records_payload(self):
        r = self.start()
        self.assertEqual((r["submitted"], r["status"]), (1, "completed"))
        self.assertEqual(self.start(r["run_id"], permit=False), r)
        self.assertEqual(self.start()["errors"], {"request_used": 1})
        self.prepare.assert_called_once()
        self.tap.assert_called_once_with()
        self.assertEqual(self.rest.call_count, 2)  # A new run still executes unrelated work.
        with open_store(self.root) as store:
            snapshot, steps = store.load(r["run_id"])
            self.assertNotIn(self.permit.args["target"], json.dumps(snapshot))
            self.assertEqual(steps["submit", "-"].output, {"status": "submitted"})

    def test_no_permission_or_wrong_target_never_prepares(self):
        self.assertEqual(self.start(permit=False)["errors"], {"not_authorized": 1})
        self.flow["steps"][0]["args"]["target"] = "Another"
        self.assertEqual(self.start()["errors"], {"not_authorized": 1})
        self.prepare.assert_not_called()
        self.tap.assert_not_called()

    def test_interruption_during_dispatch_survives_restart(self):
        self.tap.side_effect = KeyboardInterrupt
        first = self.start()
        self.assertEqual((first["status"], first["unknown"]), ("interrupted", 1))
        final = self.start(first["run_id"])
        self.assertEqual((final["status"], final["unknown"]), ("partial", 1))
        self.tap.assert_called_once()
        self.rest.assert_called_once()

    def test_disconnect_after_tap_does_not_defer_or_block_following_work(self):
        self.tap.side_effect = DeviceOffline
        r = self.start()
        self.assertEqual((r["unknown"], r["status"]), (1, "partial"))
        self.assertEqual(self.start(r["run_id"]), r)
        self.tap.assert_called_once()
        self.rest.assert_called_once()

    def test_timeout_during_tap(self):
        self.tap.side_effect = CommandTimeout
        r = self.start()
        self.assertEqual(r["unknown"], 1)
        self.assertEqual(self.start(r["run_id"]), r)
        self.tap.assert_called_once()

    def test_prepare_failure_is_skipped_without_consuming_permit(self):
        self.prepare.side_effect = TargetUnavailable
        r = self.start()
        self.assertEqual(r["skipped"], 1)
        self.assertNotIn("unknown", r)
        self.tap.assert_not_called()
        self.prepare.side_effect = None
        self.assertEqual(self.start()["submitted"], 1)

    def test_changed_permit_cannot_replace_stopped_request(self):
        self.prepare.side_effect = StopRequested
        r = self.start()
        self.permit = Permit(self.permit.request_id, self.permit.action,
                             {**self.permit.args, "text": "changed"})
        with self.assertRaises(PermissionError):
            self.start(r["run_id"])
        self.tap.assert_not_called()

    def test_all_five_simulations_send_nothing_and_do_not_consume_live_requests(self):
        for path in sorted((ROOT / "examples/publish").glob("*.yaml")):
            flow = workflows.load(path)
            step = flow["steps"][0]
            args = {key: "synthetic" for key in step["args"]}
            permit = Permit(str(uuid4()), step["action"], args)
            r = offline.execute(self.root, snapshot={"flow": flow, "fixture": {}}, permit=permit)
            self.assertEqual((r["status"], r["simulated"]), ("completed", 1))
            self.assertNotIn("submitted", r)
            with open_store(self.root) as store:
                self.assertTrue(store.dispatched("mock", permit.request_id))
                self.assertFalse(store.dispatched("adb", permit.request_id))
        self.tap.assert_not_called()

    def test_v1_progress_opens_in_both_versions_and_claim_is_atomic(self):
        directory = self.root / ".local"
        directory.mkdir()
        path = directory / "runs.sqlite3"
        snapshot = json.dumps({"flow": {"name": "previous", "steps": []}})
        with closing(sqlite3.connect(path)) as old, old:
            old.executescript(SCHEMA.read_text(encoding="utf-8"))
            old.execute("INSERT INTO runs VALUES ('old','previous','mock','completed',?,'a','b')",
                        (snapshot,))
        step = self.flow["steps"][0]
        with open_store(self.root) as store, open_store(self.root) as second:
            self.assertEqual(store.load("old")[0], json.loads(snapshot))
            rid = store.create({"flow": self.flow})
            key = self.permit.request_id
            self.assertTrue(store.claim("adb", key, rid, step, "-"))
            self.assertFalse(second.claim("adb", key, rid, step, "-"))
            second.save(rid, step, "-", Outcome("skipped", 0))
            self.assertEqual(store.load(rid)[1]["submit", "-"].status, "unknown")
        with closing(sqlite3.connect(path)) as old:
            self.assertEqual(old.execute("PRAGMA user_version").fetchone(), (1,))
            self.assertEqual(old.execute("SELECT snapshot FROM runs WHERE run_id='old'").fetchone(),
                             (snapshot,))
