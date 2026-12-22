import unittest,time
from threading import Thread
from tempfile import TemporaryDirectory
from pathlib import Path
from phoneflow.assistant import harness,model

class HarnessTests(unittest.TestCase):
    def setUp(self):
        self.work=Path(self.enterContext(TemporaryDirectory()))
        self.cfg=model.settings({"provider":"harness","endpoint":"local://harness","model":"Dot","allow_private":True})
        self.request={"phase":"wechat","private":True,"items":[{"number":1,"messages":[{"text":"测试"}]}]}

    def test_exact_response_once_and_no_private_duplicate_after_complete(self):
        results=[]
        def run():
            results.append(harness.HarnessModel(self.work,self.cfg).complete(self.request,time.monotonic()+5))
        t=Thread(target=run); t.start()
        deadline=time.monotonic()+3
        while not harness.pending(self.work) and time.monotonic()<deadline:time.sleep(.05)
        row=harness.pending(self.work)[0]
        self.assertEqual(harness.read(self.work,row["id"])["request"],self.request)
        with self.assertRaises(model.ModelInvalid):
            harness.respond(self.work,row["id"],{"items":[{"number":9,"text":"bad"}]})
        response={"items":[{"number":1,"text":"真实助理回复"}]}
        harness.respond(self.work,row["id"],response)
        with self.assertRaises(LookupError):harness.respond(self.work,row["id"],response)
        t.join(5)
        self.assertEqual(results,[response]);self.assertFalse(harness.pending(self.work))
        with harness.database(self.work) as db:
            self.assertEqual(tuple(db.execute("SELECT state,payload,response FROM requests WHERE id=?",(row["id"],)).fetchone()),("consumed","{}",None))

    def test_cancel_and_private_permission(self):
        cfg=model.settings({"provider":"harness","endpoint":"local://harness","model":"Dot"})
        with self.assertRaises(model.ModelUnavailable):
            harness.HarnessModel(self.work,cfg).complete(self.request,time.monotonic()+.2)
        with self.assertRaises(model.ModelCancelled):
            harness.HarnessModel(self.work,self.cfg,lambda:False).complete(self.request,time.monotonic()+1)
        self.assertEqual(harness.pending(self.work),[])
