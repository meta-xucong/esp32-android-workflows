"""T14. Read-only partitions and the offline action catalogue."""
import json
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from openpyxl import load_workbook

from phoneflow import archive, batch, entry, live, local, offline, runtime, tasks
from phoneflow.__main__ import dispatch, parse_args
from phoneflow.device.commands import Control
from phoneflow.storage import open_store


class BatchTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.plan = json.loads((entry.EXAMPLES / "batch.json").read_text(encoding="utf-8"))
        self.fixture = json.loads((entry.EXAMPLES / "fixtures/review.json").read_text(encoding="utf-8"))

    def cli(self, *args):
        return dispatch(parse_args([*args, "--work-dir", str(self.root)]))

    def test_catalogue_and_all_presets_run_offline(self):
        catalog = json.loads((entry.EXAMPLES.parent / "contracts/actions.json").read_text(encoding="utf-8"))
        actions = offline.registry({"fixture": self.fixture})
        self.assertEqual(set(actions), set(catalog["actions"]))
        self.assertEqual(set(actions), set(live.registry(None, {})))
        with patch("phoneflow.live.execute") as phone:
            for name in entry.PRESETS:
                result = entry.launch(self.root, preset=name)
                self.assertEqual(result["status"], "completed", name)
            for source in ("douyin", "xhs"):
                result = actions[source + ".author"].execute(None, target=self.fixture[source][0]["ref"])
                self.assertEqual(result["author"]["author_ref"], self.fixture[source][0]["author_ref"])
            phone.assert_not_called()

    def test_six_parts_one_fault_overlaps_and_reexport(self):
        faults = self.root / "faults.json"
        faults.write_text(json.dumps({"failures": {"p02/xhs.search/-": 2}}), encoding="utf-8")
        result = self.cli("batch", "--plan", str(entry.EXAMPLES / "batch.json"), "--faults", str(faults))
        self.assertEqual(result["status"], "partial", result)
        self.assertEqual([p["id"] for p in result["parts"] if p["status"] != "completed"], ["p02"])
        self.assertEqual((result["posts"], result["comments"]), (5, 5))
        self.assertEqual(result["requested"], {"douyin": 6, "xhs": 9})
        with open_store(self.root) as store:
            _, saved = store.load(result["run_id"])
            data = saved["combined", "-"].output
            self.assertEqual(len(data["topics"]), 6)
            self.assertEqual(sum(len(t["matches"]) for t in data["topics"]), 12)
            self.assertEqual(data["items"][0]["keywords"], self.plan["keywords"])
            self.assertEqual(saved["p02/selected", "-"].attempts, 2)
            self.assertEqual(store.db.execute("SELECT count(*) FROM dispatches").fetchone()[0], 0)
        again = archive.export(self.root, result["run_id"])
        for outcome in (result, again):
            book = load_workbook(outcome["path"])
            try:
                self.assertEqual(book["关键词命中"].max_row, 17)
                self.assertEqual(book["评论原文"].max_row, 9)
                self.assertEqual(book["作品明细"].max_row, 9)
            finally:
                book.close()

    def test_local_stop_one_running_and_one_queued_then_selective_resume(self):
        entered = threading.Event()
        reads = []
        def registry(snapshot):
            actions = offline.registry(snapshot)
            old = actions["douyin.review"]
            def read(ctx, **args):
                reads.append((ctx.step_id, ctx.item_key))
                if len(reads) == 2:
                    entered.set()
                    ctx.control.pause(6)
                return old.execute(ctx, **args)
            actions["douyin.review"] = replace(old, execute=read)
            return actions

        snapshot = {**batch.prepare(self.plan, entry.EXAMPLES), "fixture": self.fixture}
        with ThreadPoolExecutor(1) as pool:
            job = pool.submit(runtime.execute, self.root, snapshot=snapshot, build_actions=registry)
            self.assertTrue(entered.wait(3))
            current = tasks.status(self.root, active=True)["active"][0]
            self.assertEqual(current["parts"][0]["status"], "running")
            rid = current["run_id"]
            for pid in ("p04", "p01"):
                self.assertEqual(self.cli("stop", rid, "--part", pid)["status"], "stop_requested")
            result = job.result(timeout=5)
        self.assertEqual([p["id"] for p in result["parts"] if p["status"] == "interrupted"], ["p01", "p04"])
        self.assertEqual(result["status"], "partial")
        before = len(reads)
        just_one = runtime.execute(self.root, run_id=rid, build_actions=registry, part="p01")
        self.assertEqual(len(reads), before + 1)
        self.assertEqual(reads[-1], reads[1])
        self.assertEqual(just_one["parts"][3]["status"], "interrupted")
        final = self.cli("resume", rid, "--part", "p04")
        self.assertEqual(final["status"], "completed")
        self.assertEqual(len(final["parts"]), 6)
        self.assertEqual(final["comments"], 5)
        self.assertEqual(self.cli("stop", rid, "--part", "p01")["status"], "not_running")

    def test_time_budget_yields_partial_work_and_resume(self):
        def registry(snapshot):
            actions = offline.registry(snapshot)
            actions["douyin.search"] = replace(actions["douyin.search"], execute=lambda ctx, **k: ctx.control.pause(4))
            return actions
        snapshot = {**batch.prepare(self.plan, entry.EXAMPLES), "fixture": self.fixture}
        result = runtime.execute(self.root, snapshot=snapshot, build_actions=registry, control=Control(run_timeout=.08))
        self.assertEqual((result["status"], result["reason"]), ("interrupted", "BudgetExpired"))
        self.assertEqual(result["parts"][0]["status"], "interrupted")
        self.assertEqual(self.cli("resume", result["run_id"])["status"], "completed")

    def test_single_source_and_untrusted_keyword(self):
        out = self.cli("batch", "--keyword", "$item.ref", "--keyword", "城市", "--platform", "xhs", "--posts", "1")
        self.assertEqual((len(out["parts"]), out["posts"]), (2, 1))
        with open_store(self.root) as store:
            _, results = store.load(out["run_id"])
            self.assertEqual(results["combined", "-"].output["topics"][0]["keyword"], "$item.ref")
        with self.assertRaises(PermissionError):
            entry.launch(self.root, batch_plan=self.plan, permit=object())
        with self.assertRaises(ValueError):
            self.cli("batch", "--keyword", "temp", "--screens", "0")

    def test_whole_batch_stop_releases_and_resume_uses_existing_snapshot(self):
        entered = threading.Event()
        def registry(snapshot):
            actions = offline.registry(snapshot)
            def wait(ctx, **kwargs):
                entered.set()
                ctx.control.pause(6)
            actions["xhs.search"] = replace(actions["xhs.search"], execute=wait)
            return actions
        snapshot = {**batch.prepare(self.plan, entry.EXAMPLES), "fixture": self.fixture}
        with ThreadPoolExecutor(1) as pool:
            job = pool.submit(runtime.execute, self.root, snapshot=snapshot, build_actions=registry)
            self.assertTrue(entered.wait(3))
            rid = tasks.status(self.root)["run_id"]
            self.assertEqual(tasks.stop(self.root, rid)["status"], "stop_requested")
            stopped = job.result(timeout=4)
        self.assertEqual(stopped["status"], "interrupted")
        self.assertEqual(stopped["parts"][0]["status"], "completed")
        self.assertEqual(stopped["parts"][1]["status"], "interrupted")
        self.assertEqual(archive.export(self.root, rid)["comments"], 3)
        self.assertFalse(tasks.status(self.root, active=True)["active"])
        with patch("phoneflow.batch.prepare", side_effect=AssertionError):
            self.assertEqual(self.cli("resume", rid)["comments"], 5)

    def test_multiple_keywords_preserve_first_record_and_all_origins(self):
        def group(word):
            return {"platform": "xhs", "items": [{"ref": "one", "keyword": word}],
                    "notes": [{"ref": "one", "comments": [{"id": "c", "text": "body"}]}]}
        data = local.research(None, groups=[group("first"), group("next")])
        self.assertEqual(len(data["items"]), 1)
        self.assertEqual(len(data["rows"]), 1)
        self.assertEqual(data["items"][0]["keywords"], ["first", "next"])

    def test_bad_source_items_stay_isolated_in_batch_and_archive(self):
        def registry(snapshot):
            actions = offline.registry(snapshot)
            def selected(ctx, **kwargs):
                items = [None, {"ref": []}, {"ref": 8, "title": "fixture"}]
                return {"items": items, "visits": items}
            actions["xhs.search"] = replace(actions["xhs.search"], execute=selected)
            return actions
        self.fixture["xhs"] = [{"ref": 8, "comments": [{"id": "a", "text": "demo"}]}]
        spec = batch.prepare({"keywords": ["demo"], "platforms": ["xhs"]}, entry.EXAMPLES)
        result = runtime.execute(self.root, snapshot={**spec, "fixture": self.fixture}, build_actions=registry)
        self.assertEqual(result["errors"], {"missing_ref": 2})
        self.assertEqual((result["status"], result["posts"], result["comments"]), ("partial", 1, 1))
        self.assertEqual(archive.export(self.root, result["run_id"])["comments"], 1)
