"""The 'last search' shortcut must not guess a device, expose a chat or wake a phone."""

import json
import sqlite3
from contextlib import closing
from datetime import datetime, timedelta
from unittest import TestCase
from unittest.mock import patch

from test_m197 import isolated

from phoneflow import entry
from phoneflow.assistant import api
from phoneflow.console.assistant import panel


class LastSearch(TestCase):
    def setUp(self):
        self.server, self.work, self.fixture = self.enterContext(isolated())
        self.db = self.work / ".local/runs.sqlite3"
        self.jobs = self.work / ".local/assistant.sqlite3"

    def update(self, statement, params):
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute(statement, params)

    def find(self, **filters):
        return api.execute(self.work, "reports", filters)

    def create(self, **options):
        return api.execute(self.work, "create", {"recent": {}, "goal": "找出三条提问", **options})

    def test_empty_library_does_not_create_files_or_an_empty_task(self):
        # The fixture desktop initializes a store at its own root. Use a truly fresh directory here.
        self.work = self.work / "empty"
        self.work.mkdir()
        before = set(self.work.rglob("*"))
        result = self.create(recent={"keyword": "城市骑行"})
        self.assertEqual(result["match"], "none")
        self.assertFalse(result["created"])
        self.assertIn("没找到", result["message"])
        self.assertEqual(set(self.work.rglob("*")), before)

    def test_spacing_case_and_full_width_have_the_same_meaning(self):
        self.fixture("xhs_feedback", keyword="AI培训")
        rid = self.fixture("xhs_feedback", keyword="AI 培训")
        self.fixture("xhs_feedback", keyword="AI培训机构")
        self.fixture("xhs_feedback", keyword="A_培训")
        found = self.find(keyword=" ａＩ　培训 ", size=1)
        self.assertTrue(found["more"])
        self.assertEqual(found["match"], "latest")
        self.assertEqual(found["reports"][0]["run_id"], rid)
        self.assertFalse(self.find(keyword="A%培训")["reports"])
        self.assertFalse(self.jobs.exists())
        job = self.create(recent={"keyword": "ai培训"})
        self.assertTrue(job["created"])
        self.assertEqual(job["run_id"], rid)
        self.assertEqual(job["phase"], "empty")
        self.assertEqual(job["keyword"], "AI 培训")
        self.assertFalse(job["can_publish"])

    def test_newer_single_post_mock_private_and_unfinished_results_are_not_searches(self):
        public = self.fixture("xhs_feedback", posts=2)
        for state in ("failed", "running", "interrupted"):
            self.update("UPDATE runs SET status=? WHERE run_id=?", (state, self.fixture("xhs_feedback")))
        self.update("UPDATE runs SET workflow='recollect_post' WHERE run_id=?", (self.fixture("xhs_feedback"),))
        self.update("UPDATE runs SET snapshot=json_set(snapshot,'$.permit_digest','test') WHERE run_id=?",
                    (self.fixture("xhs_feedback"),))
        self.fixture("wechat_recent", kind="group", target="项目讨论组", keyword="保密事项")
        entry.launch(self.work, preset="xhs_feedback")
        with patch("phoneflow.archive.snapshot", side_effect=AssertionError("metadata only")):
            found = self.find()
        self.assertEqual([r["run_id"] for r in found["reports"]], [public])
        for value in ("fixture-only", "项目讨论组", "保密事项", "outputs", ".xlsx", "binding", "commenter"):
            self.assertNotIn(value, str(found))

    def test_platform_scope_carries_through_to_real_adapter_and_panel(self):
        rid = self.fixture("cross_platform_review", posts=5)
        full = self.find()["reports"][0]
        selected = self.find(platform="xhs")["reports"][0]
        other = self.find(platform="douyin")["reports"][0]
        self.assertEqual(selected["platforms"], ["xhs"])
        self.assertIn("小红书", selected["label"])
        self.assertNotIn("抖音", selected["label"])
        for key in ("comments", "posts"):
            self.assertGreater(selected[key], 0)
            self.assertEqual(full[key], selected[key] + other[key])
        job = self.create(platform="xhs")
        self.assertEqual(job["run_id"], rid)
        self.assertEqual(job["platforms"], {"xhs": selected["comments"]})
        info = panel(self.server.local, {"id": job["id"]})
        self.assertEqual(info["keyword"], "城市骑行")
        self.assertEqual(info["searched_at"], full["created_at"])
        self.assertTrue(all(s["platform"] == "xhs" for s in info["items"]))

    def test_device_conflict_is_visible_even_behind_multiple_repeats(self):
        first = self.fixture("xhs_feedback")
        self.update("UPDATE runs SET device='另一台手机' WHERE run_id=?", (first,))
        for _ in range(3):
            latest = self.fixture("xhs_feedback")
        self.assertEqual(self.find(size=1)["match"], "choose")
        result = self.create()
        self.assertFalse(result["created"])
        self.assertEqual([r["run_id"] for r in result["reports"][:2]], [latest, first])
        self.assertFalse(self.jobs.exists())
        self.assertEqual(self.create(recent={"device": "另一台手机"})["run_id"], first)

    def test_same_name_but_different_device_or_account_does_not_auto_select(self):
        self.fixture("xhs_feedback")
        rid = self.fixture("xhs_feedback")
        for path in ("$.binding", "$.source_profiles"):
            with closing(sqlite3.connect(self.db)) as db, db:
                raw = db.execute("SELECT snapshot FROM runs WHERE run_id=?", (rid,)).fetchone()[0]
                db.execute("UPDATE runs SET snapshot=json_set(snapshot,?,json(?)) WHERE run_id=?",
                           (path, json.dumps({"xhs": "hidden-account"}), rid))
            result = self.create()
            self.assertEqual(result["match"], "choose")
            self.assertNotIn("hidden-account", str(result))
            self.update("UPDATE runs SET snapshot=? WHERE run_id=?", (raw, rid))
        self.assertFalse(self.jobs.exists())

    def test_recent_report_uses_creation_order_after_clock_rollback(self):
        first=self.fixture("xhs_feedback")
        latest=self.fixture("xhs_feedback")
        self.update("UPDATE runs SET created_at=? WHERE run_id=?", ("2026-12-26T08:00:00+00:00",first))
        self.update("UPDATE runs SET created_at=? WHERE run_id=?", ("2026-12-26T07:59:00+00:00",latest))
        result=self.find()
        self.assertEqual(result["match"],"latest")
        self.assertEqual(result["reports"][0]["run_id"],latest)
        self.assertEqual(self.create()["run_id"],latest)

    def test_calendar_day_in_local_time_partial_and_missing_counts(self):
        rid = self.fixture("xhs_feedback")
        when = datetime.now().astimezone() - timedelta(days=1)
        self.update("UPDATE runs SET created_at=?,status='partial' WHERE run_id=?", (when.isoformat(), rid))
        self.update("UPDATE run_control SET summary=? WHERE run_id=?", ('{"rows": 123}', rid))
        self.fixture("xhs_feedback")
        result = self.find(day=when.date().isoformat())["reports"]
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["run_id"], rid)
        self.assertIsNone(result[0]["comments"])
        self.assertNotIn("0 条评论", result[0]["label"])
        self.assertIn("只保存了一部分", result[0]["label"])
        self.assertEqual(self.create(recent={"day": when.date().isoformat()})["source_status"], "partial")

    def test_no_chat_or_publish_permissions_via_shortcut(self):
        for args in ({"private": True}, {"kind": "message"}, {"platform": "wechat"},
                     {"run_id": "other"}, {"recent": {"publish": True}}):
            with self.subTest(args=args), self.assertRaises(ValueError):
                self.create(**args)
        for args in ({"size": 21}, {"size": False}, {"keyword": ""}, {"day": "bad"}, {"after": "x"}):
            with self.subTest(args=args), self.assertRaises(ValueError):
                self.find(**args)
