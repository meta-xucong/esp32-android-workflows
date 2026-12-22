"""Developer-only action contract and extension tests."""

import inspect
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from openpyxl import load_workbook

from phoneflow import batch, entry, live, offline, stress
from phoneflow.adapters import xhs
from phoneflow.__main__ import parse_args
from phoneflow.storage import open_store


class PlatformTests(unittest.TestCase):
    def test_registry_semantics_signatures_and_collections(self):
        specs = json.loads((entry.EXAMPLES.parent / "contracts/actions.json").read_text("utf8"))["actions"]
        simulated = offline.registry({"fixture": {}})
        drivers = live.registry(None, {})
        self.assertEqual(set(simulated), set(drivers))
        self.assertEqual(set(simulated), set(specs))
        for name, spec in specs.items():
            with self.subTest(action=name):
                left, right = simulated[name], drivers[name]
                self.assertEqual(left.retry_safe, right.retry_safe)
                self.assertEqual(left.collect, right.collect)
                for action in (left, right):
                    self.assertEqual(action.publish, spec["kind"] == "publish")
                    args = dict.fromkeys(spec["args"] + spec.get("optional", []))
                    signature = inspect.signature(action.execute)
                    signature.bind(None, **args)
                    signature.bind(None, **dict.fromkeys(spec["args"]))
                    if spec["kind"] == "read" and action.collect != "rows":
                        self.assertIn(action.collect, spec["outputs"])

    def test_gesture_timeouts_are_never_replayed(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        for action, args in (("wechat.open", {"account": "main"}), ("android.back", {}),
                             ("douyin.browse", {"count": 3})):
            flow = {"name": "fault", "steps": [{"id": "item", "action": action, "args": args}]}
            snapshot = {"flow": flow, "fixture": {}, "failures": {action + "/-": 1}}
            result = offline.execute(root, snapshot=snapshot)
            self.assertEqual(result["unknown"], 1)
            self.assertEqual(offline.execute(root, run_id=result["run_id"])["unknown"], 1)
            with open_store(root) as store:
                self.assertEqual(store.outcomes(result["run_id"])["item", "-"].attempts, 1)

    def test_temporary_read_only_platform_is_isolated(self):
        from phoneflow.platforms import Source, SOURCES
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        flows = root / "flows"
        flows.mkdir()
        template = (entry.EXAMPLES / "flows/xhs.yaml").read_text("utf8")
        (flows / "demo.yaml").write_text(template.replace("xhs.", "demo."), encoding="utf8")
        with patch.dict(SOURCES, demo=Source("Demo", "demo.yaml", xhs.search)):
            parse_args(["batch", "--platform", "demo"])
            snapshot = batch.prepare({"keywords": ["test"], "platforms": ["demo"]}, root)
            snapshot["fixture"] = {"demo": [{"ref": "a", "title": "test", "likes": 8,
                "author_ref": "abc", "comments": [{"id": "r", "text": "one"}]}]}
            result = offline.execute(root, snapshot=snapshot)
            self.assertEqual((result["status"], result["comments"]), ("completed", 1))
            book = load_workbook(result["path"], read_only=True)
            try:
                self.assertEqual(book["作品明细"]["A5"].value, "Demo")
            finally:
                book.close()
            self.assertNotIn("demo.comment", offline.registry(snapshot))
            self.assertNotIn("demo.search", stress.ACTIONS)
            self.assertEqual(len(stress.start(root, topics=1, comments=1)["parts"]), 2)
        self.assertNotIn("demo.search", offline.registry(snapshot))
