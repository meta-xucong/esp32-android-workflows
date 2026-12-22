from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

from test_m194 import TaskCase

from phoneflow import replies
from phoneflow.assistant import api, records
from phoneflow.storage import open_store


class Recovery(TaskCase):
    def control(self, op, **options):
        self.task = api.execute(
            self.work, op, dict(id=self.task["id"], revision=self.task["revision"], **options)
        )

    def test_pause_restart_cancel_and_late_decision(self):
        self.make()
        self.submit("decide", [{"number": 2, "choice": "skip", "reason": "无关"}])
        self.control("pause")
        self.assertFalse(self.read()["items"])
        with self.assertRaises(records.StaleRevision):
            self.choose()
        self.control("resume")
        self.assertEqual(len(self.read()["items"]), 6)
        self.assertNotIn(2, [row["number"] for row in self.read()["items"]])
        self.control("cancel")
        with self.assertRaises(records.StaleRevision):
            self.control("resume")
        self.assertEqual(self.task["counts"]["skip"], 1)
        self.assertNotIn("无关", str(self.read("events")))
        self.assertEqual(len(self.read("events")["events"]), 5)

    def test_one_writer_per_revision(self):
        self.make()
        args = {
            "id": self.task["id"],
            "revision": 1,
            "items": [{"number": 1, "choice": "skip", "reason": "无关"}],
        }

        def write(_):
            try:
                return api.execute(self.work, "decide", args)["changed"]
            except records.StaleRevision:
                return 0

        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(sum(pool.map(write, range(2))), 1)

    def test_clarify_only_one_and_history_across_runs(self):
        self.make(policy="draft")
        self.choose()
        self.submit("draft", [{"number": 6, "text": "待修改"}, {"number": 7, "fact": "需要时间"}])
        self.control("review", number=6, choice="keep", text="保存修订")
        self.control("review", number=7, choice="clarify", text="九点")
        self.assertEqual(len(self.read()["items"]), 1)
        self.assertIn("九点", self.read()["items"][0]["question"])
        self.submit("draft", [{"number": 7, "text": "九点开始"}])
        self.control("review", number=7, choice="dismiss")
        self.assertEqual(self.read("items", state="kept")["items"][0]["draft"], "保存修订")
        self.assertEqual(self.task["phase"], "done")
        self.make(only_new=True)
        self.assertEqual(self.task["counts"], {"new": 5, "seen": 2})
        with open_store(self.work) as store:
            self.assertEqual(store.db.execute("SELECT count(*) FROM dispatches").fetchone()[0], 0)

    def test_existing_m7_unknown_cannot_become_another_draft(self):
        rid = self.run_fixture(posts=5)
        ask = {
            "v": 1,
            "event": "reply.requested",
            "request_id": "local",
            "platform": "xhs",
            "account_ref": "main",
            "target_ref": "xhs-01",
            "comment_ref": "c1",
            "context": "fixture",
        }
        replies.request(self.work, rid, ask)
        with open_store(self.work) as store, store.db:
            store.db.execute("UPDATE reply_events SET status='unknown'")
        with patch("phoneflow.replies.ready", side_effect=AssertionError):
            self.make(run_id=rid, policy="draft")
            self.assertEqual(self.task["counts"]["protected"], 1)
            self.assertEqual(len(self.read()["items"]), 6)

    def test_original_budget_applies_after_clarification(self):
        self.make(limit=1)
        self.submit(
            "decide",
            [{"number": i, "choice": "hold" if i == 1 else "candidate", "reason": "原因"} for i in range(1, 8)],
        )
        self.control("review", number=1, choice="clarify", text="请看原文")
        self.submit("decide", [{"number": 1, "choice": "candidate", "reason": "符合"}])
        self.assertEqual(self.task["counts"]["chosen"], 1)

    def test_clarifying_one_item_keeps_other_drafts_actionable(self):
        self.make(policy="draft")
        self.choose()
        self.submit("draft", [{"number": 6, "question": "哪里？"}, {"number": 7, "text": "剩余草稿"}])
        self.control("review", number=6, choice="clarify", text="桥下")
        self.control("review", number=7, choice="keep")
        self.assertEqual(self.task["phase"], "draft")
        self.assertEqual(self.task["counts"], {"kept": 1, "selected": 1, "reserve": 5})
