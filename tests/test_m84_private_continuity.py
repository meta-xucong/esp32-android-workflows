import json
"""End-to-end scheduler regressions for late cast evidence, never live phones."""
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from phoneflow import social_media_reply as media
from phoneflow.adapters import social_inbox_visual as visual, xhs_private_inbox as inbox
from phoneflow.assistant import xhs_incoming as incoming
import test_m60_xhs_incoming as base
import test_m61_xhs_media as platform_media


class Cases(unittest.TestCase):
    setup_watch=base.XhsWatch.setup_watch
    append_during_send=base.XhsWatch.append_during_send

    def first_frame_late(self,tick):
        actual=media.receipt_index
        first=True
        def delayed(*args,**kwargs):
            nonlocal first
            if first:
                first=False
                return None
            return actual(*args,**kwargs)
        with patch.object(media,"receipt_index",side_effect=delayed):
            return tick()

    def stale_list(self,phone):
        current=phone.layout()
        phone.active.unread=0
        def refresh(p,tree,spec,targets,guard,progress):
            self.assertEqual(spec,inbox.XHS)
            guard()
            self.assertFalse(inbox.arrivals(tree))
            p.active.unread=1
            return visual.Observation(current,"badge")
        phone.power=lambda:SimpleNamespace(status="ready")
        phone.cast_only=True
        return patch.object(visual,"refresh_idle",side_effect=refresh)


class Product(Cases):
    def test_native_files_before_independent_text(self):
        root,ph,sch,plan,tick,seen=self.setup_watch()
        ph.active.rows[-1]=dict(actor="customer",kind="direct",text="文件消息：one.pdf")
        scope=("xhs",sch.spec(plan["id"])["identity"],ph.account,inbox.Arrival(ph.active.name,1,"",None).thread)
        first=tick()
        held=media.get_pending(root,scope)
        self.assertTrue(held and held["status"]=="media_review",first)
        ph.active.rows.append(dict(actor="customer",kind="direct",text="文件消息：two.pdf"))
        ph.active.unread=1
        second=tick()
        after=media.get_pending(root,scope)
        self.assertEqual((ph.sends,seen,after["source"]),(0,[],held["source"]))
        self.assertIn("file_checkpoint",json.loads(after["evidence"]),second)
        ph.active.rows.append(dict(actor="customer",kind="text",text="other question"))
        ph.active.unread=1
        def independent(req,deadline):
            seen.append(req["context"]["conversation"][-1]["text"])
            self.assertNotIn(".pdf",str(req))
            return base.decision(req,("conversation.draft",dict(text="OK",grounded=False,
                                  auto_eligible=True,independent_text=True)))
        with patch.object(base.codex_session.CodexDecision,"complete",side_effect=independent):
            result=tick()
            tick()
        self.assertEqual((seen,ph.sends),(["other question"],1),result)
        self.assertEqual(media.get_pending(root,scope)["source"],held["source"])

    def test_pending_image_precedes_a_new_badge(self):
        root,ph,sch,plan,tick,seen=self.setup_watch(media=True)
        self.append_during_send(ph,"图片消息")
        tap=ph.active.tap
        def deliver(x,y):
            tap(x,y)
            if ph.active.rows[-1]["text"]=="图片消息":ph.active.rows[-1]["kind"]="direct"
        ph.active.tap=deliver
        tick()
        ph.active.rows.append(dict(actor="customer",kind="text",text="what is this"))
        ph.active.unread=1
        with patch("phoneflow.assistant.private_media.Preview",side_effect=lambda provider,*a,**kw:provider) as preview:
            result=tick()
        self.assertEqual(ph.sends,2,result)
        preview.assert_called_once()
        self.assertEqual([r["kind"] for r in preview.call_args.args[3]],["image","text"])

    def test_late_bubble_with_two_new_messages(self):
        root,ph,sch,plan,tick,seen=self.setup_watch()
        self.append_during_send(ph,"next question")
        self.first_frame_late(tick)
        self.assertEqual((ph.sends,ph.active.page),(1,"inbox"))
        self.assertTrue(incoming._queue(root,plan["id"]))
        ph.active.rows.append(dict(actor="customer",kind="text",text="more detail"))
        ph.active.unread=1
        tick()
        self.assertEqual((ph.sends,seen[-1]),(2,"more detail"))
        tick()
        self.assertEqual(ph.sends,2)

    def test_visual_refresh_runs_in_actual_xhs_watch(self):
        root,ph,sch,plan,tick,seen=self.setup_watch(media=True)
        with self.stale_list(ph) as refresh:
            result=tick()
            refresh.assert_called_once()
        self.assertEqual((ph.sends,len(seen)),(1,1),result)


