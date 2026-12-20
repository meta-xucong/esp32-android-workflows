import tempfile
import unittest
from pathlib import Path

import yaml

from phoneflow import runtime, workflows
from phoneflow.device.commands import Control
from phoneflow.runner import Action
from phoneflow.storage import open_store


class ChildTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.child = self.root / "work.yaml"
        self.child.write_text(yaml.safe_dump({
            "name": "work", "params": {"word": "default"},
            "steps": [{"id": "one", "action": "read", "args": {"value": "$params.word"}}],
            "outputs": {"rows": "$one.rows"},
        }), encoding="utf-8")
        self.path = self.root / "flow.yaml"
        self.path.write_text(yaml.safe_dump({
            "name": "test", "params": {"q": "abc"},
            "steps": [
                {"id": "left", "workflow": "work.yaml", "args": {"word": "$params.q"}},
                {"id": "right", "workflow": "work.yaml"},
                {"id": "all", "action": "gather", "args": {"a": "$left.rows", "b": "$right.rows"}},
            ],
        }), encoding="utf-8")

    def test_one_snapshot_two_namespaces_and_no_replay(self):
        seen = []

        def read(ctx, value):
            seen.append(value)
            if len(seen) == 2:
                raise KeyboardInterrupt
            return {"rows": [value]}

        def registry(_):
            return {"read": Action(read), "gather": Action(lambda ctx, a, b: {"rows": a + b})}

        first = runtime.execute(self.root, snapshot={"flow": workflows.load(self.path)}, build_actions=registry)
        self.assertEqual(first["status"], "interrupted")
        self.child.write_text("changed", encoding="utf-8")
        result = runtime.execute(self.root, run_id=first["run_id"], build_actions=registry)
        self.assertEqual(result["status"], "completed")
        self.assertEqual(seen, ["abc", "default", "default"])
        with open_store(self.root) as db:
            _, saved = db.load(first["run_id"])
        self.assertEqual(saved["all", "-"].output["rows"], ["abc", "default"])
        self.assertEqual({k[0] for k in saved}, {"left/one", "right/one", "all"})

    def test_foreach_passes_data_once_and_shares_the_control(self):
        flow = workflows.load(self.path)
        flow["steps"] = [
            {"id": "list", "action": "list"},
            {"id": "batch", "workflow": flow["steps"][0]["workflow"], "foreach": "$list.items",
             "args": {"word": "$item.ref"}},
            {"id": "sink", "action": "sink", "args": {"rows": "$batch.rows"}},
        ]
        words = ["a/b", "$params.q"]
        control = Control()
        seen = []

        def read(ctx, value):
            seen.append(ctx.control)
            return {"rows": [value]}

        actions = {
            "list": Action(lambda ctx: {"items": [{"ref": w} for w in words]}),
            "read": Action(read),
            "sink": Action(lambda ctx, rows: {"rows": rows}),
        }
        result = runtime.execute(self.root, snapshot={"flow": flow}, build_actions=lambda _: actions,
                                 control=control)
        self.assertEqual(seen, [control, control])
        with open_store(self.root) as db:
            _, saved = db.load(result["run_id"])
        self.assertEqual(saved["sink", "-"].output["rows"], words)

    def test_recursive_files_cannot_start_an_unbounded_workflow(self):
        self.child.write_text("steps: [{id: loop, workflow: flow.yaml}]", encoding="utf-8")
        with self.assertRaises(ValueError):
            workflows.load(self.path)
