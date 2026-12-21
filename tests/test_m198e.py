from unittest import TestCase
from test_m197 import isolated, seed
from phoneflow.console.assistant import panel,change
from phoneflow.assistant.api import execute
from phoneflow.assistant import records


class EasyReview(TestCase):
    def test_keep_then_find_without_private_or_unrelated_drafts(self):
        server,work,fixture=self.enterContext(isolated())
        task=seed(work,fixture)
        view=lambda **query: panel(server.local, query)
        self.assertEqual(view(view="kept")["jobs"],[])
        item=view(id=task["id"],state="drafted")["items"][0]
        change(server.local,{"operation":"review","choice":"keep","id":task["id"],
                             "revision":task["revision"],"number":item["number"]})
        rid=fixture("wechat_recent",kind="group",target="项目讨论组")
        private=execute(work,"create",{"kind":"message","run_id":rid,"private":True,"goal":"私聊"})
        with records.database(work,write=True) as db:
            db.execute("UPDATE items SET state='kept',draft='敏感信息' WHERE job=?", (private["id"],))
            for n in range(51):
                db.execute("""INSERT INTO jobs SELECT ?,source,goal,kind,policy,settings,max_targets,phase,
                              paused,revision,created,'2099' FROM jobs WHERE id=?""", (str(n),task["id"]))
        self.assertTrue(view()["more"])
        self.assertEqual(len(view(offset="50")["jobs"]),3)
        saved=view(view="kept")
        self.assertEqual([t["id"] for t in saved["jobs"]],[task["id"]])
        self.assertNotIn("敏感信息",str(saved))
        self.assertEqual(view(id=task["id"],state="kept")["items"][0]["draft"],item["draft"])