class Compatibility(Cases):
    def test_last_slot_not_spent_on_failure_before_click(self):
        root,ph,sch,plan,tick,seen=self.setup_watch(limit=1)
        with patch.object(media,"prepare_reply",side_effect=base.TargetUnavailable):
            tick()
        self.assertEqual(sch.get(plan["id"])["send_status"],{"not_submitted":1})
        self.assertTrue(sch.get(plan["id"])["enabled"])
        tick()
        self.assertEqual((ph.sends,len(seen)),(1,1))
        self.assertEqual(sch.get(plan["id"])["send_status"],{"submitted":1})
        self.assertFalse(sch.get(plan["id"])["enabled"])


    def test_previous_version_left_submitted_and_no_queue(self):
        root,ph,sch,plan,tick,seen=self.setup_watch()
        tick()
        with media.state(root,True) as db:
            self.assertEqual(db.execute("UPDATE pending SET status='submitted' WHERE status='confirmed'").rowcount,1)
        self.assertFalse(incoming._queue(root,plan["id"]))
        ph.active.rows.append(dict(actor="customer",kind="text",text="add one"))
        ph.active.unread=1
        result=tick()
        self.assertEqual((ph.sends,seen[-1]),(2,"add one"),result)
        tick()
        self.assertEqual(ph.sends,2)

    def test_cast_no_visual_needed_if_native_unread(self):
        _,ph,_,_,tick,_=self.setup_watch()
        ph.power=lambda:SimpleNamespace(status="ready")
        ph.cast_only=True
        with patch.object(visual,"refresh_idle",side_effect=AssertionError("unnecessary visual")):
            result=tick()
        self.assertEqual(ph.sends,1,result)


class Counterexamples(Cases):
    def test_sticker_and_stale_badge_after_history_cropped(self):
        ph,sch,plan,tick,stages,sent=platform_media.Media.fixture(self,kind="sticker")
        tick()
        self.assertEqual(sent,["sticker"])
        self.assertGreater(len(ph.active.rows),1)
        ph.active.rows.pop(0)
        ph.active.unread=1
        tick()
        self.assertEqual((sent,ph.sends),(["sticker"],0))
        self.assertEqual(sch.get(plan["id"])["send_status"],{"submitted":1})

    def test_changed_outgoing_or_unknown_does_not_admit_new_turn(self):
        for status in ("submitted","unknown","submitting"):
            with self.subTest(status=status):
                root,ph,sch,plan,tick,seen=self.setup_watch()
                tick()
                with media.state(root,True) as db:
                    db.execute("UPDATE pending SET status=?",(status,))
                if status=="submitted":
                    ph.active.rows[-1]["text"]="someone else"
                ph.active.rows.append(dict(actor="customer",kind="text",text="new"))
                ph.active.unread=1
                tick()
                self.assertEqual((ph.sends,len(seen)),(1,1))

    def test_refresh_is_not_an_arrival(self):
        root,ph,sch,plan,tick,seen=self.setup_watch(old=True)
        with self.stale_list(ph) as refresh:
            tick()
            refresh.assert_called_once()
        self.assertEqual((ph.sends,seen),(0,[]))


