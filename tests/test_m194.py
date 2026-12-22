from test_m191 import OfflineCase

from phoneflow.assistant.api import execute
from phoneflow.assistant.records import StaleRevision


class TaskCase(OfflineCase):
    def make(self, **options):
        if "run_id" not in options:
            options["run_id"] = self.run_fixture(posts=5)
        self.task = execute(self.work, "create", {"goal": "找值得关注的意见", "limit": 2, **options})

    def read(self, op="next", **options):
        return execute(self.work, op, dict(id=self.task["id"], **options))

    def submit(self, op, items):
        self.task = execute(
            self.work, op, {"id": self.task["id"], "revision": self.task["revision"], "items": items}
        )

    def choose(self):
        self.submit(
            "decide",
            [
                {"number": i + 1, "choice": "candidate", "priority": i, "reason": "理由"}
                for i in range(self.task["total"])
            ],
        )


class Discovery(TaskCase):
    def test_later_batch_beats_first_and_preserves_reason(self):
        self.make()
        self.submit(
            "decide",
            [{"number": i, "choice": "candidate", "reason": "先记录", "priority": 50} for i in range(1, 6)],
        )
        self.assertEqual(self.task["phase"], "discover")
        self.assertEqual([x["number"] for x in self.read()["items"]], [6, 7])
        self.submit(
            "decide",
            [
                {"number": 6, "choice": "skip", "reason": "无关"},
                {"number": 7, "choice": "candidate", "reason": "最后一条更具体", "priority": 94},
            ],
        )
        self.assertEqual(self.task["phase"], "done")
        self.assertEqual(self.task["counts"], {"chosen": 2, "skip": 1, "reserve": 4})
        rows = self.read("items", state="chosen")["items"]
        self.assertEqual([row["number"] for row in rows], [1, 7])
        self.assertIn("更具体", rows[1]["reason"])
        self.assertFalse(self.read()["items"])

    def test_invalid_item_isolated_and_old_batch_rejected(self):
        self.make()
        valid = {"number": 1, "choice": "candidate", "reason": "相关"}
        self.submit(
            "decide",
            [{"number": 3, "choice": "run"}, valid, {**valid, "number": 2, "action": "send"}, valid, None],
        )
        self.assertEqual(self.task["rejected"], [0, 2, 3, 4])
        self.assertEqual(self.task["counts"]["new"], 6)
        self.assertEqual(self.task["status"], "partial")
        with self.assertRaises(StaleRevision):
            execute(self.work, "decide", {"id": self.task["id"], "revision": 1, "items": [valid]})
        self.assertEqual(self.read()["items"][0]["number"], 2)

    def test_no_quota_filling_and_generic_content(self):
        self.make(kind="post", criteria="Compare transit accessibility", policy="draft")
        self.assertTrue(self.read()["items"][0]["content"]["title"])
        self.submit(
            "decide",
            [{"number": i + 1, "choice": "skip", "reason": "not relevant"} for i in range(self.task["total"])],
        )
        self.assertEqual(self.task["phase"], "done")
        self.assertEqual(self.task["counts"], {"skip": self.task["total"]})

    def test_held_item_does_not_block(self):
        self.make()
        self.submit(
            "decide",
            [
                {"number": i + 1, "choice": "hold" if not i else "skip", "reason": "缺少背景"}
                for i in range(self.task["total"])
            ],
        )
        self.assertEqual(self.task["phase"], "review")
        self.assertEqual(self.read("items", state="hold")["items"][0]["question"], "缺少背景")
