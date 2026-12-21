from unittest.mock import patch

from test_m194 import TaskCase

from phoneflow.assistant import records


class Drafts(TaskCase):
    def test_separate_facts_and_free_text(self):
        self.make(policy="draft", limit=4, instruction="请用问句")
        self.choose()
        batch = self.read()
        self.assertEqual(batch["phase"], "draft")
        self.assertEqual(batch["knowledge"], "unavailable")
        self.assertEqual(batch["settings"]["instruction"], "请用问句")
        self.assertEqual([r["number"] for r in batch["items"]], [4, 5, 6, 7])
        with (
            patch("phoneflow.entry.launch", side_effect=AssertionError),
            patch("phoneflow.replies.ready", side_effect=AssertionError),
        ):
            self.submit(
                "draft",
                [
                    {"number": 4, "text": "是在哪一段？"},
                    {"number": 5, "fact": "价格多少？"},
                    {"number": 6, "question": "需要跟进吗？"},
                    {"number": 7, "skip": "已解决"},
                ],
            )
        self.assertEqual(self.task["counts"], {"reserve": 3, "drafted": 1, "hold": 2, "declined": 1})
        self.assertEqual(self.task["phase"], "review")
        self.assertNotIn("是在哪", str(self.task))
        self.assertIn("缺少已确认", self.read("items", state="hold")["items"][0]["question"])
        self.assertEqual(self.read("items", state="drafted")["items"][0]["draft"], "是在哪一段？")

    def test_cannot_redirect_draft_or_claim_approval(self):
        self.make(policy="draft")
        self.choose()
        bad = [
            {"number": 6, "text": "yes", key: "other"}
            for key in ("target", "action", "permit", "fact", "account")
        ]
        self.submit("draft", bad + [{"number": 1, "text": "wrong"}, {"number": 7, "text": "$item.ref"}])
        self.assertEqual(self.task["changed"], 1)
        self.assertEqual([r["number"] for r in self.read()["items"]], [6])
        self.submit("draft", [{"number": 6, "text": "独立完成"}])
        with self.assertRaises(records.StaleRevision):
            self.submit("draft", [{"number": 6, "text": "重复提交"}])

    def test_analysis_only_policy_cannot_become_draft(self):
        self.make()
        self.choose()
        with self.assertRaises(records.StaleRevision):
            self.submit("draft", [{"number": 7, "text": "不可转化"}])
