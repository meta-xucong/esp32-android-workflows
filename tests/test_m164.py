"""End-to-end read-only weekly workflows. No device bindings or user data."""
import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from openpyxl import load_workbook

from phoneflow import archive, entry, fleet, offline, tasks, workflows
from phoneflow.device.commands import BudgetExpired, StopRequested
from phoneflow.storage import open_store
from phoneflow.summary import compact


class WeeklyTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.flow = workflows.load(entry.EXAMPLES / "weekly-feedback.yaml")
        self.data = json.loads((entry.EXAMPLES / "fixtures/weekly-feedback.json").read_text("utf8"))

    def launch(self, **params):
        with patch("phoneflow.live.execute", side_effect=AssertionError):
            return entry.launch(self.root, preset="weekly_feedback", params=params)

    def book(self, path):
        wb = load_workbook(path, read_only=True)
        self.addCleanup(wb.close)
        return wb

    def test_only_one_followup_and_report_with_offline_draft(self):
        r = self.launch(draft=1)
        self.assertEqual((r["status"], r["initial_comments"], r["comments"], r["added"]), ("completed", 5, 6, 1))
        self.assertEqual(r["decisions"], {"filled": 1})
        self.assertEqual(r["source_states"], {"xhs": "sampled", "douyin": "sampled"})
        self.assertEqual((r["weekly_state"], r["clue_count"]), ("clues", 3))
        brief = compact(r)
        self.assertNotIn("样例", str(brief))
        self.assertIn("draft_path", brief)
        self.assertIn("weekly_state", tasks.status(self.root, r["run_id"], False, brief=True))
        text = Path(r["draft_path"]).read_text("utf8")
        self.assertIn("3 条负面线索，其中 2 条褒贬并存", text)
        self.assertNotIn("样例车主", text)
        self.assertNotIn("售后太差", text)
        wb = self.book(r["path"])
        self.assertEqual(wb.sheetnames[0], "反馈周报")
        self.assertEqual(len(wb.sheetnames), 8)
        self.assertIn("3 条负面线索", wb["反馈周报"]["A2"].value)
        self.assertEqual(len(list(wb["评论原文"].iter_rows(min_row=5))), 6)
        with open_store(self.root) as store:
            saved = store.outcomes(r["run_id"])
            self.assertEqual([k for step, k in saved if step.endswith("_extra")], ["work-02"])
            self.assertEqual(store.db.execute("SELECT count(*) FROM dispatches").fetchone()[0], 0)
        again = entry.launch(self.root, run_id=r["run_id"])
        self.assertEqual(again["draft_path"], r["draft_path"])
        self.assertEqual(again["path"], r["path"])

    def test_only_negative_sample_does_not_claim_mixed_feedback(self):
        self.data["xhs"][0]["comments"] = [{"id": "c1", "text": "售后太差。"}]
        self.data["douyin"] = []
        self.flow["params"]["draft"] = 1
        result = offline.execute(self.root, snapshot={"flow": self.flow, "fixture": self.data})
        self.assertEqual(result["clue_count"], 1)
        self.assertNotIn("褒贬并存", Path(result["draft_path"]).read_text("utf8"))
        self.assertNotIn("褒贬并存", self.book(result["path"])["反馈周报"]["A2"].value)

    def test_optional_draft_and_local_reexport_do_not_mutate_original(self):
        r = self.launch()
        self.assertNotIn("draft_path", r)
        self.assertFalse(Path(r["path"]).with_name("weekly.txt").exists())
        latest = archive.export(self.root, r["run_id"], fmt="draft")
        self.assertEqual(latest["path"], latest["draft_path"])
        self.assertIn("双平台反馈周报", Path(latest["path"]).read_text("utf8"))
        wb = archive.export(self.root, r["run_id"])
        self.assertNotEqual(wb["path"], r["path"])
        self.assertEqual(self.book(wb["path"]).sheetnames[0], "反馈周报")
        ordinary = entry.launch(self.root, preset="douyin_review")
        self.assertEqual(archive.export(self.root, ordinary["run_id"], fmt="draft")["status"], "failed")

    def test_limit_or_insufficient_seconds_keeps_the_original_gap(self):
        for params in ({"repair_limit": 0}, {"seconds": 30, "reserve_s": 60}):
            r = self.launch(**params)
            self.assertEqual((r["gaps"], r["comments"], r["added"]), (1, 5, 0))
            self.assertEqual(r["decisions"], {"budget": 1})
            self.assertEqual(r["source_states"]["xhs"], "partial")
            if "seconds" in params:
                self.assertEqual(r["time_deferred"], 1)

    def test_no_matches_and_no_text_have_different_conclusions(self):
        for word, state, phrase in (("周末徒步", "coverage", "未命中负面线索"), ("无此主题", "insufficient", "数据不足")):
            r = self.launch(keyword=word, draft=1)
            self.assertEqual(r["weekly_state"], state)
            self.assertEqual(r["clue_count"], 0)
            self.assertIn(phrase, Path(r["draft_path"]).read_text("utf8"))
            self.assertIn(phrase, self.book(r["path"])["反馈周报"]["A2"].value)

    def test_failed_source_does_not_block_other_source_or_reporting(self):
        fault = self.root / "fail.json"
        fault.write_text(json.dumps({"failures": {"xhs.search/-": 2}}), encoding="utf8")
        r = entry.launch(self.root, preset="weekly_feedback", faults=fault, params={"draft": 1})
        self.assertEqual(r["status"], "partial")
        self.assertEqual(r["source_states"], {"xhs": "unavailable", "douyin": "sampled"})
        self.assertIn("小红书来源读取失败", Path(r["draft_path"]).read_text("utf8"))
        self.assertEqual(r["by_platform"], {"xhs": 0, "douyin": 3})
        self.assertEqual(r["posts"], 2)

    def test_resume_reuses_first_source_and_writes_new_versions(self):
        seen = []
        self.flow["params"]["draft"] = 1
        def build(snapshot):
            actions = offline.registry(snapshot)
            for name in ("xhs.search", "douyin.search", "xhs.review", "douyin.review"):
                original = actions[name]
                def run(ctx, _action=original, _name=name, **args):
                    seen.append((_name, ctx.item_key))
                    if _name == "douyin.search" and seen.count((_name, "-")) == 1:
                        raise BudgetExpired
                    return _action.execute(ctx, **args)
                actions[name] = replace(original, execute=run)
            return actions
        first = offline.execute(self.root, snapshot={"flow": self.flow, "fixture": self.data}, build_actions=build)
        self.assertEqual(first["status"], "interrupted")
        self.assertEqual(first["source_states"]["douyin"], "interrupted")
        self.assertIn("采集中断", Path(first["draft_path"]).read_text("utf8"))
        old = Path(first["path"]).read_bytes()
        self.assertEqual(archive.snapshot(self.root, first["run_id"])["data"]["coverage"]["douyin"]["state"],
                         "interrupted")
        second = offline.execute(self.root, run_id=first["run_id"], build_actions=build)
        self.assertEqual(second["status"], "completed")
        self.assertEqual(second["comments"], 6)
        self.assertEqual(seen.count(("xhs.search", "-")), 1)
        self.assertEqual(seen.count(("xhs.review", "work-01")), 1)
        self.assertNotEqual(first["path"], second["path"])
        self.assertEqual(Path(first["path"]).read_bytes(), old)
        self.assertNotEqual(first["draft_path"], second["draft_path"])
        self.assertNotIn("采集中断", Path(second["draft_path"]).read_text("utf8"))

    def test_export_after_manual_stop_at_either_merge_uses_latest_saved_reads(self):
        for at, expected, source in (("douyin.search", 2, "interrupted"), ("data.supplement", 6, "sampled")):
            with self.subTest(at=at):
                def build(snapshot):
                    actions = offline.registry(snapshot)
                    def stop(ctx, **args):
                        raise StopRequested
                    actions[at] = replace(actions[at], execute=stop)
                    return actions
                first = offline.execute(self.root, snapshot={"flow": self.flow, "fixture": self.data},
                                        build_actions=build)
                self.assertEqual(first["status"], "interrupted")
                rid = first["run_id"]
                draft = archive.export(self.root, rid, fmt="draft")
                self.assertEqual(draft["status"], "partial")
                self.assertEqual(draft["comments"], expected)
                self.assertEqual(draft["source_states"]["douyin"], source)
                self.assertIn(f"采到 {expected} 条", Path(draft["path"]).read_text("utf8"))
                excel = archive.export(self.root, rid)
                self.assertIn(f"采到 {expected} 条", self.book(excel["path"])["反馈周报"]["A2"].value)
                self.assertEqual(offline.execute(self.root, run_id=rid)["comments"], 6)

    def test_split_example_routes_three_reports_to_two_mock_devices(self):
        plan = entry.EXAMPLES / "weekly-split.json"
        with patch("phoneflow.live.execute", side_effect=AssertionError):
            r = fleet.run(self.root, plan)
        self.assertEqual(r["status"], "completed")
        with open_store(self.root) as store:
            aliases = [store.snapshot(job["run_id"])["device"] for job in r["jobs"]]
        self.assertEqual(aliases, ["mock/demo-a", "mock/demo-b", "mock/demo-a"])
        self.assertEqual(len({job["run_id"] for job in r["jobs"]}), 3)

    def test_console_keeps_the_two_sources_distinct(self):
        from console_device import fixture_actions, fixture_phone
        app, actions = fixture_phone(self, self.root)
        actions.return_value = fixture_actions("weekly_feedback")
        r = entry.launch(self.root, preset="weekly_feedback", params={"draft":1}, **app.access.binding("test"))
        info = app.detail(r["run_id"])
        self.assertTrue(info["has_draft"])
        self.assertEqual(info["coverage"]["douyin"]["comments"], 3)
        output = app.action("export", {"run_id": r["run_id"], "format": "draft"})
        self.assertEqual(app.file(output["token"]).name, "weekly.txt")
