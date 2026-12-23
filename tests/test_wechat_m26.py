from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock,patch
from datetime import datetime,UTC
import unittest
from phoneflow.adapters import wechat_inbox as wx
from phoneflow.console import wechat_inbox as console,one_shot
from phoneflow.console.catalog import RequestError
from phoneflow.assistant import scheduler,model
from console_device import fixture_phone


class CustomerDisposition(unittest.TestCase):
    def setUp(self):
        self.work=Path(self.enterContext(TemporaryDirectory()))
        self.app,_=fixture_phone(self,self.work)
        self.alias="test";self.name="测试客户";console.save(self.app,{"device":self.alias,"names":[self.name,"另一个客户"]})
        self.ident,self.account,_=console.selected(self.app,{"device":self.alias,"name":self.name})
        self.data={"messages":[{"speaker":"operator","text":"上一条"},{"speaker":"customer","text":"收到"}],"unclassified_lines":0,"unread_boundary":"unknown"}
        self.lease_patch=self.enterContext(patch("phoneflow.live.Foreground",return_value=Mock(try_acquire=Mock(return_value=True))))
        wx.mark(self.work,self.ident,self.account,{self.name:(1,"pending")})
        self.rev=wx.store_context(self.work,self.ident,self.account,self.name,self.data)
        wx.save_draft(self.work,self.ident,self.account,self.name,self.rev,"保留的草稿")
    def current(self):return wx.get_context(self.work,self.ident,self.account,self.name)
    def change(self,operation,state=None,rev=None):
        return console.disposition(self.app,{"device":self.alias,"name":self.name,"revision":rev or self.current()["revision"],"expected_state":state or self.current()["handling_state"],"operation":operation})
    def test_no_reply_closed_without_submission_and_new_badge_reopens(self):
        result=self.change("no_reply")
        self.assertEqual(result["items"],[]);self.assertEqual(result["handled"][0]["state"],"no_reply")
        self.assertNotEqual(self.current()["revision"],self.rev);self.assertEqual(self.current()["draft"],"保留的草稿")
        self.assertTrue(self.current()["draft_stale"]);self.assertIsNone(console.submission(self.app,self.ident,self.account,self.name,self.rev))
        wx.mark(self.work,self.ident,self.account,{self.name:(2,"pending")})
        self.assertEqual(self.current()["handling_state"],"pending");self.assertTrue(self.current()["refresh_required"])
        newest=wx.store_context(self.work,self.ident,self.account,self.name,{**self.data,"messages":self.data["messages"]+[{"speaker":"customer","text":"新的问题"}]})
        self.assertEqual(self.current()["revision"],newest);self.assertTrue(self.current()["draft_stale"])
    def test_handoff_survives_scans_and_reopen_requires_refresh(self):
        result=self.change("handoff");self.assertEqual(result["items"][0]["state"],"handoff")
        wx.mark(self.work,self.ident,self.account,{self.name:(1,"needs_review")})
        self.assertEqual(self.current()["handling_state"],"handoff");self.assertTrue(self.current()["refresh_required"])
        with self.assertRaises(RequestError):self.change("no_reply")
        result=self.change("reopen");self.assertEqual(result["items"][0]["state"],"reopened")
        self.assertTrue(self.current()["refresh_required"]);self.assertEqual(self.current()["draft"],"保留的草稿")
        wx.store_context(self.work,self.ident,self.account,self.name,self.data);self.assertFalse(self.current()["refresh_required"])
        wx.save_draft(self.work,self.ident,self.account,self.name,self.current()["revision"],"人工修改")
        self.assertEqual(self.current()["draft"],"人工修改")
    def test_cannot_draft_send_or_overwrite_a_handoff(self):
        self.change("handoff");current=self.current()
        with self.assertRaises(LookupError):wx.save_draft(self.work,self.ident,self.account,self.name,current["revision"],"不能覆盖")
        with self.assertRaises(RequestError):console.send(self.app,{"device":self.alias,"name":self.name,"revision":current["revision"],"text":current["draft"],"confirm":True})
        with self.assertRaises(RequestError):one_shot.generate(self.app,{"device":self.alias,"name":self.name,"revision":current["revision"],"expected_draft":current["draft"],"confirmed":True},private=True)
        with self.assertRaises(RequestError):self.change("reopen",rev=self.rev)
    def test_unknown_send_and_known_submission_cannot_be_reclassified(self):
        with patch.object(console,"submission",return_value="unknown"):
            with self.assertRaises(RequestError):self.change("no_reply")
        wx.finish(self.work,self.ident,self.account,self.name,self.rev,"unknown")
        with self.assertRaises(RequestError):self.change("handoff")
        self.assertEqual(self.current()["handling_state"],"send_unknown")
    def test_busy_phone_foreground_exclusion_and_local_only(self):
        self.lease_patch.return_value.try_acquire.return_value=False
        with self.assertRaises(RequestError):self.change("handoff")
        self.assertEqual(self.current()["revision"],self.rev)
        self.lease_patch.return_value.try_acquire.return_value=True
        with patch.object(self.app,"_enqueue",side_effect=AssertionError("unexpected phone task")):
            self.change("handoff")
        self.lease_patch.return_value.release.assert_called_once()
    def test_reopen_no_reply_via_explicit_control(self):
        self.change("no_reply")
        with self.assertRaises(RequestError):console.manual(self.app,{"device":self.alias,"name":self.name})
        self.change("reopen");self.assertEqual(self.current()["handling_state"],"reopened")
    def test_scheduler_skips_handoff_even_with_new_badge_and_reopened(self):
        self.change("handoff")
        now=int(datetime.now(UTC).timestamp())-10;sch=scheduler.Scheduler(self.work,lambda:now)
        cfg=model.save_settings(self.work,{"endpoint":"local://harness","model":"fixture","provider":"harness","allow_private":True})
        spec={"kind":"wechat","task":None,"name":"测试","mode":"adb","device":self.alias,"identity":self.ident,"account":self.account,"names":[self.name],"config":"fake"}
        plan=sch.create_spec(spec,"device",{"interval_minutes":1,"max_calls":2,"max_items":1})
        sch.enable(plan["id"],True,authorized=True,configuration=cfg)
        def phone(work,spec,stop,seconds,target=None):
            self.assertIsNone(target,"不得自动打开人工处置会话");wx.mark(work,self.ident,self.account,{self.name:(1,"pending")});return True
        class Fake:
            def __init__(self,*a):pass
            def complete(self,*a):raise AssertionError("不得自动拟稿")
        with patch("phoneflow.assistant.wechat_watch.check_ready",return_value=True),patch("phoneflow.assistant.wechat_watch.do_phone",side_effect=phone),patch("phoneflow.assistant.wechat_watch.unchanged"):
            self.assertEqual(sch.tick(Fake)["outcome"],"partial")
            self.change("reopen");now+=60
            self.assertEqual(sch.tick(Fake)["outcome"],"partial")
        self.assertEqual(self.current()["handling_state"],"reopened")

    def test_unreadable_context_can_handoff_without_opening_phone(self):
        name="另一个客户";wx.mark(self.work,self.ident,self.account,{name:(None,"needs_review")})
        item=next(i for i in console.inbox(self.app,self.alias)["items"] if i["name"]==name)
        body={"device":self.alias,"name":name,"revision":None,"expected_state":item["state"],"expected_seen":item["seen"]}
        with self.assertRaises(RequestError):console.disposition(self.app,{**body,"operation":"no_reply"})
        with self.assertRaises(RequestError):console.disposition(self.app,{**body,"operation":"handoff","expected_seen":"stale"})
        result=console.disposition(self.app,{**body,"operation":"handoff"});item=next(i for i in result["items"] if i["name"]==name)
        self.assertEqual(item["state"],"handoff");self.assertFalse(item["context_available"]);self.assertIsNone(wx.get_context(self.work,self.ident,self.account,name))
        result=console.disposition(self.app,{**body,"expected_state":"handoff","expected_seen":item["seen"],"operation":"reopen"})
        self.assertEqual(next(i for i in result["items"] if i["name"]==name)["state"],"reopened")

    def test_handoff_during_model_wait_rejects_late_draft(self):
        cfg=model.save_settings(self.work,{"endpoint":"local://harness","provider":"harness","model":"fixture","allow_private":True})
        provider=Mock()
        def complete(*a,**kw):
            self.change("handoff")
            return {"items":[{"number":1,"text":"迟到的模型回复","reply_kind":"general"}]}
        provider.complete.side_effect=complete
        with patch.object(model,"create_provider",return_value=provider):
            with self.assertRaises(RequestError):one_shot.generate(self.app,{"device":self.alias,"name":self.name,"revision":self.rev,"expected_draft":"保留的草稿","confirmed":True},private=True)
        self.assertEqual(self.current()["draft"],"保留的草稿");self.assertEqual(self.current()["handling_state"],"handoff")

    def test_prepared_send_cannot_dispatch_after_revision_is_closed(self):
        from types import SimpleNamespace
        from phoneflow.publishing import TargetUnavailable
        dispatch=Mock();prepare=Mock(return_value=dispatch);ctx=SimpleNamespace(output_dir=self.work/"outputs"/"run")
        action=wx.send_action(None,None,{"search_mode":"windows_ocr"},self.ident,prepare)
        with patch("phoneflow.adapters.wechat_context_visual.read",return_value=self.data):
            submit=action.execute(ctx,account=self.account,target=self.name,revision=self.rev,text="保留的草稿")
        wx.disposition(self.work,self.ident,self.account,self.name,self.rev,"pending","no_reply")
        with self.assertRaises(TargetUnavailable):submit()
        dispatch.assert_not_called()

    def test_many_transitions_and_same_name_other_device_isolation(self):
        other="different-device";wx.save_scope(self.work,other,self.account,[self.name]);wx.mark(self.work,other,self.account,{self.name:(1,"pending")});other_rev=wx.store_context(self.work,other,self.account,self.name,self.data)
        seen=set()
        for index in range(30):
            r=self.current()["revision"];seen.add(r)
            self.change("handoff");self.change("no_reply");self.change("reopen")
            wx.store_context(self.work,self.ident,self.account,self.name,self.data)
            self.assertNotIn(self.current()["revision"],seen)
            self.assertEqual(wx.get_context(self.work,other,self.account,self.name)["revision"],other_rev)
            self.assertEqual(wx.get_context(self.work,other,self.account,self.name)["handling_state"],"pending")
        self.assertEqual(len(seen),30)
        self.assertIsNone(console.submission(self.app,self.ident,self.account,self.name,self.current()["revision"]))

    def test_submitted_or_unknown_draft_cannot_be_overwritten(self):
        with patch.object(console,"submission",return_value="unknown"):
            with self.assertRaises(RequestError):console.draft(self.app,{"device":self.alias,"name":self.name,"revision":self.rev,"expected_draft":"保留的草稿","text":"覆盖"})
        self.assertEqual(self.current()["draft"],"保留的草稿")

    def test_handoff_does_not_silently_reopen_or_advertise_media(self):
        self.change("handoff")
        with self.assertRaises(RequestError):console.manual(self.app,{"device":self.alias,"name":self.name})
        with self.assertRaises(RequestError):console.disposition(self.app,{"device":self.alias,"name":self.name,"revision":self.current()["revision"],"expected_state":"handoff","operation":[]})
        context=console.context(self.app,{"device":self.alias,"name":self.name})["context"]
        self.assertFalse(context["image_preview_available"]);self.assertFalse(context["voice_preview_available"]);self.assertFalse(context["file_preview_available"])
        self.assertEqual(context["handling_state"],"handoff")
