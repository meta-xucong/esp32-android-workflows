"""One public round survives interruptions without minting another allowance."""
import json
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from phoneflow.assistant import model,public_review as pub,scheduler
from tests import test_m57_public as batch,test_m65_auto as leases,test_public_obstacles as popup


class Single(TestCase):
    def setUp(self):
        c=self.case=batch.Background("test_busy_or_call_release_phone_and_resume_same_plan")
        c.setUp()
        self.addCleanup(c.doCleanups)
        c.opts.runs=c.opts.rounds=1
        c.opts.seconds=90
        c.provider.calls=[batch.CHOOSE,batch.DRAFT]
        c.enable()
        self.sch,self.key=c.sch,c.ident

    def wait_at_read(self):
        c=self.case
        original=pub.Review.step
        def disconnect(job):
            if job.state["stage"]=="read":
                c.now[0]+=8
                raise pub.AccessError("offline","offline")
            return original(job)
        with patch.object(pub.Review,"step",disconnect),patch.object(pub.navigation,"_reconnect_observer"):
            return self.sch.tick(lambda _:c.provider)

    def next_slot(self):
        self.case.now[0]=self.sch.get(self.key)["next"]
        self.sch=scheduler.Scheduler(self.case.root,clock=self.sch.clock)

    def abandon_draft(self):
        from phoneflow.assistant import public_plan
        c=self.case
        run=self.sch.claim()
        class WorkerGone(BaseException):pass
        def crash(request,deadline):
            if request["context"]["stage"]=="draft":raise WorkerGone
            return c.provider.complete(request,deadline)
        with self.assertRaises(WorkerGone):
            public_plan.drive(self.sch,run,SimpleNamespace(complete=crash))
        c.now[0]+=6
        self.sch=scheduler.Scheduler(c.root,clock=self.sch.clock)
        return run


class Product(Single):
    def test_exclusive_restart_resumes_drafting_without_reopening(self):
        self.abandon_draft()
        self.assertEqual(self.sch.recover_abandoned_worker(),1)
        self.assertEqual(self.sch.recover_abandoned_worker(),0)
        self.assertEqual(self.sch.get(self.key)["runs"],0)
        with scheduler.database(self.case.root) as db:
            self.assertEqual(scheduler.public_spent(db,self.key),(2,0,6))
        self.next_slot()
        self.assertEqual(self.sch.tick(lambda _:self.case.provider)["outcome"],"done")
        self.assertEqual(self.case.read,["a"])
        self.assertEqual(self.sch.get(self.key)["runs"],1)

    def test_wait_status_describes_the_pending_scroll(self):
        from phoneflow.assistant.public_plan import waiting_message
        msg=waiting_message("手机未连接，等待重连；尚未读取消息。",
                            dict(public_stage="scroll",public_saved=(1,4,0)))
        self.assertEqual(msg,"手机未连接，等待重连。已选 1 篇，已读 4 条评论，已保存 0 条本地草稿。恢复后将继续看评论。")

    def test_one_run_reconnect_reads_the_same_item_and_does_not_open_twice(self):
        c=self.case
        outcome=self.wait_at_read()
        self.assertEqual(outcome["outcome"],"device_wait")
        self.assertIn("已选 1 篇",outcome["reason"])
        self.assertIn("尚未读到评论",outcome["reason"])
        self.assertNotIn("读取消息",outcome["reason"])
        task=json.loads(c.path.read_text("utf8"))["id"]
        self.assertEqual(self.sch.get(self.key)["runs"],0)
        self.next_slot()
        self.assertEqual(self.sch.tick(lambda _:c.provider)["outcome"],"done")
        final=json.loads(c.path.read_text("utf8"))
        self.assertEqual((final["id"],len(final["drafts"]),final["sent"]),(task,1,0))
        self.assertEqual(c.read,["a"])
        self.assertEqual(self.sch.get(self.key)["runs"],1)
        self.assertFalse(self.sch.get(self.key)["enabled"])

    def test_timeout_after_collecting_comments_preserves_single_round_draft(self):
        c=self.case
        def timeout(request,deadline):
            if request["context"]["stage"]=="draft":raise model.ModelTimeout
            return c.provider.complete(request,deadline)
        res=self.sch.tick(lambda _:SimpleNamespace(complete=timeout))
        self.assertEqual(res["outcome"],"device_wait")
        self.assertIn("已读 1 条评论",res["reason"])
        self.assertIn("拟回复",res["reason"])
        self.next_slot()
        self.assertEqual(self.sch.tick(lambda _:c.provider)["outcome"],"done")
        self.assertEqual(c.read,["a"])
        self.assertEqual(self.sch.get(self.key)["sent_attempts"],0)

    def test_a_later_independent_overlay_can_offer_the_same_icon(self):
        p=popup.Product("test_ad_can_expire_or_be_dismissed_without_publishing")
        p.setUp()
        self.addCleanup(p.doCleanups)
        p.flow(popup.decide("icon-1","ad"))
        p.s.update(works=[dict(post=popup.base.POST,completed_pages=1,comments=[{}])],
                   attempts=0,round_count=1)
        p.flow(popup.decide("icon-1","ad"))
        self.assertNotIn("previous",p.b.provider.requests[-1]["context"])
        self.assertEqual([o[0] for o in p.radio.ops],["tap","tap"])


