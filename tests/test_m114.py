"""Composition and limits in a single process, without a phone."""

import json
import tempfile
import unittest
from pathlib import Path

from phoneflow import archive, entry, runtime, tasks, workflows
from phoneflow.device.commands import Control
from phoneflow.runner import Action
from phoneflow.storage import open_store


class BudgetTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.seen = []
        self.control = Control(run_timeout=20)
        self.items = [{"ref": str(i)} for i in range(4)]

    def execute(self, steps, budget=None, *, rid=None, action=None):
        def read(ctx, key):
            self.seen.append(key)
            return {"rows": [key]}

        flow = {"name": "limits", "params": {"list": self.items, "empty": []}, "steps": steps}
        if budget is not None:
            flow["budget"] = budget
        return runtime.execute(self.root, run_id=rid, snapshot={"flow": flow}, control=self.control,
                               build_actions=lambda _: {"read": Action(action or read)})

    def test_conditions_skip_empty_and_too_late_without_extra_reads(self):
        self.execute([{"id": str(i), "action": "read", "args": {"key": i}, "when": when}
                      for i, when in enumerate([{"nonempty": "$params.empty"}, {"empty": "$params.empty"},
                                                {"min_seconds": 30}, {"nonempty": "$params.list"},
                                                {"empty": "$failed.items"}])])
        self.assertEqual(self.seen, [1, 3])
        self.assertEqual(self.control.metrics["layout_reads"], 0)

    def test_shared_quantity_limits_nested_and_plain_loops(self):
        child = {"steps": [{"id": "read", "action": "read", "args": {"key": "$params.word"}}]}
        result = self.execute([{"id": "first", "workflow": child, "foreach": "$params.list",
                                "args": {"word": "$item.ref"}, "max_items": 2},
                               {"id": "second", "action": "read", "foreach": "$params.list",
                                "args": {"key": "$item.ref"}},
                               {"id": "end", "action": "read", "args": {"key": "end"}}],
                              {"items": 3, "seconds": 10})
        self.assertEqual(self.seen, ["0", "1", "0", "end"])
        self.assertEqual(result["limited_items"], 5)
        self.assertEqual(result["status"], "partial")

    def test_stop_and_resume_count_saved_positions_only_once(self):
        steps = [{"id": "list", "action": "read", "foreach": "$params.list", "args": {"key": "$item.ref"}}]
        def interrupt(ctx, key):
            self.seen.append(key)
            if key == "1":
                raise KeyboardInterrupt
            return {"rows": [key]}
        stopped = self.execute(steps, {"items": 2}, action=interrupt)
        self.assertEqual(stopped["status"], "interrupted")
        done = self.execute([], rid=stopped["run_id"])
        self.assertEqual(self.seen, ["0", "1", "1"])
        self.assertEqual(done["limited_items"], 2)

    def test_time_budget_stops_reads_and_keeps_existing_results(self):
        def read(ctx, key):
            self.seen.append(key)
            self.assertLessEqual(ctx.control.deadline, self.deadline)
            ctx.control.deadline = 0
            return {"rows": [key]}
        self.deadline = self.control.deadline
        result = self.execute([{"id": "read", "action": "read", "foreach": "$params.list",
                                "args": {"key": "$item.ref"}}], {"seconds": 1}, action=read)
        self.assertEqual((result["status"], result["reason"]), ("interrupted", "BudgetExpired"))
        self.assertEqual(self.seen, ["0"])
        with open_store(self.root) as store:
            self.assertEqual(store.outcomes(result["run_id"])["read", "0"].status, "completed")

    def test_option_language_does_not_interpret_expressions(self):
        path = self.root / "test.yaml"
        for spec in ({"when": {"eval": "anything"}}, {"when": "false"}, {"max_items": -1},
                     {"when": {"empty": "text"}}, {"when": {"min_seconds": False}}):
            path.write_text(json.dumps({"steps": [{"id": "a", "action": "read", **spec}]}), "utf8")
            with self.assertRaises(ValueError):
                workflows.load(path)


class ReviewTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.path = entry.EXAMPLES / "bounded-review.yaml"
        self.items = {p: [{"ref": str(i), "title": "demo", "author_ref": "id", "likes": 10 - i,
                           "comments": [{"id": "one", "text": "word", "screen": 2 if i == 0 else 1}]}
                          for i in range(6)] for p in ("xhs", "douyin")}

    def launch(self, faults=None):
        source = self.root / "items.json"
        source.write_text(json.dumps(self.items), encoding="utf8")
        return entry.launch(self.root, workflow=self.path, params={"keyword": "demo"}, fixture=source, faults=faults)

    def test_five_per_source_two_follow_ups_and_rebuild(self):
        for posts in self.items.values():
            posts.extend([dict(posts[0], ad=True, ref="ad", likes=100),
                          dict(posts[0], kind="live", ref="live", likes=200)])
        result = self.launch()
        self.assertEqual(result["posts_by_platform"], {"douyin": 5, "xhs": 5})
        self.assertEqual((result["initial_comments"], result["added"], result["comments"]), (8, 2, 10))
        self.assertEqual(result["decisions"], {"filled": 2})
        rid = result["run_id"]
        counts = tasks.stats(self.root, rid)
        self.assertEqual((counts["device_calls"], counts["layout_reads"], counts["screenshots"]), (0, 0, 0))
        self.assertEqual(counts["actions"]["xhs.review"]["recorded"], 6)
        with open_store(self.root) as store:
            self.assertEqual(store.db.execute("SELECT count(*) FROM dispatches").fetchone()[0], 0)
        self.assertEqual(archive.export(self.root, rid)["added"], 2)
        self.assertEqual(entry.launch(self.root, run_id=rid)["comments"], 10)

    def test_empty_sources_and_no_extra_review(self):
        self.items = {"xhs": [], "douyin": []}
        result = self.launch()
        self.assertEqual((result["posts"], result["conditional_skips"]), (0, 2))
        counts = tasks.stats(self.root, result["run_id"])["actions"]
        self.assertFalse(any(k.endswith(".review") for k in counts))

    def test_timeout_in_one_group_keeps_other_outputs(self):
        faults = self.root / "faults.json"
        faults.write_text(json.dumps({"failures": {"videos/douyin.search/-": 2}}), encoding="utf8")
        result = self.launch(faults)
        self.assertEqual(result["status"], "partial")
        self.assertEqual(result["posts_by_platform"], {"xhs": 5, "douyin": 0})
        self.assertTrue(Path(result["path"]).exists())

    def test_duplicates_and_one_extra_target_per_platform(self):
        for posts in self.items.values():
            posts[1]["comments"][0]["screen"] = 2
            posts.insert(2, posts[1].copy())
        result = self.launch()
        self.assertEqual(result["posts"], 8)
        self.assertEqual((result["added"], result["gaps"]), (2, 2))
        self.assertEqual(result["decisions"], {"filled": 2, "budget": 2})

    def test_legacy_workflow_matches_original_order_and_only_reads_once(self):
        result = entry.launch(self.root, preset="cross_platform_review")
        with open_store(self.root) as store:
            sequence = store.db.execute("SELECT step_id,attempts FROM steps WHERE run_id=? ORDER BY rowid",
                                        (result["run_id"],)).fetchall()
        expected = ["videos/selected", "videos/collected", "videos/collected",
                    "notes/selected", "notes/collected", "notes/collected", "combined", "report"]
        self.assertEqual(sequence, [(key, 1) for key in expected])
        self.assertNotIn("conditional_skips", result)
        self.assertNotIn("limited_items", result)
        self.assertEqual(result["comments"], 4)
