"""Public-plan continuation, offline with the real scheduler and simulated HID."""
import json
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from phoneflow.assistant import dispatch, public_continuation as resume, public_review as pub, scheduler
from phoneflow.device import human_priority
from tests import (test_m65_auto as queue, test_m69_public_search as search,
                   test_m76_public_wait as waits, test_m81_integration as integrated)


def running(test, cls):
    c = cls()
    c.setUp()
    test.addCleanup(c.doCleanups)
    return c


def listing(test):
    c = running(test, search.Fixture)
    c.no_cards()
    c.job.app.result_sort.return_value = None
    c.job.settings["device"] = {"driver": "cast"}
    c.job.scheduled = True
    c.s.update(stage="choose", attempts=4, candidates=[dict(ref="obsolete")])
    return c


def pair(test):
    c = running(test, queue.Lease)
    for name, app in (("first", "xhs"), ("second", "douyin")):
        spec = c.seed(name, kind="public_review", app=app, runs=1)
        spec.update(review={}, physical_key="one", binding=spec["bound"]["binding"], persona="original", hardware="same")
        with scheduler.database(c.root, True) as db:
            db.execute("UPDATE plans SET spec=? WHERE id=?", (scheduler.encode(spec), name))
    return c


def transfer(test):
    c = pair(test)
    first = c.sch.claim("first")
    test.assertTrue(dispatch.peer(c.sch, first))
    first["public_exit"] = ("a"*64, 70, c.now)
    c.sch.finish(first, "done")
    return c


def outgoing():
    p = integrated.public_page()
    p.owner_state = Mock()
    p.owner_state.was_human.return_value = False
    p.owner_stamp = 1
    p._hid_modal_hint = False
    p.state.return_value = dict(package=p.foreground()[0], activity=p.foreground()[1],
        public_window=17, human=False, locked=False, call=False, primary=True, awake=True,
        dialog_scope=1, ime_top=0, touch=5, width=1080, height=2340, rotation=0,
        cast_health=dict(seconds=90, bindings=1, reader_returns=0))
    job = SimpleNamespace(phone=p, state=dict(stage="launch"), scheduled=True, platform="douyin",
        package=human_priority.APPS["douyin"], check_binding=Mock(), trace=Mock(),
        active=lambda: True, current=lambda: True)
    return job, ("xhs", *resume.evidence(p, "xhs"), 100)


class Product(TestCase):
    def test_choice_is_rebuilt_from_current_exact_query_without_typing_again(self):
        c = listing(self)
        self.assertTrue(resume.defer(c.job, "recovery_limit"))
        self.assertEqual((c.s["stage"], c.s["attempts"], c.s["candidates"]), ("results", 0, []))
        c.job.app.visible = {"new": (dict(ref="new", title="test", author_name="sample"), None)}
        self.assertTrue(c.job.recover_result_entry())
        self.assertEqual([r["ref"] for r in c.s["candidates"]], ["new"])
        self.assertEqual(c.s["stage"], "choose")
        self.assertEqual(c.s["actions"], 0)
        self.assertFalse(c.s.get("resume_results"))
        self.assertEqual([e["event"] for e in c.s["events"]][-2:], ["deferred_step", "resume_query"])

    def test_one_run_worker_restarts_between_selection_and_comments(self):
        w = running(self, waits.Single)
        c = w.case
        c.cfg["device"] = {"driver": "cast"}
        original = pub.Review.step
        def stall(job):
            if job.state["stage"] == "read":
                c.now[0] += 7
                raise pub.LinkError("recovery_limit")
            return original(job)
        with patch.object(pub.Review, "step", stall):
            r = w.sch.tick(lambda _: c.provider)
        self.assertEqual(r["outcome"], "device_wait")
        self.assertEqual(w.sch.get(w.key)["runs"], 0)
        saved = json.loads(c.path.read_bytes())
        self.assertEqual(w.sch.get(w.key)["next"], c.now[0]+3)
        with scheduler.database(c.root) as db:
            self.assertEqual(scheduler.public_spent(db, w.key), (1, 0, 7))
        w.next_slot()
        self.assertEqual(w.sch.tick(lambda _: c.provider)["outcome"], "done")
        after = json.loads(c.path.read_bytes())
        self.assertEqual((after["id"], after["plan"]), (saved["id"], w.key))
        self.assertEqual((len(after["drafts"]), after["sent"], c.read), (1, 0, ["a"]))
        self.assertEqual(w.sch.get(w.key)["runs"], 1)

    def test_peer_waits_for_original_then_single_claim_takes_receipt(self):
        c = pair(self)
        first = c.sch.claim("first")
        first["public_resume"] = True
        c.sch.finish(first, "device_wait")
        self.assertIsNone(c.sch.claim("second"))
        c.now += 3
        sch = scheduler.Scheduler(c.root, clock=lambda: c.now)
        first = sch.claim()
        self.assertEqual(first["plan"], "first")
        self.assertTrue(dispatch.peer(sch, first))
        first["public_exit"] = ("a"*64, 70, c.now)
        sch.finish(first, "done")
        second = sch.claim("second")
        self.assertEqual(second["public_transfer"], ("xhs", "a"*64, 70, c.now))
        sch.finish(second, "device_wait")
        c.now += 15
        self.assertNotIn("public_transfer", sch.claim("second"))

    def test_unchanged_foreground_only_uses_alternate_system_action(self):
        job, record = outgoing()
        resume.recover_transfer(job, record, lambda: 101)
        job.phone.hid.run.assert_called_once()
        self.assertEqual(job.phone.hid.run.call_args.args[0][0], pub.hid.Operation("key", "HOME"))
        self.assertEqual(job.phone.hid.run.call_args.kwargs["_origin"], job.phone.foreground.return_value)
        job.phone.layout.assert_not_called()
        job.phone.hid.pointer.assert_not_called()
        self.assertEqual(job.phone.hid.target.call_args.args, (job.package,))
        job.trace.assert_called_once_with("recover_handoff", action="home")


