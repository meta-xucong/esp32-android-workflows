"""M65. Offline only. Synthetic phones, isolated SQLite files and a radio double."""
from dataclasses import replace
from contextlib import nullcontext
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
from unittest import TestCase
from unittest.mock import Mock,patch

from phoneflow.assistant import (codex_session,dispatch,mobile_agent,model,private_watch,
    public_plan,public_review as pub,scheduler,xhs_incoming)
from phoneflow.assistant.recovery_history import History
from phoneflow.assistant import hid_setup,hid_onboarding
from phoneflow.assistant.thread_context import ThreadContext
from phoneflow.device import ble_navigation as ble,hid_cursor as cursor,hid_calibration as cal,hid_progress
from phoneflow.publishing import TargetUnavailable
from tests import test_m57_public as public,test_m64_motion as motion,test_m60_xhs_incoming as xhs


def peer(name,*,account="me",key=None,alias="lab",held=False):
    return NS(name=name,account=account,contact=key or name,alias=alias,enabled=True,held=held,
              scope=("douyin",alias,account,key or name),epoch="consent")


def bubble(actor,text):
    return (actor,"text",text,"","",False)


class Lease(TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.now=1800000000
        self.sch=scheduler.Scheduler(self.root,lambda:self.now)

    def seed(self,name,*,phone="one",board="a",app="douyin",kind="mobile_agent",offset=0,runs=8):
        b=dict(device_id=phone,stable=True,revision=1)
        bound=dict(physical_key=phone,binding=b,hid_profile="profile")
        spec=dict(scheduler.params(dict(interval_minutes=1,max_runs=runs),self.now-600),
            device=phone,name=name,platforms=[app],kind=kind,esp32_board=board*64,identity=phone,
            task=None,mode="esp32",bound=bound,auto={"decider":"codex_session"} if kind=="mobile_agent" else None)
        with scheduler.database(self.root,True) as db:
            db.execute("INSERT INTO plans(id,enabled,epoch,due,state,resource,spec) VALUES(?,1,1,?,'waiting',?,?)",
                       (name,self.now+offset,"mobile-agent/"+phone,scheduler.encode(spec)))
        return spec

    def switch_fixture(self,*,change=None,partial=False,operation="switch",busy=False,attached=False):
        from phoneflow.__main__ import parse_args
        args=parse_args(["ble-device","--configured","--device","new","--work-dir",str(self.root),operation])
        first=dict(v=3,ext=1,board="001122334455",boot=10,ttl=900,window=2,bonds=2,link=11,held=0,
                   count=7,adv=0,cached=1,paired=1,mw=0,kw=0,mouse=0,keys=0)
        link=dict(board_sha256=ble.fingerprint(first),phone_sha256=hid_setup.sha256(b"new-id").hexdigest())
        target=("new",None,dict(ble_navigation=link))
        phone=Mock()
        address=ble.address(first)
        bluetooth=("enabled: true\naddress: 08:10:12:00:01:02\nBonded devices:\n  "
                   +address+" [ LE ] PhoneFlow Bench Pointer\n").encode()
        def read(*argv):
            return {("getprop","ro.serialno"):b"new-id",("dumpsys","bluetooth_manager"):bluetooth,
                    ("dumpsys","input"):address.encode() if partial else b"no devices"}[argv]
        phone.shell.side_effect=read
        ctl=Mock()
        ctl._connect.side_effect=([first] if attached else [ble.LinkError("input_identity_missing"),first])
        access=Mock()
        access.target.side_effect=lambda *a,**kw:nullcontext((phone,{}))
        wire=Mock()
        wire.write.side_effect=len
        profiles={link["phone_sha256"]:target}
        if busy:
            spec=self.seed("other")
            spec["esp32_board"]=link["board_sha256"]
            with scheduler.database(self.root,True) as db:
                db.execute("UPDATE plans SET spec=?",(scheduler.encode(spec),))
        states=[first,dict(first,**(change or {})),dict(first,paired=0,window=0,resume=1)]
        with (patch.object(hid_setup,"route",return_value=(access,link)),
              patch.object(hid_setup.hid,"require_binding",return_value=ctl),
              patch.object(hid_onboarding,"_profiles",return_value=(profiles,[])),
              patch.object(ble,"status",side_effect=states),
              patch.object(ble,"bound_link",side_effect=lambda _:nullcontext(wire))):
            result=hid_setup.command(args)
        return result,wire,ctl


class Product(Lease):
    def test_operator_switch_releases_only_stale_link_once(self):
        result,wire,ctl=self.switch_fixture()
        self.assertTrue(result.get("connected"),result)
        self.assertTrue(result["released_previous"])
        self.assertEqual(ctl._connect.call_count,2)
        wire.write.assert_called_once_with(b"nav stop\n")
        ctl._send_batch.assert_not_called()

    def test_pre_input_handoff_restores_only_search(self):
        public.Session.setUp(self)
        self.s.update(stage="field",keyword="sky",events=[dict(event="recovery",stage="field",trigger="EditorUnavailable")])
        with patch.object(pub.obs,"foreground",return_value=next(iter(pub.human_priority.OEM_HOME_COMPONENTS))):
            self.job.resume_empty_search(self.p)
        self.assertEqual((self.s["stage"],self.s["keyword"]),("launch","sky"))
        self.assertFalse(self.radio.ops)

    def test_read_only_video_caption_can_collapse(self):
        from phoneflow.adapters.xhs_live import folded_public_title
        post=dict(author_name="甲",title="用手机拍摄时如何确定照片的主体 这期有实操",ref="r")
        self.assertTrue(folded_public_title(post,["甲","用手机拍摄时如何确定照片的主体 这... 展开"],[post]))
    def test_private_first_then_aged_public_no_late_drop(self):
        self.seed("public",app="xhs",kind="public_review",offset=-20)
        self.seed("inbox")
        run=self.sch.claim()
        self.assertEqual(run["plan"],"inbox")
        self.assertIsNone(self.sch.claim("public"))
        self.sch.finish(run,"partial")
        self.now+=62
        run=self.sch.claim()
        self.assertEqual(run["plan"],"public")
        self.assertTrue(dispatch.peer(self.sch,run,urgent=True))

    def test_dual_watch_separate_platforms_only(self):
        a=self.seed("a")
        b=self.seed("b",app="xhs")
        self.assertFalse(mobile_agent.conflicting(self.root,a,b))
        for bad in (dict(platforms=["douyin"]),dict(auto={}),dict(esp32_board="c"*64),
                    dict(platforms=["wechat"]),dict(identity="other")):
            self.assertTrue(mobile_agent.conflicting(self.root,a,{**b,**bad}))

    def test_named_set_is_exact_and_frozen(self):
        rows=[peer("aa"),peer("bb"),peer("hold",held=True),peer("foreign",alias="old")]
        self.assertEqual(private_watch.select_contacts(rows,"lab",["bb","aa"]),rows[1::-1])
        self.assertEqual(private_watch.select_contacts(rows,"lab",all_registered=True),rows[:2])
        self.assertEqual(private_watch.select_contacts(rows,"lab","aa"),rows[:1])

    def test_private_context_joins_a_distinctive_shared_turn_only(self):
        memory=ThreadContext(lambda:self.now)
        run=dict(plan="p",epoch=5)
        a,b=peer("a"),peer("b")
        rows=(bubble("customer","first"),bubble("operator","second"),bubble("customer","third"))
        tail=rows[1:]+(bubble("customer","new"),)
        memory.observe(run,a,rows)
        self.assertEqual(memory.observe(run,b,tail),tail)
        self.assertEqual(memory.observe(run,a,tail),rows+tail[-1:])
        memory.forget("p")
        self.assertEqual(memory.observe(run,a,tail),tail)

    def test_active_handset_never_starves_an_unrelated_board(self):
        self.seed("a")
        self.seed("b",phone="two")
        self.seed("c",phone="three",board="b")
        self.assertEqual(self.sch.claim()["plan"],"a")
        self.assertIsNone(self.sch.claim("b"))
        self.assertEqual(self.sch.claim()["plan"],"c")

    def test_abstract_advice_is_per_calibration_and_only_for_live_tools(self):
        link=dict(phone_sha256="a"*64,board_sha256="b"*64,pointer={"step":98})
        h=History(self.root,link,"douyin")
        args=("seek","layout","content")
        h.record(*args,"ui.close")
        h.finish(True)
        h.record(*args,"unknown keyword")
        h.finish(True)
        self.assertEqual(h.hints(*args,{"ui.close"}),[dict(tool="ui.close",attempts=1,advanced=1)])
        for cfg,app in ((link,"xhs"),(dict(link,pointer={}),"douyin"),(dict(link,phone_sha256="c"*64),"douyin")):
            self.assertEqual(History(self.root,cfg,app).hints(*args,{"ui.close"}),[])
        self.assertNotIn(b"unknown keyword",h.path.read_bytes())

    def test_public_model_requires_explicit_local_opt_in_and_drafts_only(self):
        case=public.Background()
        self.addCleanup(case.doCleanups)
        case.setUp()
        case.config=model.Settings("local://harness","local",allow_private=True,provider="harness")
        case.opts.codex=True
        case.opts.rounds=1
        case.provider.calls=[public.CHOOSE,public.DRAFT]
        with patch.object(codex_session,"binary",return_value="unused"),patch.object(
                codex_session.CodexDecision,"complete",side_effect=case.provider.complete):
            case.enable()
            self.assertTrue(case.sch.get(case.ident)["local_codex"])
            result=case.sch.tick()
            self.assertEqual(result["outcome"],"done",result)
        self.assertEqual(case.read,["a"])
        self.assertEqual(case.sch.get(case.ident)["sent_attempts"],0)
        self.assertEqual([r["context"]["stage"] for r in case.provider.requests],["choose","draft"])

    use=public.Session.use

    def test_search_missed_uses_live_control_once(self):
        public.Session.setUp(self)
        self.s.update(stage="field",keyword="sky")
        self.job.phone=self.p
        self.provider.calls=[("review.find_search",{})]
        self.job.identity=Mock(return_value="fixed")
        self.job.surface=Mock(return_value=([],"content"))
        def find(p,app,action):
            self.assertEqual(pub.hid_navigation.RELOCATE.get(),("xhs","search"))
            return NS(x=900,y=110)
        with patch.object(pub.hid_navigation,"find",side_effect=find),patch.object(self.p,"tap") as tap:
            self.job.interrupt("EditorUnavailable",tree=self.p.layout())
            tap.assert_called_once_with(900,110)
        self.assertEqual(self.s["stage"],"field")
        self.assertIsNone(pub.hid_navigation.RELOCATE.get())
        self.assertEqual(self.s["search_relocated"],1)

    def test_enrollment_can_identify_first_followup_without_profile(self):
        from phoneflow import social_private_once as social
        c=replace(social.Contact("douyin","lab","rev","me","contact","name","lab"),epoch="enrolled")
        rows=(bubble("customer","first message"),bubble("operator","first response"))
        fresh=rows+(bubble("customer","a new message"),)
        social.remember_thread(self.root,c,rows)
        self.assertTrue(social.enrolled_thread(self.root,c,fresh))
        self.assertFalse(social.enrolled_thread(self.root,c,rows))
        self.assertFalse(social.enrolled_thread(self.root,replace(c,account="other"),fresh))
        self.assertFalse(social.enrolled_thread(self.root,replace(c,epoch="other"),fresh))
        self.assertFalse(social.enrolled_thread(self.root,c,rows+fresh))
        self.assertNotIn(b"first message",(self.root/".local"/"social-private-consent.sqlite3").read_bytes())

    def test_xhs_later_sender_wins_over_busy_sender(self):
        root,phone,sch,p,tick,seen=xhs.XhsWatch.setup_watch(self)
        phone.children[1].unread=1
        expected=phone.children[1].rows[-1]["text"]
        tick()
        phone.children[0].rows.append(dict(actor="customer",kind="text",text="follow-up"))
        phone.children[0].unread=1
        tick()
        self.assertEqual(seen[1],expected)
        self.assertEqual([len(c.sent) for c in phone.children],[1,1])


class Compatibility(Lease):
    def test_switch_already_attached_and_plain_reconnect_do_not_release(self):
        for params in (dict(attached=True),dict(operation="reconnect")):
            result,wire,_=self.switch_fixture(**params)
            self.assertTrue(result.get("connected"),result)
            wire.write.assert_not_called()

    def test_back_from_old_results_returns_to_seek(self):
        public.Session.setUp(self)
        self.s.update(stage="field",keyword="sky")
        self.job.phone=self.p
        self.job.identity=Mock(return_value="matched")
        self.job.surface=Mock(return_value=([],"content"))
        self.provider.calls=[("ui.leave",{})]
        with patch.object(pub.vision,"_act") as leave:
            self.job.interrupt("EditorUnavailable",tree=self.p.layout())
            leave.assert_called_once()
        self.assertEqual(self.s["stage"],"seek")
        self.assertEqual(self.provider.requests[0]["context"]["keyword"],"sky")

    use=public.Session.use
    def test_read_caption_ellipsis_and_spacing(self):
        from phoneflow.adapters.xhs_live import folded_public_title
        post=dict(author_name="甲",title="用手机拍摄时如何确定照片的主体 这期有实操",ref="r")
        for tail in ("…展开","…… 展开全文","... 查看更多"):
            self.assertTrue(folded_public_title(post,["甲","用手机 拍摄时如何确定照片的主体"+tail],[post]))
    def test_plan_grant_uses_hid_route_and_revokes_on_ambiguous_input(self):
        from phoneflow.console.session_unlock import SessionUnlocks
        from phoneflow.console.access import AccessError
        spec=self.seed("p")
        spec["session_unlock"]=True
        run=dict(plan="p",id="one",epoch=1,spec=spec)
        grant=SessionUnlocks(clock=self.sch.clock)
        self.addCleanup(grant.clear)
        binding=spec["bound"]["binding"]
        grant.authorize("p",1,"one",binding,"1"*5,spec["end"])
        self.sch.current=Mock(return_value=True)
        access=Mock()
        access.ready.side_effect=AccessError("locked","locked","challenge")
        def uncertain(*args,**kwargs):
            kwargs["on_attempt"]()
            raise AccessError("offline","offline")
        access.unlock.side_effect=uncertain
        with patch.object(dispatch,"unlock_target",return_value=(access,binding)):
            self.assertEqual(grant.perform(self.sch,None,run),"unlock_failed")
            self.assertEqual(grant.perform(self.sch,None,run),"authorization_required")
        access.unlock.assert_called_once()
        self.assertFalse(grant.authorized("p",1))

    def test_board_handoff_requires_idle_inbox(self):
        from phoneflow import social_private_once as social
        from phoneflow.adapters import social_private_native as native,hid_navigation
        p=Mock(_hid_modal_hint=False)
        p.layout.return_value.iter.return_value=[]
        with patch.object(social.native,"require_ready"),patch.object(native,"inbox_parts",return_value=()),\
             patch.object(hid_navigation,"park_inbox") as park:
            for visibility in (None,True):
                p.keyboard_visible.return_value=visibility
                self.assertFalse(social.park_idle_inbox(p,"douyin"))
            p.keyboard_visible.return_value=False
            self.assertTrue(social.park_idle_inbox(p,"douyin"))
            park.assert_called_once_with(p,"douyin")

    def test_pre_traffic_restart_keeps_only_one_due_and_no_spent_work(self):
        for lease in (True,False):
            run_id="p"+str(lease)
            self.seed(run_id,runs=1)
            r=self.sch.claim(run_id)
            if lease:
                self.now+=130
                self.assertIsNone(self.sch.claim(run_id))
            else:self.assertEqual(self.sch.recover_abandoned_worker(),1)
            plan=self.sch.get(run_id)
            self.assertEqual(plan["runs"],0)
            self.assertEqual(plan["next"],self.now+3)
            self.now+=3
            resumed=self.sch.claim(run_id)
            self.assertNotEqual(resumed["id"],r["id"])
            self.assertEqual(resumed["epoch"],r["epoch"])
            self.assertIsNone(self.sch.claim(run_id))
            self.sch.finish(resumed,"done")

    def test_pending_for_call_network_or_owner_not_spent(self):
        self.seed("p",runs=1)
        for reason in ("offline","manual","call","human","unknown"):
            r=self.sch.claim()
            self.sch.finish(r,"device_wait",scheduler.DEVICE_WAIT_REASONS[reason])
            p=self.sch.get("p")
            self.assertEqual(p["runs"],0)
            self.assertLessEqual(p["next"]-self.now,15)
            self.now=p["next"]
        self.assertEqual(self.sch.claim()["plan"],"p")

    def test_context_expiry_and_reauthorization(self):
        history=ThreadContext(lambda:self.now)
        a=peer("only")
        rows=(bubble("customer","start"),bubble("operator","hello"),bubble("customer","test"))
        r=dict(plan="p",epoch=1)
        for changes in ({"epoch":2},{"plan":"q"},{}):
            history.observe(r,a,rows)
            if not changes:self.now+=901
            self.assertEqual(history.observe({**r,**changes},a,rows[1:]),rows[1:])

    def test_session_broker_requested_only_on_actual_lock(self):
        spec=self.seed("test")
        spec["session_unlock"]=True
        run=dict(spec=spec)
        self.sch.unlock_broker=Mock(return_value="ready")
        for key in ("call","observe","offline","human","busy"):
            reason=scheduler.DEVICE_WAIT_REASONS[key]
            self.assertEqual(dispatch.recover_lock(self.sch,run,reason),reason)
        self.sch.unlock_broker.assert_not_called()
        self.assertIn("解锁",dispatch.recover_lock(self.sch,run,scheduler.DEVICE_WAIT_REASONS["manual"]))
        self.sch.unlock_broker.assert_called_once()

    def test_saved_scale_qualified_on_five_independent_points(self):
        d=motion.GUIDE
        profile,details=cal.qualify_guided(d,lambda d,p:p,[],reused=True)
        self.assertEqual(details["samples"],5)
        self.assertEqual(profile["coarse_x"],d.coarse_x)
        with self.assertRaises(motion.hid.HidUnavailable):
            cal.qualify_guided(d,lambda d,p:(p[0],p[1]+30),[],reused=True)

    def test_observer_wait_once_on_delayed_mouse_queue(self):
        p=NS(_hid_reader=object(),pause=Mock())
        prior=cursor.Sample(2,77)
        query=Mock(side_effect=[prior,cursor.Sample(2,88,300,500)])
        self.assertEqual(cursor.feedback(p,query,prior,motion.GUIDE.gesture("tap",300,500),None),(0,0))
        self.assertEqual(query.call_count,2)


class Counterexamples(Lease):
    def test_switch_protects_stops_partial_nodes_other_plans_and_new_sessions(self):
        for params,reason in ((dict(partial=True),"ambiguous_input"),(dict(change={"held":1}),"physical_stop"),
                              (dict(change={"count":8}),"busy_session"),(dict(busy=True),"board_busy")):
            result,wire,_=self.switch_fixture(**params)
            self.assertEqual(result.get("reason"),reason,result)
            wire.write.assert_not_called()

    def test_no_reentry_from_editor_or_unknown_submission(self):
        public.Session.setUp(self)
        for stage,flight,keyboard in (("submit",None,False),("field","type",False),("field",None,True)):
            self.s.update(stage=stage,flight=flight,events=[dict(event="recovery",stage="field",trigger="EditorUnavailable")])
            self.p.keyboard_visible.return_value=keyboard
            with patch.object(pub.obs,"foreground",return_value=next(iter(pub.human_priority.OEM_HOME_COMPONENTS))):
                self.job.resume_empty_search(self.p)
            self.assertEqual(self.s["stage"],stage)
        self.assertFalse(self.radio.ops)

    use=public.Session.use
    def test_never_use_partial_caption_for_wrong_author_or_mutation(self):
        from phoneflow.adapters.xhs_live import folded_public_title
        from phoneflow.adapters.composer import title_matches
        post=dict(author_name="甲",title="用手机拍摄时如何确定照片的主体 这期有实操",ref="r")
        visible="用手机拍摄时如何确定照片的主体... 展开"
        self.assertFalse(title_matches(post["title"],visible))
        for words,options in ((["甲乙",visible],[post]),(["甲",visible],[]),(["甲","用手机... 展开"],[post]),
                             (["甲",visible],[post,dict(post,ref="s")])):
            self.assertFalse(folded_public_title(post,words,options))
    def test_lost_esp32_profile_cannot_fall_back_to_adb_even_on_unlock(self):
        from phoneflow.console.access import Access
        from phoneflow.runtime import DeviceMismatch
        access=Access({"lab":(self.root/"test",None)})
        access.hid_routes={"lab":{"board_sha256":"a"*64}}
        for settings in ({},{"ble_navigation":{"board_sha256":"b"*64}}):
            with self.assertRaises(DeviceMismatch):access.check_profile("lab",settings)
            access.check_profile("lab",settings,read_only=True)

    def test_window_end_no_new_work_and_no_revival(self):
        self.seed("p",runs=1)
        r=self.sch.claim()
        self.now=r["spec"]["end"]+1
        self.sch.recover_abandoned_worker()
        self.assertIsNone(self.sch.claim())
        self.assertFalse(self.sch.get("p")["enabled"])

    def test_held_same_event_does_not_preempt_fresh_arrival(self):
        item=NS(thread="x",digest="123",unread=2)
        other=NS(thread="y",digest="123",unread=1)
        q={"x":dict(attempts=3,preview="123",count=2)}
        self.assertEqual(xhs_incoming.order_arrivals(self.root,"plan",q,[item,other]),[other])

    def test_crash_after_reservation_keeps_unknown_and_counted(self):
        self.seed("p",runs=1)
        r=self.sch.claim()
        with scheduler.database(self.root,True) as db:
            db.execute("INSERT INTO send_grants VALUES(?,?,?,?,?,?,1)",("grant","p",r["id"],"target","rev","reserved"))
        self.sch.recover_abandoned_worker()
        p=self.sch.get("p")
        self.assertEqual(p["runs"],1)
        self.assertFalse(p["enabled"])
        self.assertEqual(p["send_status"],{"unknown":1})
        self.now+=90
        self.assertIsNone(self.sch.claim())

    def test_ambiguous_contact_or_mixed_account_cannot_expand(self):
        for rows,names,group in (([peer("a"),peer("a",key="b")],["a"],False),
                  ([peer("a"),peer("b",account="different")],None,True),
                  ([peer("a")],["a","a"],False),([peer("a")],None,False),
                  ([peer("a")],["a"],True),([peer("a",held=True)],None,True)):
            if names is None and not group:rows.append(peer("b"))
            with self.assertRaises((ValueError,TargetUnavailable)):
                private_watch.select_contacts(rows,"lab",names,group)

    def test_no_third_pointer_move_or_unsafe_press(self):
        prior=cursor.Sample(9,100)
        for values in ((9,101,0,0),(12,103,300,500),(9,102,-1,500)):
            move=Mock()
            with self.assertRaises(ble.LinkError):
                cursor.feedback(NS(),Mock(return_value=cursor.Sample(*values)),prior,
                                motion.GUIDE.gesture("tap",608,1344),move)
            move.assert_not_called()

    def test_reposition_only_before_press_one_journal_slot(self):
        motion.Wire.setUp(self)
        self.r.s["guided"]=1
        rows=[(motion.FOCUS,cursor.Sample(21,3000+i,608,y)) for i,y in enumerate([0,1080,1342])]
        journal=Mock()
        token=hid_progress.ACTIVE.set(journal)
        try:
            with patch.object(cursor,"observe",side_effect=rows):
                self.p.hid.run((motion.GUIDE.gesture("tap",608,1344),))
        finally:hid_progress.ACTIVE.reset(token)
        self.assertEqual([r[0] for r in self.r.ops],["point","point","tap"])
        journal.reserve.assert_called_once_with("tap")

    def test_no_ambiguous_merge_or_foreign_context(self):
        memory=ThreadContext()
        run=dict(plan="p",epoch=2)
        a=peer("a")
        block=(bubble("operator","okok"),bubble("customer","good"))
        memory.observe(run,a,block+block)
        self.assertEqual(memory.observe(run,a,block+(bubble("customer","again"),)),block+(bubble("customer","again"),))
        self.assertEqual(memory.observe(run,peer("a",alias="other"),block),block)

    def test_malformed_local_or_changed_endpoint_never_falls_back(self):
        config=model.Settings("local://harness","local",allow_private=True,provider="harness")
        with patch.object(model,"load_settings",return_value=replace(config,allow_private=False)):
            with self.assertRaises(model.ModelUnavailable):codex_session.local(self.root,config,"xhs",lambda:True)
        with self.assertRaises(model.ModelInvalid):
            codex_session.result({"tool":"unknown","command":"send"},dict(phase="agent",task_id="a",decision_id="b",task_epoch=1))
