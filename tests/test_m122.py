"""Bounded continuation from the last observation, with no platform access."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from openpyxl import load_workbook

from phoneflow import archive, entry, offline, repair, retention, tasks
from phoneflow.storage import open_store


class ContinuationTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        data = {p: [{"ref": "same", "title": "demo", "author_ref": p, "likes": 3,
                     "comments": [{"id": "first", "text": "test", "screen": 2}]}]
                for p in ("douyin", "xhs")}
        path = self.root / "demo.json"
        path.write_text(json.dumps(data), encoding="utf8")
        self.source = entry.launch(self.root, fixture=path, batch_plan={
            "keywords": ["demo"], "posts": 4, "comment_screens": 1})
        self.rid = self.source["run_id"]

    def test_walk_remaining_targets_and_preserve_files(self):
        before = Path(self.source["path"]).read_bytes()
        with patch("phoneflow.offline.review", wraps=offline.review) as read:
            first = repair.start(self.root, self.rid, limit=1)
            second = repair.start(self.root, first["run_id"], limit=1)
            third = repair.start(self.root, second["run_id"], limit=1)
            self.assertCountEqual([c.kwargs["platform"] for c in read.call_args_list], ["douyin", "xhs"])
        self.assertEqual([r["gaps"] for r in (self.source, first, second, third)], [2, 1, 0, 0])
        self.assertEqual((second["source_run_id"], second["previous_run_id"]), (self.rid, first["run_id"]))
        self.assertEqual((second["round"], second["initial_comments"], second["added"],
                          second["cumulative_added"], second["comments"]), (2, 0, 1, 2, 2))
        self.assertEqual((third["attempted"], third["added"], third["remaining_targets"]), (0, 0, 0))
        self.assertEqual(third["run_id"], second["run_id"])
        self.assertEqual((third["round"], third["previous_run_id"], third["cumulative_added"]),
                         (2, first["run_id"], 2))
        self.assertEqual(Path(self.source["path"]).read_bytes(), before)
        self.assertEqual(tasks.stats(self.root, second["run_id"])["device_calls"], 0)
        self.assertEqual(archive.export(self.root, self.rid)["comments"], 0)
        self.assertEqual(repair.start(self.root, self.rid, limit=1)["comments"], 1)

    def test_reexport_preserves_saved_round_in_archive_json_and_workbook(self):
        first = repair.start(self.root, self.rid, limit=1)
        last = repair.start(self.root, first["run_id"], limit=1)
        rid = last["run_id"]
        root = Path(retention.copy_run(self.root, rid)["path"])
        with patch("phoneflow.offline.execute") as invoke:
            again = repair.start(root, rid)
            rebuilt = archive.export(root, rid)
            invoke.assert_not_called()
        self.assertEqual((again["attempted"], again["added"]), (0, 0))
        self.assertEqual((rebuilt["attempted"], rebuilt["added"]), (1, 1))
        for result in (again, rebuilt):
            self.assertEqual((result["round"], result["cumulative_added"]), (2, 2))
            self.assertEqual(Path(result["gap_path"]).read_bytes(), Path(last["gap_path"]).read_bytes())
            book = load_workbook(result["path"], read_only=True)
            try:
                rows = book["补采记录"].iter_rows(min_row=5, values_only=True)
                self.assertCountEqual([(r[3], r[6]) for r in rows], [(0, 1), (1, 2)])
            finally:
                book.close()

    def test_zero_budget_does_not_consume_a_round_or_target(self):
        source = repair.start(self.root, self.rid, limit=0)
        first = repair.start(self.root, self.rid, limit=1)
        paused = repair.start(self.root, first["run_id"], limit=0)
        self.assertEqual((source["round"], source["remaining_targets"]), (0, 2))
        self.assertEqual((paused["round"], paused["remaining_targets"], paused["added"]), (1, 1, 0))
        result = repair.start(self.root, paused["run_id"], limit=1)
        self.assertEqual((result["round"], result["cumulative_added"]), (2, 2))

    def test_only_failed_targets_do_not_restart(self):
        with patch("phoneflow.offline.review", side_effect=TimeoutError) as read:
            first = repair.start(self.root, self.rid)
            read.reset_mock()
            again = repair.start(self.root, first["run_id"])
            read.assert_not_called()
        self.assertEqual((again["round"], again["attempted"], again["decisions"]), (1, 0, {"failed": 2}))

    def test_failed_target_is_accounted_for_without_blocking_next(self):
        with patch("phoneflow.offline.review", side_effect=TimeoutError) as failed:
            first = repair.start(self.root, self.rid, limit=1)
            self.assertEqual(failed.call_count, 2)
        with patch("phoneflow.offline.review", wraps=offline.review) as read:
            second = repair.start(self.root, first["run_id"], limit=1)
            third = repair.start(self.root, second["run_id"], limit=1)
            self.assertEqual(read.call_count, 1)
        self.assertEqual(second["decisions"], {"filled": 1, "failed": 1})
        self.assertEqual((third["gaps"], third["undetermined"], third["remaining_targets"]), (1, 1, 0))

    def test_archive_needs_no_recursive_source(self):
        first = repair.start(self.root, self.rid, limit=1)
        root = Path(retention.copy_run(self.root, first["run_id"])["path"])
        second = repair.start(root, first["run_id"], limit=1)
        with open_store(root) as store:
            base = store.snapshot(second["run_id"])["repair"]["base"]
            self.assertTrue({"detail", "repair", "flat"}.isdisjoint(base))
        final = Path(retention.copy_run(root, second["run_id"])["path"])
        self.assertEqual(archive.export(final, second["run_id"])["comments"], 2)

    def test_exhausted_empty_text_is_not_a_new_target(self):
        first = repair.start(self.root, self.rid, limit=1, screens=1)
        second = repair.start(self.root, first["run_id"], limit=1)
        self.assertEqual(second["decisions"], {"remaining": 1, "filled": 1})
        self.assertEqual((second["remaining_targets"], second["gap_counts"]), (0, {"no_visible_text": 1}))
        self.assertEqual(second["zero_comments"], 0)

    def test_old_follow_up_uses_original_fixture_once(self):
        first = repair.start(self.root, self.rid, limit=1)
        with open_store(self.root) as store, store.db:
            snap = store.snapshot(first["run_id"])
            snap["repair"].pop("round")
            snap["fixture"].pop("xhs")
            store.db.execute("UPDATE runs SET snapshot=? WHERE run_id=?", (json.dumps(snap), first["run_id"]))
        result = repair.start(self.root, first["run_id"], limit=1)
        self.assertEqual((result["comments"], result["round"]), (2, 2))
