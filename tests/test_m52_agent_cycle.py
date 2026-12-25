import tempfile
import time
import unittest
from pathlib import Path
from phoneflow.assistant import agent_cycle as a, model, scheduler as s


class Clock:
    def __init__(self):
        self.t = 1780000000
    def __call__(self):
        return self.t


class Fake:
    def __init__(self, hook=None):
        self.calls = []
        self.hook = hook
    def complete(self, request, deadline):
        self.calls.append((request, deadline))
        if self.hook:
            self.hook()
        return {"synthetic": True}


def request(platform="wechat", phase="agent"):
    return {"phase": phase, "private": True,
            "private_scope": "wechat" if platform == "wechat" else "social",
            "platform": platform}


class CycleTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.work = Path(self.temp.name)
        self.clock = Clock()
        self.sch = s.Scheduler(self.work, self.clock)
        self.config = model.save_settings(self.work, {
            "endpoint": "http://127.0.0.1:9999/v1/chat/completions",
            "model": "synthetic", "allow_private": True})
    def plan(self, identity="device1", **limits):
        task = {"kind":"wechat","task":"native-inbox","name":"synthetic","mode":"draft",
                "device":identity,"identity":identity,"names":["synthetic-contact"]}
        p = self.sch.create_spec(task,identity,{"interval_minutes":1,**limits})
        self.sch.enable(p["id"],True,authorized=True,configuration=self.config)
        return p
    def claim(self, **limits):
        plan = self.plan(**limits)
        run = self.sch.claim()
        self.assertIsNotNone(run)
        return plan,run
    def counts(self, run):
        with s.database(self.work) as db:
            row = db.execute("SELECT used_items,used_calls FROM occurrences WHERE id=?", (run["id"],)).fetchone()
            return tuple(row)
    def test_no_event_no_model_and_standing_plan_stays_enabled(self):
        p,r = self.claim()
        f=Fake()
        result=a.drive(self.sch,r,f,discover=lambda *args:[],handle=lambda *args:self.fail("no native event"))
        self.assertEqual(result[0],"partial")
        self.assertEqual(f.calls,[])
        self.assertEqual(self.counts(r),(0,0))
        self.sch.finish(r,*result)
        self.assertTrue(self.sch.get(p["id"])["enabled"])
    def test_text_media_recovery_all_charge_same_item(self):
        p,r = self.claim(max_calls=4)
        f=Fake(); e=a.Event("native-revision-1","wechat")
        def handle(event, provider, active, deadline):
            self.assertTrue(active())
            provider.complete(request(), deadline)
            provider.complete({**request(phase="screen_recovery"),"items":[{"app":"wechat"}]},deadline)
            provider.complete(request(),deadline)
            return "drafted"
        result=a.drive(self.sch,r,f,discover=lambda *args:[e],handle=handle)
        self.assertEqual(result[0],"partial")
        self.assertEqual(self.counts(r),(1,3))
        self.assertEqual(len(f.calls),3)
    def test_cached_native_receipt_no_model_charge(self):
        p,r = self.claim()
        f=Fake(); e=a.Event("existing-revision","wechat")
        result=a.drive(self.sch,r,f,discover=lambda *args:[e,e],handle=lambda *args:"already_replied")
        self.assertIn("处理 1 项",result[1])
        self.assertEqual(self.counts(r),(0,0))
        self.assertEqual(f.calls,[])
    def test_model_budget_is_exact_and_other_events_defer(self):
        p,r=self.claim(max_calls=2)
        f=Fake(); events=[a.Event("r1","wechat"),a.Event("r2","wechat")]
        handled=[]
        def handle(event, provider, active, deadline):
            handled.append(event.key)
            for _ in range(3):provider.complete(request(),deadline)
            self.fail("must stop before third model call")
        result=a.drive(self.sch,r,f,discover=lambda *args:events,handle=handle)
        self.assertIn("模型预算",result[1])
        self.assertEqual(self.counts(r),(1,2));self.assertEqual(handled,["r1"])
    def test_failure_and_old_lease_do_not_replay(self):
        p,r=self.claim(max_calls=5)
        f=Fake(lambda:self.sch.enable(p["id"],False))
        cycle=a.Occurrence(self.sch,r,f)
        scoped=cycle.for_event(a.Event("event","wechat"))
        with self.assertRaises(s.Cancelled):scoped.complete(request(),scoped.deadline)
        self.assertEqual(self.counts(r),(1,1));self.assertEqual(len(f.calls),1)
        with self.assertRaises(s.Cancelled):scoped.complete(request(),scoped.deadline)
        self.assertEqual(len(f.calls),1)
        self.sch.finish(r,"cancelled")
        self.assertFalse(self.sch.get(p["id"])["enabled"])
    def test_worker_restart_discards_old_run_and_next_due_survives(self):
        p,r=self.claim()
        old=a.Occurrence(self.sch,r,Fake()).for_event(a.Event("old","wechat"))
        old.complete(request(),old.deadline)
        reopened=s.Scheduler(self.work,self.clock)
        self.assertEqual(reopened.recover_abandoned_worker(),1)
        with self.assertRaises(s.Cancelled):old.complete(request(),old.deadline)
        self.clock.t+=60
        new=reopened.claim()
        self.assertIsNotNone(new);self.assertNotEqual(new["id"],r["id"])
        self.assertEqual(self.counts(new),(0,0))
    def test_old_finish_cannot_overwrite_new_running_occurrence(self):
        plan,old=self.claim()
        self.assertEqual(self.sch.recover_abandoned_worker(),1)
        self.clock.t+=60;fresh=self.sch.claim()
        self.sch.finish(old,"done","late stale result")
        self.assertTrue(self.sch.current(fresh))
        self.assertEqual(self.sch.get(plan["id"])["state"],"running")

    def test_scan_recovery_charges_call_not_message_item(self):
        plan,run=self.claim(max_calls=2,max_items=1)
        f=Fake();o=a.Occurrence(self.sch,run,f)
        scan=o.for_scan("wechat")
        scan.complete(request(),scan.deadline)
        self.assertEqual(self.counts(run),(0,1))
        scan.close()
        with self.assertRaises(s.Cancelled):scan.complete(request(),scan.deadline)
        item=o.for_event(a.Event("source","wechat"))
        item.complete(request(),item.deadline)
        self.assertEqual(self.counts(run),(1,2))

    def test_cross_platform_evading_budget_is_not_allowed(self):
        p,r=self.claim()
        f=Fake(); o=a.Occurrence(self.sch,r,f)
        with self.assertRaises(s.ScopeChanged):o.for_event(a.Event("other","douyin"))
        scoped=o.for_event(a.Event("original","wechat"))
        for bad in [request("xhs"),request(phase="social_media"),
                    {**request(phase="screen_recovery"),"items":[{"app":"douyin"}]},
                    {**request(),"private":False}, {**request(),"private_scope":"social"}]:
            with self.assertRaises(model.ModelInvalid):scoped.complete(bad,scoped.deadline)
        self.assertEqual(self.counts(r),(0,0));self.assertEqual(f.calls,[])
    def test_same_device_resource_exclusion_and_other_phone_independent(self):
        p1=self.plan("device-a");p2=self.plan("device-b")
        r1=self.sch.claim();r2=self.sch.claim()
        self.assertNotEqual(r1["spec"]["identity"],r2["spec"]["identity"])
        one=a.Occurrence(self.sch,r1,Fake());two=a.Occurrence(self.sch,r2,Fake())
        e=a.Event("same-contact-same-text","wechat")
        one.for_event(e).complete(request(),one.deadline)
        self.sch.enable(r1["plan"],False)
        two.for_event(e).complete(request(),two.deadline)
        self.assertEqual(self.counts(r1),(1,1));self.assertEqual(self.counts(r2),(1,1))
    def test_explicit_handler_scope_ends_before_reuse(self):
        p,r=self.claim()
        f=Fake(); wrappers=[]
        def handle(event,provider,*args):
            wrappers.append(provider)
            return "drafted"
        a.drive(self.sch,r,f,discover=lambda *args:[a.Event("r","wechat")],handle=handle)
        with self.assertRaises(s.Cancelled):wrappers[0].complete(request(),wrappers[0].deadline)
        self.assertFalse(f.calls)
    def test_item_limit_applies_to_cache_hits_too(self):
        p,r=self.claim(max_items=1)
        calls=[]
        events=[a.Event("first","wechat"),a.Event("next","wechat")]
        result=a.drive(self.sch,r,Fake(),discover=lambda *args:events,handle=lambda event,*args:calls.append(event.key) or "already_replied")
        self.assertEqual(calls,["first"]);self.assertEqual(self.counts(r),(0,0))
        self.assertIn("事件上限",result[1])

    def test_empty_discovery_after_pause_is_not_reported_as_success(self):
        plan,run=self.claim()
        def discover(*args):
            self.sch.enable(plan["id"],False)
            return []
        with self.assertRaises(s.Cancelled):
            a.drive(self.sch,run,Fake(),discover=discover,handle=lambda *args:self.fail())
        self.assertEqual(self.counts(run),(0,0))

    def test_stop_during_lazy_discovery_never_handles_returned_event(self):
        plan,run=self.claim()
        f=Fake()
        def discover(*args):
            self.sch.enable(plan["id"],False)
            yield a.Event("stale","wechat")
        with self.assertRaises(s.Cancelled):
            a.drive(self.sch,run,f,discover=discover,handle=lambda *args:self.fail())
        self.assertEqual(self.counts(run),(0,0))

    def test_native_draft_survives_interruption_without_recharging(self):
        from phoneflow.adapters import wechat_inbox as wx
        plan,run=self.claim(max_calls=3)
        wx.save_scope(self.work,"device1","main",["synthetic-contact"])
        f=Fake()
        value={"messages":[{"speaker":"customer","text":"synthetic 12"}],"unclassified_lines":0}
        revision=wx.store_context(self.work,"device1","main","synthetic-contact",value)
        e=a.Event(revision,"wechat")
        def handle(event,p,active,deadline):
            ctx=wx.get_context(self.work,"device1","main","synthetic-contact")
            self.assertEqual(ctx["revision"],event.key)
            if ctx["draft"] and not ctx["draft_stale"] and not ctx["refresh_required"]:
                return "drafted"
            p.complete(request(),deadline)
            self.sch.commit(run,lambda:wx.save_draft(self.work,"device1","main","synthetic-contact",revision,"synthetic reply",[]))
            self.sch.recover_abandoned_worker()
            return "drafted"
        with self.assertRaises(s.Cancelled):
            a.drive(self.sch,run,f,discover=lambda *args:[e],handle=handle)
        self.assertEqual(len(f.calls),1);self.assertEqual(self.counts(run),(1,1))
        self.clock.t+=60
        fresh=self.sch.claim();self.assertIsNotNone(fresh)
        result=a.drive(self.sch,fresh,f,discover=lambda *args:[e],handle=handle)
        self.assertIn("完成 1 项",result[1]);self.assertEqual(self.counts(fresh),(0,0))
        self.assertEqual(len(f.calls),1)
        changed=wx.store_context(self.work,"device1","main","synthetic-contact",{"messages":[{"speaker":"customer","text":"synthetic 13"}],"unclassified_lines":0})
        self.assertNotEqual(changed,revision)
        self.assertTrue(wx.get_context(self.work,"device1","main","synthetic-contact")["draft_stale"])
        with self.assertRaises(LookupError):
            self.sch.commit(fresh,lambda:wx.save_draft(self.work,"device1","main","synthetic-contact",revision,"obsolete reply",[]))
        with self.assertRaises(s.Cancelled):
            self.sch.commit(run,lambda:self.fail("old worker may not write"))

    def test_native_same_alias_on_other_device_and_account_isolation(self):
        from phoneflow.adapters import wechat_inbox as wx
        entries=[("device1","main"),("device2","main"),("device1","other")]
        alias="synthetic-contact"
        for device,account in entries:
            wx.save_scope(self.work,device,account,[alias])
        revision=[]
        for device,account in entries:
            revision.append(wx.store_context(self.work,device,account,alias,{"messages":[{"speaker":"customer","text":"identical text"}],"unclassified_lines":0}))
        self.assertEqual(len(set(revision)),3)
        wx.save_draft(self.work,"device1","main",alias,revision[0],"only device1 main",[])
        for device,account in entries[1:]:
            ctx=wx.get_context(self.work,device,account,alias)
            self.assertFalse(ctx["draft"])
            with self.assertRaises(LookupError):
                wx.save_draft(self.work,device,account,alias,revision[0],"wrong device or account",[])
        self.assertEqual(wx.get_context(self.work,"device1","main",alias)["draft"],"only device1 main")

    def test_original_send_ledger_unknown_never_replays_with_new_occurrence(self):
        from phoneflow.adapters import wechat_inbox as wx
        wx.save_scope(self.work,"device1","main",["synthetic-contact"])
        task={"kind":"wechat","task":None,"name":"synthetic","mode":"adb","device":"lab",
              "identity":"device1","account":"main","names":["synthetic-contact"],"knowledge_scope":None,
              "auto":{"mode":"dynamic","targets":["synthetic-contact"],"policy":"synthetic","max_sends":3}}
        plan=self.sch.create_spec(task,"device1",{"interval_minutes":1,"max_calls":3})
        self.sch.enable(plan["id"],True,authorized=True,configuration=self.config)
        run=self.sch.claim();f=Fake()
        rev=wx.store_context(self.work,"device1","main","synthetic-contact",{"messages":[{"speaker":"customer","text":"synthetic"}],"unclassified_lines":0})
        wx.save_draft(self.work,"device1","main","synthetic-contact",rev,"synthetic reply",[])
        grant=self.sch.reserve_send(run,"synthetic-contact",rev,"synthetic reply",reply_kind="general",refs=[],auto_eligible=True)
        self.assertIsNotNone(grant)
        self.assertEqual(self.sch.recover_abandoned_worker(),1)
        self.clock.t+=60
        fresh=self.sch.claim()
        self.assertEqual(self.sch.retry_state(fresh,"synthetic-contact",rev),"unknown")
        def handle(event,provider,*args):
            self.assertIsNone(self.sch.reserve_send(fresh,"synthetic-contact",rev,"synthetic reply",reply_kind="general",refs=[],auto_eligible=True))
            self.assertIsNone(self.sch.reserve_send(fresh,"synthetic-contact",rev,"synthetic reply",reply_kind="general",refs=[],auto_eligible=True,retry=True))
            return "unknown"
        a.drive(self.sch,fresh,f,discover=lambda *args:[a.Event(rev,"wechat")],handle=handle)
        self.assertFalse(f.calls)
        self.assertEqual(self.counts(fresh),(0,0))
        self.assertEqual(self.sch.get(plan["id"])["send_status"],{"unknown":1})