class Compatibility(Single):
    def test_restart_cannot_give_more_time_if_deadline_passed(self):
        self.abandon_draft()
        self.case.now[0]+=85
        self.sch.recover_abandoned_worker()
        self.assertFalse(self.sch.get(self.key)["enabled"])

    def test_spent_time_is_not_reset_by_offline_poll_pause_or_new_worker(self):
        c=self.case
        self.wait_at_read()
        self.next_slot()
        with patch.object(c.job.access,"target",side_effect=pub.AccessError("call","call")):
            self.assertEqual(self.sch.tick(lambda _:c.provider)["outcome"],"device_wait")
        self.sch.enable(self.key,False)
        c.now[0]+=2
        self.sch.enable(self.key,True,authorized=True,configuration=c.config)
        self.next_slot()
        resumed=self.sch.claim()
        self.assertEqual(resumed["public_seconds"],82)
        self.sch.finish(resumed,"done")
        with scheduler.database(c.root) as db:
            self.assertEqual(scheduler.public_spent(db,self.key),(0,0,0))

    def test_two_phones_keep_separate_public_budgets(self):
        f=leases.Lease()
        f.setUp()
        self.addCleanup(f.doCleanups)
        for key in ("a","b"):
            f.seed(key,phone=key,board=key,kind="public_review",runs=1)
        a,b=f.sch.claim("a"),f.sch.claim("b")
        f.now+=14
        a["public_actions"]=3
        self.assertEqual(f.sch.finish(a,"device_wait","offline")[0],"device_wait")
        self.assertEqual(f.sch.finish(b,"device_wait","offline")[0],"device_wait")
        f.now+=15
        self.assertEqual(f.sch.claim("a")["public_seconds"],76)
        self.assertEqual(f.sch.claim("b")["public_seconds"],90)

    def test_elapsed_time_and_multiple_interrupted_calls_accumulate(self):
        c=self.case
        self.wait_at_read()
        self.next_slot()
        run=self.sch.claim()
        self.assertEqual(run["public_seconds"],82)
        self.sch.reserve_call(run,0)
        c.now[0]+=7
        self.sch.finish(run,"device_wait","offline")
        self.next_slot()
        run=self.sch.claim()
        self.assertEqual(run["public_seconds"],75)
        with scheduler.database(c.root) as db:
            self.assertEqual(scheduler.public_spent(db,self.key),(2,0,15))

    def test_old_db_loads_with_unchanged_plan_and_zero_wait_budget(self):
        before=self.sch.get(self.key)
        with scheduler.database(self.case.root,True) as db:
            db.execute("DROP TABLE public_wait_budget")
        reopened=scheduler.Scheduler(self.case.root,clock=self.sch.clock)
        self.assertEqual(reopened.get(self.key),before)
        self.assertEqual(reopened.claim()["public_seconds"],90)

    def test_wait_inside_public_plan_does_not_enable_inbox_retries(self):
        f=leases.Lease()
        f.setUp()
        self.addCleanup(f.doCleanups)
        f.seed("inbox",runs=1)
        run=f.sch.claim()
        with scheduler.database(f.root,True) as db:
            db.execute("UPDATE occurrences SET used_calls=1 WHERE id=?",(run["id"],))
        self.assertEqual(f.sch.finish(run,"device_wait","offline")[0],"partial")
        self.assertFalse(f.sch.claim())


