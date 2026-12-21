"""Offline acceptance scenarios T1 to T5. No ADB, serial port or external account."""

import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from dataclasses import replace
from pathlib import Path

import yaml

from phoneflow.__main__ import main
from phoneflow.offline import execute, registry
from phoneflow.runner import Action
from phoneflow.storage import open_store

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"
WORKFLOW = EXAMPLES / "review.yaml"
FIXTURE = EXAMPLES / "fixtures" / "review.json"
FAULTS = EXAMPLES / "fixtures" / "faults.json"


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


class OfflineTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.snapshot = {
            "flow": yaml.safe_load(WORKFLOW.read_text(encoding="utf-8")),
            "fixture": read_json(FIXTURE),
        }

    def cli(self, code, *args):
        buffer = io.StringIO()
        with redirect_stdout(buffer):
            actual = main([*map(str, args), "--work-dir", str(self.root)])
        self.assertEqual(actual, code, buffer.getvalue())
        self.assertEqual(len(buffer.getvalue().splitlines()), 1)
        return json.loads(buffer.getvalue())

    def saved(self, run_id):
        with open_store(self.root) as store:
            return store.load(run_id)[1]

    def test_cli_merges_by_platform_post_and_id_in_source_order(self):
        result = self.cli(0, "run", WORKFLOW)
        self.assertEqual((result["status"], result["skipped"], result["rows"]), ("completed", 0, 7))
        rows = read_json(result["path"])
        self.assertEqual([(r["platform"], r["post_ref"], r["id"]) for r in rows], [
            ("douyin", "dy-01", "c1"), ("douyin", "dy-01", "c2"), ("douyin", "dy-03", "c3"),
            ("xhs", "xhs-03", "c3"), ("xhs", "xhs-01", "c1"), ("xhs", "xhs-02", "c2"),
            ("xhs", "xhs-05", "c4"),
        ])
        self.assertEqual(rows[-1]["author_ref"], "demo-x5")
        saved = self.saved(result["run_id"])
        self.assertEqual(saved["videos", "-"].output["visited"], 3)
        posts = saved["posts", "-"].output["items"]
        self.assertEqual([p["likes"] for p in posts], [440, 300, 210, 190, 100])
        self.assertEqual(len(saved["xhs_comments", "xhs-01"].output["rows"]), 2)
        self.assertTrue(all(r.attempts == 1 for r in saved.values()))

    def test_no_id_keeps_distinct_rows_and_does_not_interpret_page_text(self):
        text = "$params.keyword"
        self.snapshot["fixture"]["douyin"][0]["comments"] = [{"text": text}, {"text": text}]
        result = execute(self.root, snapshot=self.snapshot)
        self.assertEqual([r["text"] for r in read_json(result["path"])[:2]], [text, text])

    def test_faults_recover_one_and_skip_one_without_replaying_either(self):
        result = self.cli(2, "run", WORKFLOW, "--faults", FAULTS)
        self.assertEqual(result["status"], "partial")
        self.assertEqual((result["recovered"], result["skipped"], result["rows"]), (1, 1, 6))
        saved = self.saved(result["run_id"])
        self.assertEqual(saved["dy_comments", "dy-01"].attempts, 2)
        self.assertEqual(saved["xhs_comments", "xhs-02"].attempts, 2)
        self.assertEqual(saved["xhs_comments", "xhs-02"].status, "skipped")
        self.assertEqual(read_json(result["path"])[-1]["post_ref"], "xhs-05")
        self.assertEqual(self.cli(2, "resume", result["run_id"]), result)

    def test_empty_is_a_successful_result(self):
        self.snapshot["flow"]["params"]["keyword"] = "no matches"
        result = execute(self.root, snapshot=self.snapshot)
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["recovered"], 0)
        self.assertEqual(read_json(result["path"]), [])

    def test_missing_post_ref_skips_only_that_post(self):
        del self.snapshot["fixture"]["douyin"][0]["ref"]
        result = execute(self.root, snapshot=self.snapshot)
        self.assertEqual(result["errors"], {"missing_ref": 1})
        self.assertEqual(result["rows"], 5)
        self.assertEqual(read_json(result["path"])[0]["post_ref"], "dy-03")

    def test_two_runs_have_separate_data_and_counts(self):
        first = execute(self.root, snapshot=self.snapshot)
        self.snapshot["flow"]["params"]["posts"] = 2
        second = execute(self.root, snapshot=self.snapshot)
        self.assertNotEqual(first["path"], second["path"])
        self.assertEqual(len(read_json(first["path"])), 7)
        self.assertEqual(len(read_json(second["path"])), 4)

    def test_parameter_overrides_are_typed_and_frozen_on_resume(self):
        first = self.cli(0, "run", WORKFLOW, "--param", "posts=2", "--param", "keyword=城市骑行")
        self.assertEqual(first["rows"], 4)
        self.assertEqual(self.cli(0, "resume", first["run_id"]), first)
        empty = self.cli(0, "run", WORKFLOW, "--param", "keyword=test=demo")
        self.assertEqual(empty["rows"], 0)

    def test_lost_source_does_not_stop_independent_branch_or_report(self):
        self.snapshot["failures"] = {"douyin.browse/-": 20}
        result = execute(self.root, snapshot=self.snapshot)
        self.assertEqual(result["errors"], {"TimeoutError": 1, "missing_input": 1})
        self.assertEqual(result["rows"], 4)
        self.assertEqual({r["platform"] for r in read_json(result["path"])}, {"xhs"})
        gesture = self.saved(result["run_id"])["videos", "-"]
        self.assertEqual((gesture.attempts, gesture.status), (1, "unknown"))

    def test_an_extra_action_can_be_registered_without_rewriting_the_runner(self):
        def extras(snapshot):
            def extra(ctx, **args):
                return {"rows": [{"platform": "demo", "post_ref": "demo", "text": "extra"}]}
            return {**registry(snapshot), "demo.read": Action(extra)}

        steps = self.snapshot["flow"]["steps"]
        steps.insert(-2, {"action": "demo.read", "id": "demo"})
        steps[-2]["args"]["sources"].append("$demo.rows")
        result = execute(self.root, snapshot=self.snapshot, build_actions=extras)
        self.assertEqual(result["rows"], 8)
        self.assertEqual(read_json(result["path"])[-1]["platform"], "demo")

    def test_offline_registry_does_not_execute_publish_actions(self):
        self.snapshot["flow"]["steps"].insert(0, {"id": "disabled", "action": "wechat.send"})
        result = execute(self.root, snapshot=self.snapshot)
        self.assertEqual(result["errors"], {"not_authorized": 1})
        self.assertEqual(self.saved(result["run_id"])["disabled", "-"].attempts, 0)
        self.assertEqual(result["rows"], 7)

    def test_interrupt_restores_snapshot_and_only_repeats_unfinished_item(self):
        calls = []

        def interrupt_once(snapshot):
            actions = registry(snapshot)
            original = actions["douyin.comments"]

            def probe(ctx, **args):
                calls.append(ctx.item_key)
                if len(calls) == 2:
                    raise KeyboardInterrupt
                return original.execute(ctx, **args)

            actions["douyin.comments"] = replace(original, execute=probe)
            return actions

        first = execute(self.root, snapshot=self.snapshot, build_actions=interrupt_once)
        self.assertEqual(first["status"], "interrupted")
        self.snapshot["fixture"].clear()
        self.snapshot["flow"]["steps"].clear()
        second = execute(self.root, run_id=first["run_id"], build_actions=interrupt_once)
        self.assertEqual(calls, ["dy-01", "dy-03", "dy-03"])
        self.assertEqual((second["status"], second["rows"]), ("completed", 7))

    def test_interrupt_during_recovery_preserves_first_failure(self):
        attempts = []

        def interrupted(snapshot):
            def probe(ctx, **args):
                attempts.append(ctx.attempt)
                if len(attempts) == 2:
                    raise KeyboardInterrupt
                raise TimeoutError

            return {**registry(snapshot), "douyin.browse": Action(probe, "items")}

        first = execute(self.root, snapshot=self.snapshot, build_actions=interrupted)
        self.assertEqual(first["status"], "interrupted")
        result = execute(self.root, run_id=first["run_id"], build_actions=interrupted)
        self.assertEqual(attempts, [1, 2, 2])
        self.assertEqual(result["status"], "partial")
        self.assertEqual(result["rows"], 4)

    def test_unknown_run_returns_nonzero_without_creating_a_task(self):
        self.assertEqual(self.cli(1, "resume", "absent"), {"status": "failed", "error": "LookupError"})
