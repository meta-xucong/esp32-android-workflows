from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock,patch
import time,unittest
from phoneflow.assistant import scheduler,model,wechat_watch,harness
from phoneflow import assistant_worker
from phoneflow.adapters import wechat_inbox as wx

class LongTerm(unittest.TestCase):
    def setUp(self):
        self.work=Path(self.enterContext(TemporaryDirectory()))
        self.now=int(time.time())
        self.s=scheduler.Scheduler(self.work,lambda:self.now)
        self.cfg=model.save_settings(self.work,{"endpoint":"local://harness","provider":"harness","model":"fake","allow_private":True})
        self.spec={"kind":"wechat","task":None,"name":"long test","mode":"adb","device":"lab","identity":"fake","account":"main","names":["fake contact"],"config":"fake","knowledge_scope":None,"wake_on_due":True,
          "auto":{"mode":"dynamic","targets":["fake contact"],"policy":"确认客户数量","max_sends":3}}
        wx.save_scope(self.work,"fake","main",["fake contact"])
        self.plan=self.s.create_spec(self.spec,"fake",{"interval_minutes":1,"max_runs":3,"max_items":1,"max_calls":1})
        self.s.enable(self.plan["id"],True,authorized=True,configuration=self.cfg,session_unlock=True)
    def test_supervisor_does_not_start_disabled_plans(self):
        stop=Mock();stop.wait.side_effect=[False,True];stop.is_set.return_value=False
        with patch.object(assistant_worker,"launch") as launch:
            assistant_worker.supervise(self.work,stop,"http://127.0.0.1:8765",interval=1)
            launch.assert_called_once_with(self.work,broker_url="http://127.0.0.1:8765")
        self.s.enable(self.plan["id"],False)
        stop=Mock();stop.wait.side_effect=[False,True]
        with patch.object(assistant_worker,"launch") as launch:
            assistant_worker.supervise(self.work,stop,interval=1)
            launch.assert_not_called()
    def test_restart_marks_reserved_send_unknown_and_no_duplicate(self):
        run=self.s.claim();rev=wx.store_context(self.work,"fake","main","fake contact",{"messages":[{"speaker":"customer","text":"改12件"}],"unclassified_lines":0})
        wx.save_draft(self.work,"fake","main","fake contact",rev,"记下12件",[])
        grant=self.s.reserve_send(run,"fake contact",rev,"记下12件",reply_kind="general",refs=[],auto_eligible=True)
        self.assertIsNotNone(grant)
        with harness.database(self.work,True) as db:
            db.execute("INSERT INTO requests VALUES(?,?,?,?,?,NULL)",("orphan",time.time(),time.time()+60,"pending",'{"phase":"wechat","private":true}'))
        self.assertEqual(self.s.recover_abandoned_worker(),1)
        self.assertEqual(harness.abandon_worker_requests(self.work),1);self.assertEqual(harness.pending(self.work),[])
        self.assertEqual(self.s.get(self.plan["id"])["send_status"],{"unknown":1})
        self.assertFalse(self.s.current(run));self.assertEqual(self.s.recover_abandoned_worker(),0)
        self.now+=60;new=self.s.claim();self.assertIsNotNone(new)
        self.assertIsNone(self.s.reserve_send(new,"fake contact",rev,"记下12件",reply_kind="general",refs=[],auto_eligible=True))
    def test_multiple_scheduled_rounds_new_replies_only_with_session_broker(self):
        rounds=[0];submitted=[];unlocks=[]
        def broker(run,stop):
            unlocks.append(run["id"]);return "ready"
        self.s.unlock_broker=broker
        def phone(work,spec,stop,seconds,target=None):
            if not target:
                if rounds[0]==2:return None
                wx.mark(work,"fake","main",{"fake contact":(1,"unread")});return True
            value=12 if rounds[0]==0 else 10
            wx.store_context(work,"fake","main",target,{"messages":[{"speaker":"customer","text":f"改{value}件"}],"unclassified_lines":0})
            return True
        def send(sch,run,name,revision,text,stop,seconds):
            submitted.append((revision,text));wx.finish(sch.work,"fake","main",name,revision,"submitted")
            return "submitted"
        provider=Mock()
        provider.complete.side_effect=[{"items":[{"number":1,"text":"记下12件","reply_kind":"general","auto_eligible":True}]},{"items":[{"number":1,"text":"记下10件","reply_kind":"general","auto_eligible":True}]}]
        with patch.object(wechat_watch,"recover_ready",return_value="locked"),patch.object(wechat_watch,"do_phone",side_effect=phone),patch.object(wechat_watch,"unchanged"),patch.object(wechat_watch,"send_approved",side_effect=send):
            for i in range(3):
                rounds[0]=i
                self.assertEqual(self.s.tick(lambda _:provider)["outcome"],"partial")
                self.now+=60
        self.assertEqual([t for _,t in submitted],["记下12件","记下10件"])
        self.assertNotEqual(submitted[0][0],submitted[1][0])
        self.assertEqual(self.s.get(self.plan["id"])["send_status"],{"submitted":2})
        self.assertFalse(self.s.get(self.plan["id"])["enabled"])
        self.assertGreaterEqual(len(unlocks),3)
    def test_restart_keeps_discovered_pending_even_if_new_badge_gone(self):
        run=self.s.claim();wx.mark(self.work,"fake","main",{"fake contact":(1,"needs_review")})
        rev=wx.store_context(self.work,"fake","main","fake contact",{"messages":[{"speaker":"customer","text":"改12件"}],"unclassified_lines":0})
        self.assertEqual(self.s.recover_abandoned_worker(),1)
        self.now+=60
        def phone(work,spec,stop,seconds,target=None):
            if not target:return None
            self.assertEqual(target,"fake contact")
            wx.store_context(work,"fake","main",target,{"messages":[{"speaker":"customer","text":"改12件"}],"unclassified_lines":0})
            return True
        provider=Mock();provider.complete.return_value={"items":[{"number":1,"text":"记下12件","reply_kind":"general","auto_eligible":True}]}
        with patch.object(wechat_watch,"recover_ready",return_value="ready"),patch.object(wechat_watch,"do_phone",side_effect=phone),patch.object(wechat_watch,"unchanged"),patch.object(wechat_watch,"send_approved",return_value="submitted") as send:
            self.assertEqual(self.s.tick(lambda _:provider)["outcome"],"partial")
            send.assert_called_once()
        self.assertEqual(self.s.get(self.plan["id"])["send_status"],{"submitted":1})

if __name__=="__main__":unittest.main()
