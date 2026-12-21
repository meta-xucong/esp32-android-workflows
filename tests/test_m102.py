"""Generation-scoped cancellation and incomplete attempt reporting."""

import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event
from unittest.mock import patch

from phoneflow import excel, local, runtime, tasks
from phoneflow.device.commands import Control
from phoneflow.runner import Action
from phoneflow.storage import open_store


class StopTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.pool = self.enterContext(ThreadPoolExecutor(1))

    def test_stop_bypasses_held_writer_and_is_scoped_to_generation(self):
        started, stopped = Event(), Event()

        def hold(ctx):
            started.set()
            try:
                ctx.control.pause(6)
            finally:
                stopped.set()
            return {}

        job = self.pool.submit(runtime.execute, self.root,
            snapshot={"flow": {"name": "t", "steps": [{"id": "s", "action": "test"}]}},
            build_actions=lambda _: {"test": Action(hold, device=True)})
        self.assertTrue(started.wait(5))
        with open_store(self.root) as store, store.db:
            store.db.execute("BEGIN IMMEDIATE")
            rid = tasks.status(self.root)["run_id"]
            gen = store.db.execute("SELECT generation FROM run_control").fetchone()[0]
            self.assertEqual(tasks.stop(self.root, rid)["status"], "stop_requested")
            self.assertTrue(stopped.wait(1))
        self.assertEqual(job.result(timeout=4)["status"], "interrupted")
        path = tasks.marker(self.root, gen)
        path.parent.mkdir(exist_ok=True)
        path.touch()
        result = runtime.execute(self.root, run_id=rid, build_actions=lambda _: {"test": Action(lambda ctx: {})})
        self.assertEqual(result["status"], "completed")

    def test_abandoned_generation_has_no_invented_duration(self):
        with open_store(self.root) as store:
            rid = store.create({"flow": {"name": "test", "steps": []}})
            with self.assertRaises(SystemExit):
                with tasks.managed(store, rid, Control()):
                    raise SystemExit
        self.assertEqual(tasks.stats(self.root, rid)["incomplete"], 1)
        runtime.execute(self.root, run_id=rid, build_actions=lambda _: {})
        stats = tasks.stats(self.root, rid)
        self.assertEqual((stats["invocations"], stats["incomplete"]), (2, 1))
        self.assertIsNone(stats["attempts"][0]["elapsed_ms"])

    def test_stop_during_final_sheet_keeps_prior_book(self):
        real = excel.sheet

        def interrupt(book, name, *args, **kwargs):
            if name == "评论原文":
                rid = tasks.status(self.root)["run_id"]
                self.output = self.root / "outputs" / rid
                self.output.mkdir(parents=True, exist_ok=True)
                (self.output / "review.xlsx").write_bytes(b"original")
                self.assertEqual(tasks.stop(self.root, rid)["status"], "stop_requested")
            return real(book, name, *args, **kwargs)

        rows = [{"platform": "xhs", "post_ref": "a", "id": str(i), "text": "demo"} for i in range(1000)]
        flow = {"name": "export", "steps": [{"id": "r", "action": "report.xlsx", "args": {"rows": rows}}]}
        with patch.object(excel, "sheet", side_effect=interrupt):
            job = runtime.execute(self.root, snapshot={"flow": flow}, build_actions=lambda _: local.registry())
        self.assertEqual(job["status"], "interrupted")
        self.assertEqual((self.output / "review.xlsx").read_bytes(), b"original")
        self.assertFalse(list(self.output.glob("*.tmp.xlsx")))
