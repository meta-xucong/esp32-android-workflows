import json
from unittest.mock import patch

from test_m194 import TaskCase
from phoneflow.assistant import sources
from phoneflow.assistant.session import overview


class People(TaskCase):
    def prepare(self, **options):
        rows = [{"platform": platform, "post_ref": str(n), "commenter_name": "同名",
                 "commenter_ref": who, "id": str(n), "text": f"问题{n}"}
                for n, (platform, who) in enumerate([("xhs","account-a"), ("xhs",None), ("xhs",None),
                                                      ("douyin","account-a"), ("xhs","account-a")])]
        rid = self.run_fixture()
        with patch.object(sources.archive, "snapshot", return_value={"data": {"rows": rows}}):
            self.make(run_id=rid, **options)

    def test_known_account_dedup_after_all_batches_unknown_people_not_claimed(self):
        self.prepare(by_author=True, limit=4)
        self.submit("decide", [{"number": i, "choice":"candidate", "reason":"提到场景", "priority": i}
                               for i in (1, 2, 3)])
        self.assertEqual(self.task["counts"]["candidate"], 3)
        self.submit("decide", [{"number": i, "choice":"candidate", "reason":"有明确需求", "priority": i}
                               for i in (4, 5)])
        self.assertEqual(self.task["counts"], {"chosen":4,"repeated":1})
        self.assertEqual(self.task["authors"], {"known":2, "unknown":2})
        chosen = self.read("items", state="chosen")["items"]
        self.assertEqual([r["number"] for r in chosen], [2,3,4,5])
        self.assertNotIn("account-a", json.dumps(chosen))
        self.assertNotIn("_author", json.dumps([i["content"] for i in chosen]))
        self.assertIn("无法确定人数", overview(self.task)["message"])

    def test_comment_mode_does_not_collapse_different_questions(self):
        self.prepare(limit=5)
        self.choose()
        self.assertEqual(self.task["counts"], {"chosen":5})
        self.assertNotIn("authors", self.task)

    def test_only_new_skips_other_comments_from_a_known_author(self):
        self.prepare(limit=1, by_author=True)
        self.choose()
        from phoneflow.assistant.api import execute
        rows = [{"platform":"xhs","post_ref":"another","id":"new","text":"另一个问题",
                 "commenter_ref":"account-a"}]
        with patch.object(sources.archive, "snapshot", return_value={"data":{"rows":rows}}):
            job = execute(self.work, "create", {"run_id":self.task["run_id"], "goal":"只找新对象",
                                                "only_new":True, "by_author":True})
        self.assertEqual(job["counts"], {"seen":1})

    def test_reopening_one_question_keeps_prior_picks(self):
        self.prepare(by_author=True, policy="draft", limit=3)
        self.submit("decide", [{"number":i, "reason":"需要背景", "choice":"hold" if i==5 else "candidate"}
                               for i in range(1,6)])
        from phoneflow.assistant.api import execute
        self.task = execute(self.work,"review",{"id":self.task["id"],"revision":self.task["revision"],
                                               "number":5,"choice":"clarify","text":"再看这条"})
        self.submit("decide", [{"number":5, "choice":"candidate","priority":99,"reason":"新信息"}])
        self.assertEqual(self.task["counts"]["repeated"],1)
        self.assertEqual([i["number"] for i in self.read()["items"]],[1,2,3])
