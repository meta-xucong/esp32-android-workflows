"""M9.7 synthetic pressure, diagnostics, isolation, and checkpoint resume."""
import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock, patch

from openpyxl import load_workbook

from phoneflow import archive, batch, entry, offline, runtime, stress, tasks
from phoneflow.__main__ import dispatch, parse_args
from phoneflow.device.commands import BudgetExpired, StopRequested
from phoneflow.runner import Action
from phoneflow.storage import open_store


class StressTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.plan = dict(keywords=["public-a", "public-b"], posts=2, screens=2, comment_screens=2)
        self.snapshot = {**batch.prepare(self.plan, entry.EXAMPLES), "stress": "clean",
                         "fixture": stress.synthetic(self.plan, 6)}

    def cli(self, *args):
        return dispatch(parse_args([*args, "--work-dir", str(self.root)]))

    def test_overlap_by_platform_and_topic_and_no_source_text_in_metrics(self):
        with patch("phoneflow.live.execute") as adb:
            result = self.cli("stress", "--topics", "5", "--posts", "3", "--comments", "20")
            adb.assert_not_called()
        self.assertEqual((result["status"], result["posts"], result["comments"]), ("completed", 26, 520))
        raw = Path(result["stress"]["path"]).read_text(encoding="utf-8")
        metrics = json.loads(raw)
        for token in ("主题", "模拟", "t0-0", "keyword", "author_name"):
            self.assertNotIn(token, json.dumps(metrics, ensure_ascii=False))
        self.assertEqual((metrics["post_hits"], metrics["repeat_posts"]), (30, 4))
        self.assertEqual((metrics["repeat_comments"], metrics["screen_overlap"]), (80, 30))
        self.assertEqual([p["comments"] for p in metrics["parts"]], [60] * 10)
        self.assertEqual(metrics["counters"]["device_calls"], 0)
        self.assertEqual(metrics["elapsed_ms"], tasks.stats(self.root, result["run_id"])["elapsed_ms"])
        self.assertEqual(metrics["p95_part_ms"], max(p["elapsed_ms"] for p in metrics["parts"]))
        self.assertFalse(list(Path(result["path"]).parent.glob("*.tmp*")))
        book = load_workbook(result["path"])
        self.addCleanup(book.close)
        self.assertEqual(book["关键词命中"].max_row, 34)
        self.assertEqual(book["评论原文"].auto_filter.ref, "A4:H524")
        self.assertEqual(book["评论原文"]["G5"].value, "0")
        self.assertEqual(book["评论原文"]["G524"].value, "19")
        self.assertIn("A1:H1", book["评论原文"].merged_cells)
        self.assertEqual(book["评论原文"].row_dimensions[5].height, 32)
        self.assertIn("阅读说明", book["采集概览"]["A9"].value)

    def test_local_timeout_and_idempotent_supplement(self):
        r = self.cli("stress", "--topics", "3", "--comments", "7", "--inject-faults")
        self.assertEqual((r["status"], r["skipped"], r["recovered"]), ("partial", 1, 1))
        self.assertEqual(r["stress"]["part_states"], {"completed": 5, "partial": 1})
        self.assertEqual(r["gap_counts"], {"not_read": 1})
        self.assertEqual((r["posts"], r["comments"]), (10, 63))
        self.assertEqual(tasks.stats(self.root, r["run_id"])["retries"], 2)
        sample = entry.recollect(self.root, r["run_id"], "xhs", "t0-1", screens=3)
        with patch("phoneflow.storage.Store.load", side_effect=AssertionError):
            merged = archive.export(self.root, r["run_id"], supplements=[Path(sample["path"])] * 2)
        self.assertEqual((merged["added"], merged["gaps"], merged["comments"]), (8, 0, 71))
        self.assertEqual(archive.export(self.root, r["run_id"])["gaps"], 1)

    def test_live_needs_explicit_keywords_and_disallows_synthetic_options(self):
        with patch("phoneflow.live.execute") as device:
            for options in ([], ["--keyword", "a", "--topics", "3"], ["--keyword", "a", "--comments", "3"],
                            ["--keyword", "a", "--inject-faults"]):
                with self.assertRaises(ValueError):
                    self.cli("stress", "--device", "demo", *options)
            device.assert_not_called()
            self.cli("stress", "--device", "demo", "--keyword", "a", "--keyword", "a", "--keyword", "b")
            device.assert_called_once()
            snap = device.call_args.kwargs["snapshot"]
            self.assertEqual(snap["stress"], "live")
            self.assertEqual(len(snap["batch"]["parts"]), 4)
            self.assertNotIn("fixture", snap)
        for option in (["--keyword", "a"], ["--topics", "0"], ["--comments", "-1"], ["--screens", "0"]):
            with self.assertRaises(ValueError):
                self.cli("stress", *option)

    def test_no_message_draft_or_publish_action_can_enter_stress_run(self):
        blocked = Mock(side_effect=AssertionError)
        def registry(snapshot):
            actions = offline.registry(snapshot)
            actions.update({"bad": Action(blocked), "wechat.send": Action(blocked),
                            "douyin.review": Action(blocked, publish=True)})
            return actions
        steps = self.snapshot["batch"]["templates"]["douyin"]["steps"]
        steps.extend([{"id": "extra", "action": "bad"}, {"id": "write", "action": "wechat.send"}])
        result = runtime.execute(self.root, snapshot=self.snapshot, build_actions=registry)
        self.assertEqual(result["errors"], {"unsupported_action": 6})
        self.assertEqual(result["by_platform"], {"douyin": 0, "xhs": 18})
        blocked.assert_not_called()
        with open_store(self.root) as store:
            self.assertEqual(store.db.execute("SELECT count(*) FROM dispatches").fetchone()[0], 0)

    def test_cancel_and_budget_resume_keep_finished_reads_and_timings(self):
        for interruption in (StopRequested, BudgetExpired):
            visited = []
            def registry(snapshot):
                actions = offline.registry(snapshot)
                action = actions["douyin.review"]
                def read(ctx, **args):
                    visited.append((ctx.step_id, ctx.item_key))
                    if len(visited) == 2:
                        raise interruption
                    return action.execute(ctx, **args)
                actions["douyin.review"] = replace(action, execute=read)
                return actions
            result = runtime.execute(self.root, snapshot=self.snapshot, build_actions=registry)
            self.assertEqual(result["status"], "interrupted")
            rid = result["run_id"]
            path = Path(result["stress"]["path"])
            initial = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual((initial["comments"], initial["gaps"]), (6, 1))
            self.assertIsNone(initial["p95_part_ms"])
            self.assertEqual(archive.export(self.root, rid)["comments"], 6)
            after = runtime.execute(self.root, run_id=rid, build_actions=registry)
            self.assertEqual((after["status"], after["comments"]), ("completed", 36))
            self.assertEqual(visited.count(visited[0]), 1)
            final = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual((final["resumes"], final["part_states"]), (1, {"completed": 4}))
            self.assertGreaterEqual(final["parts"][0]["elapsed_ms"], initial["parts"][0]["elapsed_ms"])
            self.assertEqual(final["elapsed_ms"], tasks.stats(self.root, rid)["elapsed_ms"])
            self.assertFalse(tasks.status(self.root, active=True)["active"])

    def test_diagnostics_failure_preserves_original_output_and_releases_task(self):
        with patch("phoneflow.stress.save", side_effect=PermissionError):
            result = stress.start(self.root, topics=1, comments=2, comment_screens=1)
        self.assertEqual(result["stress"], {"error": "PermissionError"})
        self.assertEqual(result["comments"], 8)
        self.assertTrue(Path(result["path"]).is_file())
        self.assertFalse(tasks.status(self.root, active=True)["active"])
