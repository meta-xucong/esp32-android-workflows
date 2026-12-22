"""T11. Broken inputs and outputs do not consume independent branches."""
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from phoneflow import local, runtime
from phoneflow.runner import Action
from phoneflow.storage import open_store


class IsolationTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.other = Mock(return_value={"rows": [{"text": "kept"}]})

    def execute(self, steps, **actions):
        flow = {"name": "branches", "steps": steps + [
            {"id": "other", "action": "other"},
            {"id": "out", "action": "report.json", "args": {"rows": "$other.rows"}}]}
        return runtime.execute(self.root, snapshot={"flow": flow},
                               build_actions=lambda _: {**local.registry(), "other": Action(self.other), **actions})

    def test_missing_child_results_for_actions_and_nested_children(self):
        child = {"steps": [{"id": "find", "action": "search"}], "outputs": {"items": "$find.items"}}
        nested = {"steps": [{"id": "inner", "workflow": child}], "outputs": {"items": "$inner.items"}}
        for source in (child, nested):
            for next_step in ({"action": "read"}, {"workflow": child}):
                for missing in (True, False):
                    with self.subTest(missing=missing, target=list(next_step)):
                        self.other.reset_mock()
                        find = Mock(side_effect=TimeoutError if missing else None, return_value={"items": []})
                        result = self.execute([{"id": "start", "workflow": source},
                                               {"id": "use", "foreach": "$start.items", **next_step}],
                                              search=Action(find), read=Action(Mock()))
                        self.assertEqual(result["status"], "partial" if missing else "completed")
                        self.assertEqual(find.call_count, 2 if missing else 1)
                        self.other.assert_called_once()
                        self.assertEqual(result["errors"].get("missing_input", 0), int(missing))
                        self.assertEqual(json.loads(Path(result["path"]).read_text()), [{"text": "kept"}])

    def test_missing_collection_only_skips_the_bad_item(self):
        inputs = [{"ref": x} for x in ("a", "b", "c", "d")]
        def read(ctx):
            return {"a": {"rows": [1]}, "b": {}, "c": {"rows": None}, "d": {"rows": [2]}}[ctx.item_key]
        gather = Mock(return_value={})
        result = self.execute([{"id": "src", "action": "src"},
                               {"id": "read", "action": "read", "foreach": "$src.items"},
                               {"id": "g", "action": "gather", "args": {"rows": "$read.rows"}}],
                              src=Action(lambda _: {"items": inputs}), read=Action(read), gather=Action(gather))
        self.assertEqual(result["status"], "partial")
        self.assertEqual(result["errors"], {"missing_output": 2})
        self.assertEqual(gather.call_args.kwargs["rows"], [1, 2])
        self.other.assert_called_once()
        with open_store(self.root) as store:
            self.assertEqual(store.load(result["run_id"])[1]["read", "b"].status, "skipped")

    def test_store_failure_is_not_a_missing_item(self):
        with patch("phoneflow.storage.Store.save", side_effect=sqlite3.OperationalError):
            result = self.execute([{"id": "a", "action": "read"}], read=Action(lambda _: {}))
        self.assertEqual((result["status"], result["error"]), ("failed", "OperationalError"))
        self.other.assert_not_called()

    def test_invalid_refs_and_scalars_do_not_poison_resume(self):
        inputs = [{"ref": []}, None, {"ref": 8}, {"ref": "last"}]
        actions = {"src": Action(lambda _: {"items": inputs}),
                   "read": Action(lambda ctx: {"rows": "invalid" if ctx.item_key == "8" else []})}
        result = self.execute([{"id": "src", "action": "src"},
                               {"id": "read", "action": "read", "foreach": "$src.items"}], **actions)
        self.assertEqual(result["errors"], {"missing_ref": 2, "missing_output": 1})
        resumed = runtime.execute(self.root, run_id=result["run_id"],
                                  build_actions=lambda _: {**local.registry(), **actions,
                                                           "other": Action(self.other)})
        self.assertEqual(resumed, result)
        self.other.assert_called_once()
