from test_m191 import OfflineCase
from phoneflow.assistant.api import execute
from phoneflow.assistant.records import StaleRevision, database


class Sequence(OfflineCase):
    def setUp(self):
        super().setUp()
        self.source = self.run_fixture(posts=5)
        self.read = {"run_id": self.source, "goal":"找问题", "limit":1}
        self.write = {**self.read, "policy":"draft", "goal":"写一句回复"}

    def start(self,*specs):
        self.data = execute(self.work, "sequence", {"start":list(specs),"name":"整理两份资料"})
        self.key = self.data["id"]
        return self.data["current"]

    def step(self,**obj):
        self.data = execute(self.work, "sequence", {"id":self.key,**obj})
        return self.data["current"]

    def batch(self,job,pick=True):
        return {"id":job["id"],"revision":job["revision"],
                "items":[{"number":item["number"],"choice":"candidate" if pick else "skip","reason":"按本次目标"}
                         for item in job["items"]]}

    def test_missing_source_does_not_block_two_goals_or_replay(self):
        a=self.start({"goal":"缺资料","run_id":"missing"},self.read,{**self.write,"depends_on":2})
        self.assertEqual(a["position"],2)
        self.assertEqual(self.data["issues"],1)
        b=self.step(reply=self.batch(a))
        self.assertEqual(b["position"],3)
        c=self.step(reply=self.batch(b))
        self.assertEqual(c["action"],"draft")
        self.assertNotIn("shared_reply_style",a["settings"])
        self.assertEqual(c["settings"]["shared_reply_style"],b["settings"]["shared_reply_style"])
        self.assertIsNone(self.step(reply={"id":c["id"],"revision":c["revision"],
                                          "items":[{"number":1,"text":"哪一段有点颠？"}]}))
        self.assertEqual([r.get("drafts") for r in self.data["parts"]],[None,0,1])
        self.assertIn("没有完成",self.data["message"])
        self.assertEqual(self.data["state"], "partial")
        self.assertIsNone(self.step())
        self.assertEqual(len(execute(self.work,"jobs",{})["jobs"]),2)
        self.assertFalse(self.data["can_publish"])

    def test_local_retry_once_then_later_task_starts(self):
        a=self.start(self.read,self.write)
        error={"id":a["id"],"revision":a["revision"]}
        same=self.step(problem=error)
        self.assertEqual(same["id"],a["id"])
        next_task=self.step(reply={**error,"items":[None]})
        self.assertEqual(next_task["position"],2)
        self.assertTrue(execute(self.work,"show",{"id":a["id"]})["paused"])
        self.assertEqual(self.data["issues"],1)
        self.assertEqual(self.step()["id"],next_task["id"])

    def test_skipped_dependency_does_not_prevent_independent_or_repeat_work(self):
        a=self.start(self.read,{**self.write,"depends_on":1},self.read)
        c=self.step(reply=self.batch(a,False))
        self.assertEqual(c["position"],3)
        self.assertNotIn("job",self.data["parts"][1])
        self.assertIsNone(self.step(reply=self.batch(c)))
        self.assertIsNone(self.step())
        self.assertEqual(len(execute(self.work,"jobs",{})["jobs"]),2)

    def test_pause_resume_cancel_and_stale_batch(self):
        a=self.start(self.read,self.write)
        partial=self.batch(a)
        partial["items"]=partial["items"][:2]
        b=self.step(reply=partial)
        self.assertEqual(len(b["items"]),5)
        self.assertIsNone(self.step(command="pause"))
        with self.assertRaises(StaleRevision):
            self.step(reply=self.batch(b))
        self.assertEqual(self.step(command="resume")["items"], b["items"])
        with self.assertRaises(StaleRevision):
            self.step(reply=self.batch(b))
        self.assertIsNone(self.step(command="cancel"))
        self.assertIsNone(self.step())
        self.assertEqual(self.data["parts"][0]["read"],2)
        with self.assertRaises(StaleRevision):
            self.step(command="resume")

    def test_no_private_input_permission_injection_or_cross_group_replies(self):
        other=self.start(self.read)
        a=self.start({**self.read,"private":True,"kind":"message","goal":"私密名字"},
                     {**self.read,"publish":True},{**self.read,"depends_on":4},self.read)
        self.assertEqual(a["position"],4)
        self.assertEqual(self.data["issues"],3)
        with self.assertRaises(StaleRevision):
            self.step(reply=self.batch(other))
        with database(self.work) as db:
            self.assertNotIn("私密名字", "\n".join(db.iterdump()))
        self.assertEqual(len(execute(self.work,"sequences",{})["sequences"]),2)
        with self.assertRaises(ValueError):
            self.start(*([self.read]*13))

    def test_ambiguous_or_missing_search_and_hold_can_continue(self):
        a=self.start({"recent":{"keyword":"没有这次搜索"},"goal":"找上次的"},self.read,self.write)
        batch=self.batch(a,False)
        batch["items"][0]["choice"]="hold"
        b=self.step(reply=batch)
        self.assertEqual(b["position"],3)
        self.assertEqual(self.data["parts"][1]["waiting"],1)
        self.assertIsNone(self.data["parts"][0].get("job"))

    def test_later_parts_keep_the_original_preferences_and_do_not_expose_chats(self):
        execute(self.work, "remember", {"style":"简短"})
        private = self.run_fixture("wechat_recent", kind="group", target="项目讨论组")
        a=self.start(self.read, {**self.read, "run_id":private}, self.write)
        execute(self.work, "remember", {"style":"详细"})
        b=self.step(reply=self.batch(a))
        self.assertEqual(b["position"],3)
        self.assertEqual(b["settings"]["style"],"简短")
        self.assertNotIn("项目讨论组",str(self.data))
        self.assertEqual(self.data["issues"],1)

    def test_one_bad_entry_does_not_hold_up_the_next_task(self):
        a=self.start(self.read,self.write)
        batch=self.batch(a)
        batch["items"][0] = None
        b=self.step(reply=batch)
        self.assertEqual(self.data["rejected"],[0])
        self.assertEqual([r["number"] for r in b["items"]],[1])
        c=self.step(reply=self.batch(b))
        self.assertEqual(c["position"],2)
        self.assertNotIn("rejected",self.step())
        self.assertEqual(self.step()["id"],c["id"])

    def test_happy_end_has_a_clear_stop_and_no_duplicate_counts(self):
        a = self.start(self.read, self.read)
        b = self.step(reply=self.batch(a))
        self.assertIsNone(self.step(reply=self.batch(b)))
        self.assertEqual(self.data["state"], "finished")
        self.assertIn("没有发送", self.data["message"])
        self.assertNotIn("14 条", self.data["message"])
