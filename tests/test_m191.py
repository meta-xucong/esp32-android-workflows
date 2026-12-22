"""No live device or service. The observations are local public fixtures and a fictional chat."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from phoneflow import entry
from phoneflow.assistant import sources


class OfflineCase(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.work = Path(folder.name)
        self.addCleanup(folder.cleanup)
        self.enterContext(
            patch("phoneflow.device.commands.Process.run", side_effect=AssertionError("No device"))
        )

    def run_fixture(self, preset="cross_platform_review", **params):
        return entry.launch(self.work, preset=preset, params=params)["run_id"]


class Sources(OfflineCase):
    def test_unidentified_equal_comments_are_separate_and_only_stable_within_one_report(self):
        src = sources.describe(self.work, self.run_fixture(posts=5))
        row = {"platform": "xhs", "post_ref": "same", "text": "我也遇到了"}
        data = {"rows": [{**row, "platform": "douyin"}, row, row, {**row, "id": 0}, {**row, "id": 0}]}
        with patch.object(sources.archive, "snapshot", return_value={"data": data}):
            all_rows = dict(sources.observations(self.work, src, "comment"))
            filtered = dict(sources.observations(self.work, src, "comment", platform="xhs"))
            other = dict(sources.observations(self.work, {**src, "run_id": "other"}, "comment", platform="xhs"))
        self.assertEqual(len(all_rows), 4)
        self.assertEqual(len(filtered), 3)
        self.assertTrue(filtered.keys() <= all_rows.keys())
        self.assertEqual(len(filtered.keys() & other.keys()), 1)

    def test_profile_scope_changes_only_that_platform(self):
        src = sources.describe(self.work, self.run_fixture(posts=5))
        first = dict(sources.observations(self.work, src, "comment"))
        other = dict(sources.observations(self.work, {**src, "profiles": {"xhs": "alternate"}}, "comment"))
        shared = first.keys() & other.keys()
        self.assertTrue(shared)
        self.assertEqual({first[k]["platform"] for k in shared}, {"douyin"})

    def test_all_actions_and_safe_preset_graph(self):
        catalog = sources.capabilities()
        spec = json.loads((entry.EXAMPLES.parent / "contracts/actions.json").read_text(encoding="utf8"))
        self.assertEqual(set(catalog["actions"]), set(spec["actions"]))
        self.assertEqual(set(catalog["presets"]), set(entry.PRESETS))
        for name in ("douyin.interests", "douyin.review", "xhs.review"):
            self.assertIn("comment_limit", catalog["actions"][name]["optional"])
        for flow in catalog["presets"].values():
            for name in flow["steps"]:
                self.assertFalse(catalog["actions"][name]["separate_permission"])
        self.assertTrue(catalog["actions"]["wechat.send"]["separate_permission"])

    def test_archive_scoping_and_repeatability(self):
        src = sources.describe(self.work, self.run_fixture(posts=5))
        rows = dict(sources.observations(self.work, src, "comment"))
        self.assertEqual(len(rows), 7)
        self.assertEqual({r["platform"] for r in rows.values() if r["id"] == "c1"}, {"xhs", "douyin"})
        self.assertEqual(rows, dict(sources.observations(self.work, src, "comment")))
        posts = dict(sources.observations(self.work, src, "post", platform="xhs"))
        self.assertTrue(posts)
        self.assertFalse(posts.keys() & rows.keys())
        self.assertTrue(all(r["platform"] == "xhs" for r in posts.values()))

    def test_threads_keep_their_own_parent(self):
        src = sources.describe(self.work, self.run_fixture("xhs_feedback"))
        rows = dict(sources.observations(self.work, src, "comment"))
        child = next(r for r in rows.values() if r["id"] == "c02")
        self.assertIn("售后等了两周", child["parent"]["text"])

    def test_no_implicit_private_messages(self):
        src = sources.describe(self.work, self.run_fixture("wechat_recent", kind="group", target="项目讨论组"))
        with self.assertRaises(PermissionError):
            list(sources.observations(self.work, src, "message"))
        rows = dict(sources.observations(self.work, src, "message", private=True))
        self.assertTrue(rows)
        self.assertTrue(all(row["text"] and "path" not in row for row in rows.values()))
        wrong = sources.describe(self.work, self.run_fixture("wechat_search", target="项目讨论组"))
        with self.assertRaises(PermissionError):
            list(sources.observations(self.work, wrong, "message", private=True))
