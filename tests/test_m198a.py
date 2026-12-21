from test_m194 import TaskCase
from phoneflow.assistant.api import execute
from phoneflow.assistant.records import StaleRevision


class Conversation(TaskCase):
    def test_receipt_needs_no_internal_labels_and_no_filler(self):
        job = self.turn(start={"run_id": self.run_fixture(), "goal": "有没有提到空调的？"})
        result = self.send(job, [{"number": i["number"], "choice": "skip", "reason": "没有相关内容"}
                                 for i in job["items"]])
        message = result["overview"]["message"]
        self.assertIn("没有需要继续处理", message)
        self.assertIn("条评论", message)
        for word in (job["run_id"], "revision", "draft", "候选", "已判断"):
            self.assertNotIn(word, message)

    def turn(self, **obj):
        return execute(self.work, "session", obj)

    def send(self, task, rows, **opts):
        return self.turn(reply={"id": task["id"], "revision": task["revision"], "items": rows}, **opts)

    def test_one_goal_through_read_select_draft_and_summary(self):
        job = self.turn(start={"run_id": self.run_fixture(posts=5), "goal": "挑出两个问题写草稿",
                               "policy": "draft", "limit": 2}, size=4)
        self.assertTrue(job["more"])
        while job["action"] == "decide":
            job = self.send(job, [{"number": i["number"], "choice": "candidate", "reason": "有实际建议",
                                   "priority": i["number"]} for i in job["items"]])
        self.assertEqual(job["action"], "draft")
        self.assertEqual([i["number"] for i in job["items"]], [6, 7])
        result = self.send(job, [{"number": 6, "text": "具体是哪段路？"}, {"number": 7, "fact": "有开放时间吗？"}])
        self.assertFalse(result["action"])
        self.assertEqual(result["overview"]["read"], 7)
        self.assertEqual(result["overview"]["waiting"], 1)
        self.assertEqual(result["results"]["drafted"]["items"][0]["draft"], "具体是哪段路？")
        self.assertIn("没有发送", result["overview"]["message"])
        self.assertFalse(result["can_publish"])
        self.assertEqual(self.turn(id=job["id"])["results"], result["results"])

    def test_analysis_only_and_recovery_of_bad_item(self):
        started = self.turn(start={"run_id": self.run_fixture(), "goal": "只列清单"})
        result = self.send(started, [{"number": 1, "choice": "candidate", "reason": "值得看"}, None])
        self.assertEqual(result["rejected"], [1])
        self.assertNotIn(1, [i["number"] for i in result["items"]])
        with self.assertRaises(StaleRevision):
            self.send(started, [{"number": 2, "choice": "skip", "reason": "重复"}])
        done = self.send(result, [{"number": i["number"], "choice": "skip", "reason": "不选"}
                                 for i in result["items"]])
        self.assertIsNone(done["action"])
        self.assertEqual(set(done["results"]), {"chosen"})

    def test_empty_choice_pause_and_private(self):
        self.assertEqual(self.turn(start={"recent": {}, "goal": "用上次搜的"})["match"], "none")
        job = self.turn(start={"run_id": self.run_fixture(), "goal": "读一下"})
        execute(self.work, "pause", {"id": job["id"], "revision": 1})
        self.assertFalse(self.turn(id=job["id"])["items"])
        self.assertIn("已暂停", self.turn(id=job["id"])["overview"]["message"])
        source = self.run_fixture("wechat_recent", kind="group", target="项目讨论组")
        args = {"run_id": source, "kind": "message", "goal": "整理这份记录"}
        with self.assertRaises(PermissionError):
            self.turn(start=args)
        priv = self.turn(start=args, private=True)
        with self.assertRaises(PermissionError):
            self.turn(id=priv["id"])
        with self.assertRaises(PermissionError):
            self.send(priv, [{"number": 1, "choice": "skip", "reason": "x"}])
        with self.assertRaises(ValueError):
            self.turn(id=job["id"], publish=True)