class Compatibility(TestCase):
    def test_one_reconnect_slot_keeps_first_turn_but_idle_polling_releases_it(self):
        c = pair(self)
        j = listing(self).job
        j.state["actions"] = 2
        first = c.sch.claim("first")
        first["public_pending"] = resume.pending(j, "offline", 1, 0)
        c.sch.finish(first, "device_wait")
        self.assertIsNone(c.sch.claim("second"))
        c.now += 15
        first = c.sch.claim()
        self.assertEqual(first["plan"], "first")
        first["public_pending"] = resume.pending(j, "offline", 2, 0)
        c.sch.finish(first, "device_wait")
        self.assertEqual(c.sch.claim()["plan"], "second")
        for reason in ("human", "manual", "call", "locked"):
            self.assertFalse(resume.pending(j, reason, 0, 0))

    def test_short_hold_does_not_lock_radio_or_another_phone(self):
        c = pair(self)
        first = c.sch.claim("first")
        first["public_resume"] = True
        c.sch.finish(first, "device_wait")
        c.seed("other", phone="two", board="a", kind="public_review")
        self.assertEqual(c.sch.claim()["plan"], "other")

    def test_legacy_route_does_not_get_new_gesture_or_short_wait(self):
        c = listing(self)
        for d in ({}, {"driver": "adb"}):
            c.job.settings["device"] = d
            self.assertFalse(resume.defer(c.job, "scene_changed"))
        job, record = outgoing()
        job.phone.cast_only = False
        resume.recover_transfer(job, record, lambda: 100)
        job.phone.hid.run.assert_not_called()

    def test_no_cards_still_goes_through_the_regular_decision_provider(self):
        c = listing(self)
        self.assertTrue(resume.defer(c.job, "scene_changed"))
        self.assertTrue(c.job.recover_result_entry())
        self.assertEqual(c.s["stage"], "more")
        self.assertEqual(c.s["keyword"], search.NEW)
        self.assertEqual(c.s["calls"], 1)

    def test_reenable_and_paused_source_release_the_short_hold(self):
        c = pair(self)
        run = c.sch.claim("first")
        run["public_resume"] = True
        c.sch.finish(run, "device_wait")
        c.sch.enable("first", False)
        self.assertEqual(c.sch.claim()["plan"], "second")

    def test_refresh_is_bounded_by_progress_and_never_refreshes_call_limit(self):
        c = listing(self)
        c.s.update(call_limit=5, calls=4)
        self.assertTrue(resume.defer(c.job, "model_deferred"))
        self.assertFalse(resume.defer(c.job, "scene_changed"))
        c.s.update(stage="choose", attempts=5)
        self.assertFalse(resume.defer(c.job, "recovery_limit"))
        c.s.update(result_page=2)
        self.assertTrue(resume.defer(c.job, "recovery_limit"))
        self.assertEqual((c.s["calls"], c.s["call_limit"]), (4, 5))