class Bursts(Cases):
    def test_old_customer_suffix_after_confirmed_is_not_new(self):
        root,ph,sch,plan,tick,seen=self.setup_watch()
        old=ph.active.rows[:]
        tick()
        self.assertEqual(ph.sends,1)
        ph.active.rows=old[-1:]
        ph.active.unread=1
        tick()
        self.assertEqual((ph.sends,len(seen)),(1,1))

    def test_identical_message_after_actual_reply_is_new(self):
        root,ph,sch,plan,tick,seen=self.setup_watch()
        ph.active.rows=ph.active.rows[-1:]
        old=ph.active.rows[-1]
        tick()
        ph.active.rows.append(dict(old))
        ph.active.unread=1
        tick()
        self.assertEqual((ph.sends,len(seen)),(2,2))

    def test_scroll_as_question_arrives(self):
        root,ph,sch,plan,tick,seen=self.setup_watch()
        def more(req,deadline):
            ph.active.rows.pop(0)
            ph.active.rows.append(dict(actor="customer",kind="text",text="actual request"))
            ph.active.unread=0
            return base.decision(req,("conversation.draft",dict(text="stale",grounded=False,auto_eligible=True)))
        with patch.object(base.codex_session.CodexDecision,"complete",side_effect=more):tick()
        self.assertEqual(ph.sends,0)
        result=tick()
        self.assertEqual((ph.sends,seen),(1,["actual request"]),result)

    def test_append_during_model_never_uses_stale_answer(self):
        root,ph,sch,plan,tick,seen=self.setup_watch()
        def more(req,deadline):
            ph.active.rows.append(dict(actor="customer",kind="text",text="one more"))
            ph.active.unread=0
            return base.decision(req,("conversation.draft",dict(text="stale",grounded=False,auto_eligible=True)))
        with patch.object(base.codex_session.CodexDecision,"complete",side_effect=more):
            tick()
        self.assertEqual(ph.sends,0)
        result=tick()
        self.assertEqual((ph.sends,seen),(1,["one more"]),result)

    def test_unverified_attachment_then_new_independent_text(self):
        self.held_and_followup(late=False)

    def test_unverified_attachment_and_late_child_receipt(self):
        self.held_and_followup(late=True)

    def test_followup_arrives_after_child_confirmation(self):
        self.held_and_followup(late=False,on_exit=True)

    def test_file_consumed_without_badge_on_exit_then_new_independent_text(self):
        self.held_and_followup(late=False,on_exit=True,with_file=True)

    def held_and_followup(self,late,on_exit=False,with_file=False):
        root,ph,sch,plan,tick,seen=self.setup_watch()
        ph.active.rows[-1]=dict(actor="customer",kind="direct",text="文件消息：示例.pdf")
        # This entry is already verified and held for separate media review.
        ph.active.page="chat"
        rows,_=incoming.pn.observed_rows(ph.layout(),ph.active.name,inbox.XHS)
        ph.active.page="inbox"
        ph.active.rows.append(dict(actor="customer",kind="text",text="other question"))
        scope=("xhs",sch.spec(plan["id"])["identity"],ph.account,inbox.Arrival(ph.active.name,1,"",None).thread)
        src=json.dumps(media.signature(rows),ensure_ascii=False,separators=(",",":"))
        media.remember_unread(root,scope,1,identity_verified=True)
        media.mark(root,scope,"media_review",src,'{"reason":"unverified_content"}')
        if on_exit:
            from phoneflow import social_followup_dispatch as pub
            original=pub.dispatch
            def deliver(*args,**kw):
                receipt=original(*args,**kw)
                if ph.sends==1:
                    ph.active.rows.append(dict(actor="customer",kind="direct",text="文件消息：new.pdf") if with_file
                                          else dict(actor="customer",kind="text",text="next question"))
                return receipt
            self.enterContext(patch.object(pub,"dispatch",side_effect=deliver))
        else:self.append_during_send(ph,"next question")
        def independent(req,deadline):
            seen.append(req["context"]["conversation"][-1]["text"])
            return base.decision(req,("conversation.draft",dict(text="OK",grounded=False,
                                  auto_eligible=True,independent_text=True)))
        with patch.object(base.codex_session.CodexDecision,"complete",side_effect=independent):
            result=self.first_frame_late(tick) if late else tick()
            self.assertNotEqual(result["outcome"],"failed",result)
            self.assertEqual(ph.sends,1,result)
            if late:
                self.assertEqual(sch.get(plan["id"])["send_status"],{"submitted":1})
                tick()
                self.assertEqual(ph.sends,1)
            if with_file:
                self.assertFalse(ph.active.unread)
                saved=tick()
                self.assertIn("file_checkpoint",json.loads(media.get_pending(root,scope)["evidence"]),saved)
                self.assertEqual(ph.sends,1)
                ph.active.rows.append(dict(actor="customer",kind="text",text="next question"))
                ph.active.unread=1
            result=tick()
            tick()
        self.assertEqual(seen,["other question","next question"],result)
        self.assertEqual(ph.sends,2,result)
        self.assertEqual(media.get_pending(root,scope)["status"],"media_review")
        self.assertEqual(media.get_pending(root,scope)["source"],src)

    def test_image_draft_is_not_retyped(self):
        root,ph,sch,plan,tick,seen=self.setup_watch(media=True)
        ph.active.rows[-1]=dict(actor="customer",kind="direct",text="图片消息")
        original=media.prepare_reply
        def fail(*a,**kw):
            original(*a,**kw)
            raise base.TargetUnavailable
        with patch("phoneflow.assistant.private_media.Preview",side_effect=lambda provider,*a,**kw:provider),\
             patch.object(media,"prepare_reply",side_effect=fail):
            result=tick()
        self.assertTrue(ph.draft,result)
        with patch("phoneflow.device.text_input.prepare_text",side_effect=AssertionError("second write")):
            result=tick()
        self.assertEqual((ph.sends,len(seen)),(1,1),result)

    def test_no_infinite_retry_at_last_slot(self):
        root,ph,sch,plan,tick,seen=self.setup_watch(limit=1)
        with patch.object(media,"prepare_reply",side_effect=base.TargetUnavailable) as fail:
            tick();tick();tick()
        self.assertLessEqual(fail.call_count,2)
        self.assertFalse(sch.get(plan["id"])["enabled"])
        self.assertEqual(ph.sends,0)