class MobileScopeTests(unittest.TestCase):
    class Scheduler:
        def __init__(self):
            self.on=True;self.calls=[];self.clock=lambda:1780000000
        def configuration_valid(self,run):return self.on
        def current(self,run):return self.on
        def reserve_call(self,run,items):self.calls.append(items)
    def run_spec(self,*,provider="harness",private=True,social=False):
        return {"id":"occurrence","plan":"plan","epoch":1,"spec":{
            "kind":"mobile_agent","platforms":["douyin","xhs"],"seconds":90,
            "end":1780001000,"max_items":2,
            "model":{"provider":provider,"allow_private":private,"allow_social_private":social}}}
    def test_external_social_scope_not_inferred_from_wechat_consent(self):
        sch=self.Scheduler()
        with self.assertRaises(s.ScopeChanged):
            a.Occurrence(sch,self.run_spec(provider="openai"),Fake())
        with self.assertRaises(s.ScopeChanged):
            a.Occurrence(sch,self.run_spec(provider="harness",private=False,social=True),Fake())
        root=a.Occurrence(sch,self.run_spec(provider="openai",private=False,social=True),Fake())
        self.assertIsNotNone(root.for_event(a.Event("one","xhs")))
    def test_nested_social_vision_recovery_and_commander_share_budget(self):
        sch=self.Scheduler();f=Fake()
        root=a.Occurrence(sch,self.run_spec(),f)
        event=root.for_event(a.Event("exact-turn","douyin"))
        for r in [request("douyin"),request("douyin","social_media"),
                  {**request("douyin","screen_recovery"),"items":[{"app":"douyin"}]},request("douyin")]:
            event.complete(r,event.deadline)
        self.assertEqual(sch.calls,[1,0,0,0])
        self.assertEqual(root.model_calls,4)
        self.assertEqual(root.charged_items,1)
        with self.assertRaises(model.ModelInvalid):
            event.complete(request("xhs"),event.deadline)
    def test_cancellation_between_reservation_and_dispatch(self):
        sch=self.Scheduler();f=Fake()
        original=sch.reserve_call
        def reserve(run,items):
            original(run,items);sch.on=False
        sch.reserve_call=reserve
        o=a.Occurrence(sch,self.run_spec(),f)
        e=o.for_event(a.Event("synthetic","xhs"))
        with self.assertRaises(s.ScopeChanged):
            e.complete(request("xhs"),e.deadline)
        self.assertEqual(o.model_calls,0)
        self.assertEqual(o.reserved_calls,1)
        self.assertEqual(f.calls,[])

if __name__=="__main__":unittest.main()