class Counterexamples(TestCase):
    def test_no_outstanding_action_ambiguous_scope_or_budget_can_retry(self):
        c = listing(self)
        for delta in (dict(stage="open"), dict(stage="field"), dict(flight="tap"), dict(sent=1),
                      dict(status="uncertain"), dict(unpressed_query="q"), dict(permission_pending="x"),
                      dict(post={"ref": "x"}), dict(calls=c.s["call_limit"]), dict(stage="read")):
            with self.subTest(delta=delta), patch.dict(c.s, delta):
                self.assertFalse(resume.defer(c.job, "recovery_limit"))
        for reason in ("wrong_phone", "manual", "hid_unknown", "existing_editor", "scope_changed"):
            self.assertFalse(resume.defer(c.job, reason))
        self.assertNotIn("deferred_steps", c.s)

    def test_human_overlay_lock_ime_activity_rotation_and_session_change_veto_home(self):
        for delta in (dict(touch=6), dict(human=True), dict(call=True), dict(locked=True),
                      dict(dialog_scope=0), dict(app_layer=1), dict(ime_top=-1), dict(rotation=1),
                      dict(awake=False), dict(public_window=18), dict(activity="other"),
                      dict(permission_window={"id":1}), dict(cast_health={"seconds":1})):
            with self.subTest(delta=delta):
                job, record = outgoing()
                job.phone.state.return_value.update(delta)
                resume.recover_transfer(job, record, lambda: 100)
                job.phone.hid.run.assert_not_called()

    def test_worker_stopped_or_origin_gone_cannot_issue_home(self):
        for change in ("stop", "cancel", "user", "expired", "new_app", "editor", "restart"):
            job, record = outgoing()
            p = job.phone
            if change == "stop": job.active = lambda: False
            if change == "cancel": job.current = lambda: False
            if change == "user": p.owner_state.was_human.return_value = True
            if change == "new_app": p.foreground.return_value = ("other", "any")
            if change == "editor": p.keyboard_visible.return_value = True
            if change == "restart": p.state.return_value["cast_health"]["bindings"] += 1
            resume.recover_transfer(job, record, lambda: 221 if change=="expired" else 100)
            p.hid.run.assert_not_called()

    def test_touch_arriving_after_first_check_cancels_action(self):
        job, record = outgoing()
        job.phone.guard_call.side_effect = lambda **_: job.phone.state.return_value.update(touch=10)
        resume.recover_transfer(job, record, lambda: 100)
        job.phone.hid.run.assert_not_called()

    def test_invalid_epoch_lane_device_or_consumed_occurrence_cannot_transfer(self):
        for delta in ("source", "target", "lane", "hardware", "expiry", "last_run", "persona"):
            with self.subTest(delta=delta):
                c = transfer(self)
                with scheduler.database(c.root, True) as db:
                    if delta in ("source", "target"):
                        db.execute("UPDATE plans SET epoch=epoch+1 WHERE id=?",
                                   ("first" if delta=="source" else "second",))
                    elif delta=="last_run":
                        db.execute("UPDATE plans SET last_run=NULL WHERE id='first'")
                    elif delta=="expiry":
                        db.execute("UPDATE public_turns SET expires=?", (c.now,))
                    else:
                        spec = json.loads(db.execute("SELECT spec FROM plans WHERE id='first'").fetchone()[0])
                        if delta=="lane":
                            spec.update(esp32_peer="1"*24, esp32_phone="2"*64)
                        else:
                            spec[delta]="other"
                        db.execute("UPDATE plans SET spec=? WHERE id='first'", (scheduler.encode(spec),))
                self.assertNotIn("public_transfer", c.sch.claim("second"))

    def test_no_scope_transfer_for_unacknowledged_or_incomplete_source(self):
        for outcome in ("done", "partial", "scope_changed"):
            c = pair(self)
            first = c.sch.claim("first")
            self.assertTrue(dispatch.peer(c.sch, first))
            if outcome!="done":
                first["public_exit"] = ("a"*64, 70, c.now)
            c.sch.finish(first, outcome)
            self.assertNotIn("public_transfer", c.sch.claim("second"))
