"""Targeted read-only follow-up and import into a copy of the original report."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from phoneflow import archive, entry, tasks
from phoneflow.__main__ import dispatch, parse_args
from phoneflow.runtime import DeviceMismatch
from phoneflow.storage import open_store


class RecollectTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.fixture = self.root / "source.json"
        self.fixture.write_text(json.dumps({
            p: [{"ref": "shared", "likes": 2, "title": "topic", "author_ref": p,
                 "comments": [{"text": p + " page one", "id": "a"},
                              {"text": p + " page two", "id": "b", "screen": 2}]},
                {"ref": "other", "likes": 8, "title": "topic", "author_ref": p,
                 "comments": [{"text": "another post", "id": "a"}]}]
            for p in ("xhs", "douyin")}), encoding="utf-8")
        self.before = self.cli("batch", "--keyword", "topic", "--posts", "2",
                               "--comment-screens", "1", "--fixture", str(self.fixture))
        self.rid = self.before["run_id"]

    def cli(self, *args):
        return dispatch(parse_args([*args, "--work-dir", str(self.root)]))

    def test_only_one_addressed_post_second_page_and_idempotent_export(self):
        source = Path(self.before["path"]).read_bytes()
        self.assertEqual(self.before["comments"], 4)
        self.fixture.unlink()
        for platform in ("xhs", "douyin"):
            with self.subTest(platform=platform), patch("phoneflow.live.execute") as phone:
                result = self.cli("recollect", self.rid, "--platform", platform, "--ref", "shared")
                phone.assert_not_called()
                self.assertNotEqual(result["run_id"], self.rid)
                self.assertEqual((result["posts"], result["comments"]), (1, 2))
                post, = json.loads(Path(result["path"]).read_text(encoding="utf-8"))
                self.assertEqual((post["platform"], post["ref"]), (platform, "shared"))
                self.assertEqual(post["comments"][-1]["text"], platform + " page two")
                with open_store(self.root) as store:
                    snapshot, saved = store.load(result["run_id"])
                    self.assertEqual(snapshot["source_run_id"], self.rid)
                    self.assertEqual(set(saved), {("observed", "shared"), ("delta", "-")})
                merged = self.cli("export", self.rid, "--supplement", result["path"],
                                  "--supplement", result["path"])
                self.assertEqual((merged["added"], merged["comments"]), (1, 5))
                self.assertEqual(archive.export(self.root, result["run_id"])["comments"], 2)
                self.assertEqual(self.cli("resume", result["run_id"]), result)
        self.assertEqual(Path(self.before["path"]).read_bytes(), source)
        self.assertEqual(tasks.status(self.root, self.rid)["comments"], 4)

    def test_no_fallback_to_another_reference_alias_or_mode(self):
        with patch("phoneflow.live.execute") as phone, patch("phoneflow.offline.execute") as simulated:
            with self.assertRaises(DeviceMismatch):
                entry.recollect(self.root, self.rid, "xhs", "shared", device="lab")
            with self.assertRaises(LookupError):
                entry.recollect(self.root, self.rid, "xhs", "not-found")
            with self.assertRaises(ValueError):
                entry.recollect(self.root, self.rid, "wechat", "shared")
            with self.assertRaises(ValueError):
                entry.recollect(self.root, self.rid, "xhs", "shared", screens=0)
            with self.assertRaises(ValueError):
                self.cli("recollect", self.rid, "--platform", "xhs", "--ref", "shared", "--search-screens", "0")
            phone.assert_not_called()
            simulated.assert_not_called()
        self.assertEqual(len(archive.history(self.root)["runs"]), 1)

    def test_new_empty_read_replaces_not_read_with_a_more_precise_reason(self):
        source = {"xhs": [{"ref": "sample", "title": "topic", "likes": 1, "author_ref": "author",
                           "comments_total": 10, "comments": []}]}
        self.fixture.write_text(json.dumps(source), encoding="utf-8")
        faults = self.root / "faults.json"
        faults.write_text(json.dumps({"failures": {"xhs.review/sample": 2}}), encoding="utf-8")
        result = entry.launch(self.root, preset="xhs_note_review", params={"keyword": "topic"},
                              fixture=self.fixture, faults=faults)
        self.assertEqual(result["gap_counts"], {"not_read": 1})
        source_id = result["run_id"]
        follow = entry.recollect(self.root, source_id, "xhs", "sample")
        merged = self.cli("export", source_id, "--supplement", follow["path"])
        self.assertEqual(merged["gap_counts"], {"no_visible_text": 1})
        self.assertEqual(merged["added"], 0)
        self.assertEqual(archive.export(self.root, source_id)["gap_counts"], {"not_read": 1})

    def test_relocate_only_from_search_metadata_never_from_cached_comments(self):
        with open_store(self.root) as store:
            original = store.create({"mode": "adb", "device": "demo",
                                     "flow": {"name": "test", "steps": []}})
        post = {"platform": "douyin", "ref": "shared", "title": "$item.ref", "comments": [{"text": "old"}]}
        with patch("phoneflow.archive.snapshot", return_value={"data": {"items": [post]}}), \
                patch("phoneflow.live.execute") as phone:
            with self.assertRaises(DeviceMismatch):
                entry.recollect(self.root, original, "douyin", "shared", device="different")
            with self.assertRaises(LookupError):
                entry.recollect(self.root, original, "douyin", "shared", device="demo")
            phone.assert_not_called()
            post.update(keyword="topic", screen=1, search_screens=2)
            entry.recollect(self.root, original, "douyin", "shared", device="demo")
            flow = phone.call_args.kwargs["snapshot"]["flow"]
            self.assertNotIn("comments", flow["params"]["targets"][0])
            self.assertEqual([step["action"] for step in flow["steps"]], ["douyin.review", "report.notes"])
            self.cli("recollect", original, "--platform", "douyin", "--ref", "shared",
                     "--device", "demo", "--search-screens", "6", "--comment-screens", "5")
            params = phone.call_args.kwargs["snapshot"]["flow"]["params"]
            self.assertEqual(params["targets"][0], {**flow["params"]["targets"][0], "recovery_screens": 6})
            self.assertEqual(params["screens"], 5)
            self.assertNotIn("recovery_screens", post)