class Counterexamples(Single):
    def test_restart_with_inflight_hid_is_not_replayed(self):
        self.abandon_draft()
        doc=json.loads(self.case.path.read_text("utf8"))
        doc["flight"]="tap"
        pub.save(self.case.path,doc)
        self.sch.recover_abandoned_worker()
        self.assertFalse(self.sch.get(self.key)["enabled"])
        self.assertEqual(self.sch.get(self.key)["runs"],1)

    def test_restart_rejects_checkpoint_from_another_attempt(self):
        self.abandon_draft()
        doc=json.loads(self.case.path.read_text("utf8"))
        doc["worker_pass"][0]="different"
        pub.save(self.case.path,doc)
        self.sch.recover_abandoned_worker()
        self.assertFalse(self.sch.get(self.key)["enabled"])

    def test_restart_does_not_replay_an_outbound_reservation(self):
        run=self.abandon_draft()
        with scheduler.database(self.case.root,True) as db:
            db.execute("INSERT INTO send_grants VALUES(?,?,?,?,?,?,1)",("g",self.key,run["id"],"peer","rev","reserved"))
        self.sch.recover_abandoned_worker()
        self.assertEqual(self.sch.get(self.key)["send_status"],{"unknown":1})
        self.assertFalse(self.sch.get(self.key)["enabled"])

    def test_no_new_calls_from_multiple_waits(self):
        run=self.sch.claim()
        for _ in range(run["spec"]["max_calls"]-1):self.sch.reserve_call(run,0)
        self.assertEqual(self.sch.finish(run,"device_wait","offline")[0],"device_wait")
        self.next_slot()
        resumed=self.sch.claim()
        self.sch.reserve_call(resumed,0)
        with self.assertRaises(ValueError):self.sch.reserve_call(resumed,0)
        self.assertEqual(self.sch.finish(resumed,"device_wait","offline")[0],"partial")
        self.assertFalse(self.sch.get(self.key)["enabled"])

    def test_cannot_extend_elapsed_time_by_dropping_on_deadline(self):
        run=self.sch.claim()
        self.sch.reserve_call(run,0)
        self.case.now[0]+=90
        self.assertEqual(self.sch.finish(run,"device_wait","offline")[0],"partial")
        self.assertFalse(self.sch.get(self.key)["enabled"])

    def test_cancellation_and_late_worker_do_not_rearm_plan(self):
        self.wait_at_read()
        self.next_slot()
        run=self.sch.claim()
        self.sch.cancel(self.key)
        self.sch.finish(run,"device_wait","offline")
        self.assertEqual(self.sch.get(self.key)["state"],"cancelled")
        self.assertIsNone(self.sch.claim())
        with scheduler.database(self.case.root) as db:
            self.assertEqual(scheduler.public_spent(db,self.key),(0,0,0))

    def test_repeated_provider_failure_does_not_loop(self):
        def unavailable(request,deadline):
            raise model.ModelConnectionError("network")
        provider=SimpleNamespace(complete=unavailable)
        self.assertEqual(self.sch.tick(lambda _:provider)["outcome"],"device_wait")
        self.next_slot()
        self.assertEqual(self.sch.tick(lambda _:provider)["outcome"],"failed")
        self.assertFalse(self.sch.get(self.key)["enabled"])
        self.assertEqual(self.case.read,[])

    def test_auth_rejection_is_not_a_network_retry(self):
        def unauthorized(request,deadline):
            raise model.ModelConnectionError("auth")
        self.assertEqual(self.sch.tick(lambda _:SimpleNamespace(complete=unauthorized))["outcome"],"failed")
        self.assertFalse(self.sch.get(self.key)["enabled"])
        self.assertEqual(self.case.read,[])

    def test_uncertain_hid_does_not_get_a_continuation(self):
        def uncertain(job):
            job.state.update(flight="tap")
            raise pub.AccessError("offline","offline")
        with patch.object(pub.Review,"step",uncertain):
            self.assertEqual(self.sch.tick(lambda _:self.case.provider)["outcome"],"scope_changed")
        self.assertIsNone(self.sch.claim())
        self.assertEqual(json.loads(self.case.path.read_text("utf8"))["status"],"uncertain")

    def test_model_cannot_replace_source_or_revive_interrupted_plan(self):
        self.wait_at_read()
        self.next_slot()
        self.case.cfg["ble_navigation"]["port"]="COM1023"
        self.assertEqual(self.sch.tick(lambda _:self.case.provider)["outcome"],"scope_changed")
        self.assertEqual(self.case.read,["a"])
        self.assertIsNone(self.sch.claim())

    def test_no_repeat_after_page_counter_or_failed_item_only(self):
        p=popup.Product("test_ad_can_expire_or_be_dismissed_without_publishing")
        p.setUp()
        self.addCleanup(p.doCleanups)
        p.flow(popup.decide("icon-1","ad"))
        p.s.update(result_page=2,works=[dict(post=popup.base.POST,completed_pages=0,failure="unreadable")])
        changed=pub.replace(p.frame,controls=(("icon-4",(433,803)),))
        self.assertNotIn("icon-4",pub.obstacles.options(p.s,changed)["actions"])
        p.s["events"][0].pop("after_work",None)
        p.s.update(works=[dict(post=popup.base.POST,completed_pages=1)])
        self.assertNotIn("icon-4",pub.obstacles.options(p.s,changed)["actions"])
