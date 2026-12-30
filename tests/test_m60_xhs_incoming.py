"""XHS opt-in inbox, real scheduler with a stateful offline phone."""
from contextlib import ExitStack,contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch,Mock
import unittest

from phoneflow import social_private_once as social
from phoneflow.adapters import xhs_private_inbox as inbox
from phoneflow.assistant import mobile_agent,model,scheduler,codex_session,private_watch,xhs_incoming as incoming
from phoneflow.device.hid_control import Controller
from phoneflow.publishing import TargetUnavailable
from test_social_private_native import n,native_inbox
from test_m52_orchestrator import decision
import test_social_paged_pressure as paged


class XhsWatch(unittest.TestCase):
    def setup_watch(self,*,old=False,limit=3,policy="only new messages",media=False):
        st=ExitStack()
        self.addCleanup(st.close)
        root=Path(st.enter_context(TemporaryDirectory()))
        app,phone,peers=paged.PagedPressure.setup_case(self,root,st,"xhs",2)
        phone.hid=Mock(spec=Controller,link={"keyboard":"us"})
        phone.owner_stamp=7
        original=phone.layout
        def layout(**kw):
            tree=original(**kw)
            if phone.active.page=="inbox":
                box,title,w,h=inbox.native.inbox_parts(tree,inbox.XHS)
                for row in box.findall("node"):
                    t=title(row)
                    if t is None:continue
                    child=next(z for z in phone.children if z.name==inbox.label(t))
                    y=inbox.bounds(t)[3]
                    n(row[0],child.pkg,"android.widget.TextView",f"[221,{y}][929,{y+55}]",
                      "0_resource_name_obfuscated",text=child.rows[-1]["text"])
            return tree
        phone.layout=layout
        phone.children[1].unread=0
        with social.db(root,True) as c:c.execute("DELETE FROM consent")
        st.enter_context(patch("phoneflow.device.hid_profile.binding_scope",return_value={"hid_profile":"test"}))
        st.enter_context(patch("phoneflow.device.text_input.prepare_text",
                               side_effect=lambda ph,pkg,text,**kw:lambda *,verified_field:phone.write(text)))
        st.enter_context(patch.object(mobile_agent,"application",return_value=app))
        st.enter_context(patch.object(social.native,"contact_from_chat",side_effect=AssertionError("no profiles")))
        seen=[]
        def answer(req,deadline):
            seen.append(req["context"]["conversation"][-1]["text"])
            return decision(req,("conversation.draft",dict(text="好呀",grounded=False,auto_eligible=True)))
        st.enter_context(patch.object(codex_session.CodexDecision,"complete",side_effect=answer))
        clock=[1780000000]
        sch=scheduler.Scheduler(root,lambda:clock[0])
        auto=dict(targets=[],decider="codex_session",policy=policy,max_sends=limit,
                  xhs_incoming=dict(account=phone.account,owner_stamp=7,
                                    baseline=inbox.baseline(layout()) if old else {}))
        if media:auto["xhs_media"]=True
        p=sch.create_mobile_agent(root/"fake.toml","lab",["xhs"],{"interval_minutes":1,"max_calls":5},auto=auto)
        sch.enable(p["id"],True,authorized=True,configuration=model.load_settings(root))
        def tick():
            result=sch.tick(plan_id=p["id"])
            clock[0]+=60
            return result
        return root,phone,sch,p,tick,seen

    def test_continuous_replies_beyond_old_limits_then_stop(self):
        root,phone,sch,p,tick,seen=self.setup_watch(limit="until_stopped")
        for i in range(5):
            phone.active.reset_round("batch"+str(i),"text")
            phone.active.locked=False
            phone.active.awake=True
            result=tick()
            self.assertEqual(phone.sends,i+1,result)
        plan=sch.get(p["id"])
        self.assertTrue(plan["enabled"])
        self.assertIsNone(plan["end"])
        self.assertIsNone(plan["max_runs"])
        sch.cancel(p["id"])
        self.assertIsNone(tick())
        self.assertEqual(phone.sends,5)

    def test_continuation_keeps_gap_messages_and_same_account_only(self):
        root,phone,sch,p,tick,seen=self.setup_watch(old=True,limit=1)
        phone.active.rows.append(dict(actor="customer",kind="text",text="new"))
        phone.active.unread=2
        tick()
        self.assertEqual(sch.get(p["id"])["state"],"completed")
        phone.active.rows.append(dict(actor="customer",kind="text",text="after stop"))
        phone.active.unread=1
        watch=dict(account=phone.account,baseline=inbox.baseline(phone.layout()),owner_stamp=9)
        self.assertTrue(watch["baseline"])
        next_watch=private_watch.continue_inbox(sch,"lab",paged.BIND,watch)
        self.assertEqual(next_watch["baseline"],{})
        self.assertEqual(next_watch["owner_stamp"],9)
        for binding,account in ((paged.BIND,"different"),(dict(paged.BIND,device_id="other"),phone.account)):
            with self.assertRaises(ValueError):
                private_watch.continue_inbox(sch,"lab",binding,dict(watch,account=account))

    def test_continuous_does_not_change_finite_watches_or_retry_unknown(self):
        root,phone,sch,p,tick,seen=self.setup_watch(limit="until_stopped")
        phone.active.fail_send=True
        tick();tick()
        plan=sch.get(p["id"])
        self.assertEqual((phone.sends,plan["send_status"]),(1,{"unknown":1}))
        self.assertTrue(plan["enabled"])
        self.assertFalse(scheduler.until_stopped({"kind":"mobile_agent","platforms":["douyin"],"auto":plan["auto"]}))
        for args in (dict(platform="douyin",until_stopped=True),
                     dict(platform="xhs",until_stopped=True,max_sends=5),
                     dict(platform="xhs",until_stopped=True,minutes=3),
                     dict(platform="xhs",max_sends="until_stopped")):
            with self.assertRaises(ValueError):private_watch.create(root,"lab",authorized=True,**args)
        with self.assertRaises(PermissionError):
            private_watch.create(root,"lab",platform="xhs",until_stopped=True)

    def test_pause_resume_after_a_month_keeps_finite_lease(self):
        root,phone,sch,p,tick,seen=self.setup_watch(limit="until_stopped")
        now=sch.clock()
        sch.enable(p["id"],False)
        sch.clock=lambda:now+40*86400
        sch.enable(p["id"],True,authorized=True,configuration=model.load_settings(root))
        run=sch.claim(p["id"])
        self.assertTrue(sch.current(run))
        self.assertEqual(scheduler.run_seconds(run["spec"],sch.clock()),run["spec"]["seconds"])
        sch.clock=lambda:now+40*86400+700
        self.assertFalse(sch.current(run))
        sch.recover_abandoned_worker()
        self.assertEqual(sch.get(p["id"])["state"],"waiting")
        self.assertEqual(phone.sends,0)

    def test_recover_exact_written_draft_after_pause_once(self):
        root,phone,sch,p,tick,seen=self.setup_watch(limit="until_stopped")
        original=social.media.prepare_reply
        calls=[]
        def fail_before_click(*a,**kw):
            calls.append(True)
            if len(calls)==2:original(*a,**kw)
            raise TargetUnavailable
        with patch.object(social.media,"prepare_reply",side_effect=fail_before_click):
            tick();tick()
        self.assertEqual((phone.sends,len(calls)),(0,2))
        self.assertTrue(phone.draft)
        sch.enable(p["id"],False)
        sch.enable(p["id"],True,authorized=True,configuration=model.load_settings(root))
        result=tick()
        self.assertEqual((phone.sends,len(seen)),(1,1),result)
        self.assertEqual(sch.get(p["id"])["send_status"],{"submitted":1})

    def test_only_first_clipped_history_row_is_optional(self):
        before=social.media.signature([dict(actor=role,kind="text",text=str(i))
                for i,role in enumerate(("customer","operator","customer"))])
        cut=("unknown","unreadable","","","",False)
        self.assertEqual(social.media.snapshot_offset((cut,*before[1:]),before,own_draft=True,partial_head=True),0)
        for current in ((cut,before[2]),(cut,cut,before[2]),(cut,before[1],before[0])):
            with self.assertRaises(TargetUnavailable):
                social.media.snapshot_offset(current,before,own_draft=True,partial_head=True)

    def test_receipt_survives_clipped_top_only_with_prior_reply_and_original_turn(self):
        cut=("unknown","unreadable","","","",False)
        left=lambda text:("customer","text",text,"","",False)
        right=lambda text:("operator","text",text,"","",False)
        previous=(left("early"),right("reply"),left("new"))
        submitted=(cut,*previous[1:],right("sent"))
        self.assertEqual(social.media.receipt_index(submitted,previous,"sent",partial_head=True),3)
        for wrong in ((cut,left("new"),right("sent")),(cut,right("other"),left("new"),right("sent")),
                      (cut,right("reply"),left("changed"),right("sent"))):
            self.assertIsNone(social.media.receipt_index(wrong,previous,"sent",partial_head=True))

    def test_unconfirmed_return_to_inbox_only_reconciles_once(self):
        root,phone,sch,p,tick,seen=self.setup_watch(limit="until_stopped")
        with patch.object(social.media,"receipt_index",return_value=None):
            tick()
        self.assertEqual((phone.sends,phone.active.page),(1,"chat"))
        result=tick()
        self.assertEqual((phone.sends,phone.active.page),(1,"inbox"),result)
        self.assertFalse(incoming._queue(root,p["id"]))
        self.assertEqual(sch.get(p["id"])["send_status"],{"submitted":1})

    def test_one_missed_focus_retries_only_the_empty_field(self):
        root,phone,sch,p,tick,seen=self.setup_watch(limit="until_stopped")
        tap=phone.active.tap
        missed=[]
        def miss_once(x,y):
            if not missed and phone.active.page=="chat" and y>2450 and x<950:
                missed.append(True)
                return
            tap(x,y)
        phone.active.tap=miss_once
        result=tick()
        self.assertEqual((missed,phone.sends),([True],1),result)

    def test_missed_return_retains_late_message_without_resending(self):
        root,phone,sch,p,tick,seen=self.setup_watch(limit="until_stopped")
        tick()
        phone.active.page="chat"
        phone.active.rows.append(dict(actor="customer",kind="text",text="after reply"))
        result=tick()
        self.assertEqual((phone.active.page,phone.sends),("inbox",1),result)
        self.assertTrue(incoming._queue(root,p["id"]))
        result=tick()
        self.assertEqual((phone.sends,seen[-1]),(2,"after reply"),result)

    def test_missed_return_never_touches_human_draft(self):
        root,phone,sch,p,tick,seen=self.setup_watch(limit="until_stopped")
        tick()
        phone.active.page="chat"
        phone.active.draft="manual draft"
        result=tick()
        self.assertEqual((phone.active.page,phone.draft,phone.sends),("chat","manual draft",1),result)

    def test_reply_to_new_dm_without_registering_contact(self):
        root,phone,sch,p,tick,seen=self.setup_watch()
        text=phone.children[0].rows[-1]["text"]
        result=tick()
        self.assertEqual(seen,[text],result)
        self.assertEqual(phone.sends,1,result)
        self.assertTrue(phone.active.sent[0].endswith(social.TEST_MARKER))
        self.assertEqual(sch.get(p["id"])["send_status"],{"submitted":1})
        self.assertFalse(social.contacts(root,"xhs",paged.BIND))
        tick()
        self.assertEqual(phone.sends,1)

    def test_exclude_old_unread_and_respond_to_another_sender(self):
        root,phone,sch,p,tick,seen=self.setup_watch(old=True)
        tick()
        self.assertEqual((seen,phone.sends),([],0))
        phone.children[1].unread=1
        second=phone.children[1].rows[-1]["text"]
        result=tick()
        self.assertEqual(seen,[second],result)
        self.assertEqual([len(h.sent) for h in phone.children],[0,1])

    def test_two_unread_conversations_stay_separate(self):
        root,phone,sch,p,tick,seen=self.setup_watch()
        phone.children[1].unread=1
        expected=[h.rows[-1]["text"] for h in phone.children]
        tick();tick()
        self.assertEqual(seen,expected)
        self.assertEqual([len(h.sent) for h in phone.children],[1,1])
        self.assertEqual(sch.get(p["id"])["send_status"],{"submitted":2})

    def test_editor_is_focused_after_decoder_selection(self):
        root,phone,sch,p,tick,seen=self.setup_watch()
        phone.hid.link["keyboard"]="managed"
        states=[]
        @contextmanager
        def ime(p,link):
            states.append(p.active.focused)
            yield True
            states.append(bool(p.active.draft))
        with patch("phoneflow.device.hid_ime.selected_decoder",side_effect=ime):
            result=tick()
        self.assertEqual(states,[False,True],result)
        self.assertEqual(phone.sends,1)

    def test_unlabelled_back_is_left_of_avatar_never_the_avatar_itself(self):
        pkg=inbox.XHS.package
        tree,root,_,_=native_inbox(pkg)
        n(root,pkg,"android.widget.ImageView","[132,110][251,232]",click=True)
        self.assertIsNone(social.native.xhs_chat_back(tree))
        n(root,pkg,"android.widget.ImageView","[0,130][132,209]",click=True)
        self.assertEqual(social.native.xhs_chat_back(tree),(66,169))
        phone=Mock(hid=Mock(spec=Controller))
        phone.focused_component.return_value=(pkg,b"example.ChatActivity")
        social.native.leave_chat(phone,"xhs",tree)
        phone.tap.assert_called_once_with(66,169)
        phone.key.assert_not_called()
        phone.focused_component.return_value=(pkg,b"example.ProfileActivity")
        social.native.leave_chat(phone,"xhs",tree)
        phone.tap.assert_called_once_with(66,169)
        phone.key.assert_called_once_with("BACK")
        n(root,pkg,"android.widget.ImageView","[0,130][132,209]",click=True)
        self.assertIsNone(social.native.xhs_chat_back(tree))

    def test_pending_chat_is_not_a_list_when_keyboard_hides(self):
        root,phone,sch,p,tick,seen=self.setup_watch()
        entry=inbox.arrivals(phone.layout())[0]
        queue=incoming._queue(root,p["id"],entry=entry)
        phone.active.page="chat"
        result=incoming._resume(phone.layout(),queue)
        self.assertEqual(result[:2],(entry.name,None))

    def test_duplicate_titles_are_not_one_sender(self):
        root,phone,sch,p,tick,seen=self.setup_watch()
        phone.children[1].name=phone.children[0].name
        phone.children[1].unread=1
        tick()
        self.assertEqual((phone.sends,seen), (0,[]))

    def test_initial_unread_can_receive_a_fresh_turn(self):
        root,phone,sch,p,tick,seen=self.setup_watch(old=True)
        phone.active.rows.append(dict(actor="customer",kind="text",text="new"))
        phone.active.unread=2
        tick()
        self.assertEqual((phone.sends,seen),(1,["new"]))

    def append_during_send(self,phone,message):
        tap=phone.active.tap
        def deliver(x,y):
            before=phone.sends
            tap(x,y)
            if before==0 and phone.sends==1:
                phone.active.rows.append(dict(actor="customer",kind="text",text=message))
        phone.active.tap=deliver

    def test_reply_arrives_while_chat_is_open_no_new_badge(self):
        root,phone,sch,p,tick,seen=self.setup_watch()
        self.append_during_send(phone,"following up")
        first=tick()
        self.assertEqual((phone.sends,phone.active.unread),(1,0),first)
        second=tick()
        self.assertEqual((phone.sends,seen[-1]),(2,"following up"),second)
        tick()
        self.assertEqual(phone.sends,2)
        self.assertFalse(incoming._queue(root,p["id"]))

    def test_identical_followup_needs_the_outgoing_bubble_in_the_same_thread(self):
        root,phone,sch,p,tick,seen=self.setup_watch()
        initial=phone.active.rows[-1]["text"]
        self.append_during_send(phone,initial)
        tick()
        phone.active.rows[-2]["text"]="not our response"
        tick()
        self.assertEqual((phone.sends,seen),(1,[initial]))

    def test_return_from_human_control_does_not_resume_on_another_account(self):
        root,phone,sch,p,tick,seen=self.setup_watch()
        entry=inbox.arrivals(phone.layout())[0]
        incoming._queue(root,p["id"],entry=entry)
        phone.owner_stamp+=1
        with patch.object(social.native,"own_inbox",return_value=("another",phone.layout())) as identity:
            tick()
        identity.assert_called_once()
        self.assertEqual((phone.sends,seen),(0,[]))

    def test_changed_turn_and_unexpected_recipient_are_not_authorizations(self):
        root,phone,sch,p,tick,seen=self.setup_watch()
        entry=inbox.arrivals(phone.layout())[0]
        phone.active.page="chat"
        phone.active.rows[-1]["text"]="different"
        with self.assertRaises(TargetUnavailable):inbox.verify_turn(phone.layout(),entry)
        self.assertFalse(incoming.claimed({"spec":{}},"other","source"))
        self.assertEqual(phone.sends,0)

    def test_wrong_platform_and_unbound_input_rejected(self):
        watch=dict(targets=[],policy="ok",decider="codex_session",max_sends=1,
                   xhs_incoming=dict(account="a",owner_stamp=1,baseline={}))
        for bound in ({"contacts":{"xhs":[]}},{"contacts":{"douyin":[]},"hid_profile":"h"},
                      {"contacts":{"xhs":[],"douyin":[]},"hid_profile":"h"}):
            with self.assertRaises(ValueError):mobile_agent.normalize_auto(bound,watch)
        with self.assertRaises(ValueError):
            mobile_agent.normalize_auto({"contacts":{"xhs":[]},"hid_profile":"h"},dict(watch,targets=["any"]))

    def test_unknown_send_never_repeated(self):
        root,phone,sch,p,tick,seen=self.setup_watch()
        phone.active.fail_send=True
        tick();tick()
        self.assertEqual(phone.sends,1)
        self.assertEqual(sch.get(p["id"])["send_status"],{"unknown":1})
