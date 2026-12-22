from unittest.mock import patch
from test_m194 import TaskCase
from phoneflow.assistant import scheduler as s, model
from phoneflow.assistant.api import execute
from phoneflow.assistant.records import StaleRevision

CONFIG=model.Settings("http://127.0.0.1:9999/v1/chat/completions","synthetic")
class Clock:
    def __init__(self):self.t=1780000000
    def __call__(self):return self.t

class Fake:
    def __init__(self,config):self.calls=[]
    def complete(self,request,deadline):
        self.calls.append(request)
        return {"items":[({"number":i["number"],"choice":"candidate","reason":"测试依据","priority":i["number"]}
                         if request["phase"]=="discover" else {"number":i["number"],"text":"测试草稿"})
                        for i in request["items"]]}

class SchedulerTests(TaskCase):
    def setup_plan(self,**kw):
        self.make(policy="draft",limit=2)
        self.clock=Clock()
        self.sch=s.Scheduler(self.work,self.clock)
        model.save_settings(self.work,{"endpoint":CONFIG.endpoint,"model":CONFIG.model})
        p=self.sch.create({"task":self.task["id"],"interval_minutes":1,**kw})
        return p

    def test_default_off_full_batch_no_send(self):
        p=self.setup_plan()
        self.assertFalse(p["enabled"])
        self.assertIsNone(self.sch.tick(Fake))
        with self.assertRaises(ValueError):self.sch.enable(p["id"],True,configuration=CONFIG)
        self.sch.enable(p["id"],True,authorized=True,configuration=CONFIG)
        with patch("phoneflow.live.execute",side_effect=AssertionError("must not send or touch phone")):
            r=self.sch.tick(Fake)
        self.assertEqual(r["outcome"],"done")
        p=self.sch.get(p["id"])
        self.assertEqual(p["state"],"completed")
        self.assertEqual(p["last"]["used_calls"],2)
        self.assertEqual(self.read("show")["phase"],"review")
        self.assertIsNone(self.sch.tick(Fake))

    def test_late_pause_discards_response(self):
        p=self.setup_plan()
        self.sch.enable(p["id"],True,authorized=True,configuration=CONFIG)
        original=self
        class Pausing(Fake):
            def complete(this,request,deadline):
                original.sch.enable(p["id"],False)
                return super().complete(request,deadline)
        self.assertEqual(self.sch.tick(Pausing)["outcome"],"cancelled")
        self.assertEqual(self.read("show")["revision"],self.task["revision"])
        self.assertEqual(self.sch.get(p["id"])["state"],"paused")

    def test_limit_and_next_round(self):
        p=self.setup_plan(max_items=3,max_calls=1,max_runs=2)
        self.sch.enable(p["id"],True,authorized=True,configuration=CONFIG)
        r=self.sch.tick(Fake);self.assertEqual(r["outcome"],"partial")
        self.assertEqual(self.sch.get(p["id"])["last"]["used_items"],3)
        self.assertIsNone(self.sch.tick(Fake))
        self.clock.t+=60
        self.assertEqual(self.sch.tick(Fake)["outcome"],"partial")
        self.assertFalse(self.sch.get(p["id"])["enabled"])

    def test_missed_slot_and_crash_never_reclaimed(self):
        p=self.setup_plan()
        self.sch.enable(p["id"],True,authorized=True,configuration=CONFIG)
        self.clock.t+=40
        self.assertIsNone(self.sch.claim())
        self.assertEqual(self.sch.get(p["id"])["last"]["status"],"missed")
        self.clock.t+=20
        r=self.sch.claim();self.assertIsNotNone(r)
        self.assertIsNone(self.sch.claim())
        self.clock.t+=130
        self.assertIsNone(self.sch.claim())
        with s.database(self.work) as db:
            self.assertEqual(db.execute("SELECT status FROM occurrences WHERE id=?",(r["id"],)).fetchone()[0],"interrupted")

    def test_model_attempt_outside_batch_is_rejected(self):
        p=self.setup_plan()
        self.sch.enable(p["id"],True,authorized=True,configuration=CONFIG)
        class Wrong(Fake):
            def complete(self,request,deadline):
                return {"items":[{"number":999,"text":"bad","send":True}]}
        self.assertEqual(self.sch.tick(Wrong)["outcome"],"failed")
        self.assertEqual(self.read("show")["revision"],self.task["revision"])
