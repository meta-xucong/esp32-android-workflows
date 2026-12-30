"""No devices, real scheduler, native one-shot ledger, scripted observations."""
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import time
import unittest
from unittest.mock import patch,Mock
from types import SimpleNamespace

from phoneflow import social_media_reply as media,social_private_once as once
from phoneflow.assistant import scheduler,mobile_agent,model,private_media,media_selection,codex_session
from phoneflow.adapters.douyin_private_media import Library,Ready,sticker_cells
from phoneflow.publishing import TargetUnavailable
from phoneflow.device.hid_control import Controller
from phoneflow.device.android import LayoutUnavailable
from test_m52_orchestrator import decision,Provider
import test_social_paged_pressure as paged
from test_forward import base,node,P


class NativeTests(unittest.TestCase):
    def fixture(self,kind="video",failure=False,empty=False,hold=False,untrusted=False):
        st=ExitStack()
        self.addCleanup(st.close)
        root=Path(st.enter_context(TemporaryDirectory()))
        app,phone,items=paged.PagedPressure.setup_case(self,root,st,"douyin",2)
        phone.hid=Mock(spec=Controller,link={"keyboard":"test"})
        st.enter_context(patch("phoneflow.device.text_input.prepare_text",
                               side_effect=lambda ph,pkg,text,**kw:lambda *,verified_field:phone.write(text)))
        st.enter_context(patch("phoneflow.device.hid_profile.binding_scope",return_value={"hid_profile":"bound-board"}))
        st.enter_context(patch.object(mobile_agent,"application",return_value=app))
        subject=phone.children[0]
        subject.reset_round("native","text")
        subject.locked=False;subject.awake=True;subject.control=phone.control
        phone.children[1].unread=0
        sent=[];phases=[]
        clock=[1780000000]
        sch=scheduler.Scheduler(root,lambda:clock[0])
        key=mobile_agent.target_key("douyin",items[0].account,items[0].contact)
        policy=dict(targets=[key],media_targets=[key],max_sends=1,policy="only authorized dialogue")
        p=sch.create_mobile_agent(root/"fake.toml","lab",["douyin"],{"interval_minutes":1,"max_calls":8},auto=policy)
        sch.enable(p["id"],True,authorized=True,configuration=model.load_settings(root))
        def answer(r,deadline):
            stage=r["context"].get("stage","proposal")
            phases.append(stage)
            if stage=="proposal":
                if "search_outcome" in r["context"]:
                    return decision(r,("conversation.draft",dict(text="想看哪一步",grounded=False,auto_eligible=True)))
                return decision(r,("conversation.media_plan",dict(kind=kind,query="纸飞机",criteria="实拍过程")))
            if hold:once.set_hold(root,"douyin",paged.BIND,items[0].account,items[0].contact,True)
            return decision(r,("conversation.choose",dict(number=99 if untrusted else 0 if empty else 1,basis="可见")))
        st.enter_context(patch.object(phone,"complete",side_effect=answer))
        def send():
            sent.append(kind)
            if failure:raise TargetUnavailable
        stub=Mock()
        def pick(chat,plan,choose,excluded):
            if kind=="video":
                if choose("videos",[dict(title="a",author_name="b")]) is None:return None
                if choose("frames",[dict(title="a",author_name="b")],[b"a",b"b"])!=0:return None
                return Ready(dict(kind="video",author="b",title="a",work_ref="item"),lambda:send)
            if choose("stickers",[{},{}],[b"one",b"two"]) is None:return None
            return Ready(dict(kind="sticker",preview="picture"),lambda:send)
        stub.resolve.side_effect=pick
        stub.reopen.side_effect=lambda:phone.layout()
        st.enter_context(patch.object(private_media,"Library",return_value=stub))
        def tick():
            result=sch.tick(lambda _:phone)
            clock[0]+=60
            return result
        return root,sch,p,phone,items,sent,phases,tick

    def test_video_and_sticker_share_text_budget_and_never_replay(self):
        for kind in ["video","sticker"]:
            with self.subTest(kind=kind):
                root,sch,p,phone,items,sent,phases,tick=self.fixture(kind)
                result=tick()
                self.assertEqual(sent,[kind],(result,phases))
                self.assertEqual(phases,["proposal","videos","frames"] if kind=="video" else ["proposal","stickers"])
                self.assertEqual(sch.get(p["id"])["send_status"],{"submitted":1})
                pending=media.get_pending(root,items[0].scope)
                self.assertEqual(pending["status"],"submitted")
                self.assertNotIn("outgoing_text",json.loads(pending["evidence"]))
                self.assertFalse(mobile_agent.fence_available(root,paged.BIND,once.source_request_id(items[0].scope,pending["source"])))
                phone.children[0].unread=0
                with patch.object(once,"reconcile") as reconcile:
                    tick()
                    reconcile.assert_not_called()
                self.assertEqual(sent,[kind])
                self.assertEqual([h.sent for h in phone.children],[[],[]])

    def test_registered_conversation_continues_without_opening_either_profile(self):
        for opened in (False,True):
            with self.subTest(opened=opened):
                root,sch,p,phone,items,sent,phases,tick=self.fixture()
                item=items[0]
                handset=phone.children[0]
                source=json.dumps(media.signature(handset.rows),ensure_ascii=False,separators=(",",":"))
                policy=dict(epoch=item.epoch,auto=dict(media=True,target=mobile_agent.target_key(
                    item.platform,item.account,item.contact)))
                evidence=json.dumps(dict(request_id=once.source_request_id(item.scope,source),
                                    media_plan=dict(policy=policy),resolution="operator_closed_unknown"))
                media.remember_unread(root,item.scope,1,identity_verified=True)
                media.mark(root,item.scope,"pending" if opened else "manual_closed",source,evidence)
                handset.rows.append(dict(actor="customer",kind="text",text="a fresh message"))
                if opened:handset.page="chat";handset.unread=0
                with patch.object(once.native,"contact_from_chat",side_effect=AssertionError("contact")) as contact, \
                     patch.object(once.native,"own_inbox",side_effect=AssertionError("self")) as own, \
                     patch.object(once,"open_contact",wraps=once.open_contact) as enter:
                    result=tick()
                    self.assertEqual(sent,["video"],(result,phases))
                    self.assertEqual(enter.call_count,0 if opened else 1)
                    own.assert_not_called()
                    contact.assert_not_called()
                self.assertEqual(sch.get(p["id"])["send_status"],{"submitted":1})

    def test_unknown_cannot_fall_back_to_text(self):
        root,sch,p,phone,items,sent,phases,tick=self.fixture(failure=True)
        tick();tick()
        self.assertEqual(sent,["video"])
        self.assertEqual(sch.get(p["id"])["send_status"],{"unknown":1})
        self.assertEqual(media.get_pending(root,items[0].scope)["status"],"unknown")
        self.assertEqual(phone.sends,0)

    def test_missing_hid_never_falls_back_to_adb_or_other_contacts(self):
        root,sch,p,phone,items,sent,phases,tick=self.fixture()
        phone.hid=None
        tick()
        self.assertEqual((sent,phases,phone.sends,sch.get(p["id"])["sent_attempts"]),([],[],0,0))

    def test_no_candidate_can_clarify_as_text(self):
        root,sch,p,phone,items,sent,phases,tick=self.fixture(empty=True)
        result=tick()
        self.assertEqual(sent,[])
        self.assertEqual(phone.sends,1,(phases,result))
        self.assertTrue(phone.children[0].sent[0].startswith("想看哪一步"))
        self.assertEqual(phone.children[1].sent,[])

    def test_revocation_and_invented_choice_prevent_commit(self):
        for kw in ({"hold":True},{"untrusted":True}):
            root,sch,p,phone,items,sent,phases,tick=self.fixture(**kw)
            tick()
            self.assertIn("videos",phases)
            self.assertEqual((sent,phone.sends,sch.get(p["id"])["sent_attempts"]),([],0,0))


class ContractTests(unittest.TestCase):
    def test_closed_submission_keeps_identity_not_permission_to_resend(self):
        item=once.Contact("douyin","lab","rev","me","id","name","lab",epoch="consent")
        key=mobile_agent.target_key("douyin","me","id")
        past=[dict(actor="customer",kind="text",text="old question"),
              dict(actor="operator",kind="video_attachment",text="视频",author="creator",title="original"),
              dict(actor="customer",kind="image",text="第一张表情")]
        current=[dict(actor="unknown",kind="unreadable"),*past,dict(actor="customer",kind="image",text="新表情")]
        source=json.dumps(media.signature([dict(actor="operator",kind="text",text="older"),*past]))
        policy=dict(epoch=item.epoch,auto=dict(media=True,target=key))
        ev=dict(media_plan=dict(policy=policy),request_id=once.source_request_id(item.scope,source),
                outgoing_kind="sticker",resolution="operator_closed_unknown")
        pending=dict(source=source,status="pending",evidence=json.dumps(ev))
        phone=Mock()
        anchor=tuple(tuple(r) for r in json.loads(source))
        self.assertEqual(once.thread_overlap(media.signature(current),anchor),1)
        self.assertEqual(once.thread_overlap(media.signature(current[:-1]),anchor),0)
        self.assertIsNone(once.thread_overlap(media.signature([past[-1],current[-1]]),anchor))
        self.assertIsNone(once.thread_overlap(media.signature([past[0],dict(past[1],author="other"),past[2]]),anchor))
        with patch.object(once,"observed_rows",return_value=(current,None)), \
             patch.object(once,"editor_busy",return_value=False), \
             patch.object(once.native.ContactProof,"resolver",return_value=("me","id")):
            self.assertIsNotNone(once.recent_proof(phone,item,pending,object()))
            self.assertIsNone(once.recent_proof(phone,item,dict(pending,status="unknown"),object()))
            self.assertIsNone(once.recent_proof(phone,once.replace(item,epoch="changed"),pending,object()))
            self.assertIsNone(once.recent_proof(phone,once.replace(item,device="other"),pending,object()))
            self.assertIsNone(once.recent_proof(phone,once.replace(item,account="other"),pending,object()))
            self.assertIsNone(once.recent_proof(phone,once.replace(item,contact="another"),pending,object()))
        phone.tap.assert_not_called()

    def test_live_watch_never_uses_profile_as_fallback_for_a_same_named_chat(self):
        phone=Mock()
        item=once.Contact("douyin","lab","rev","me","id","name","lab",epoch="consent")
        app=SimpleNamespace(work="work")
        role={"media":True,"decider":"codex_session"}
        pending=dict(status="pending",source=None,evidence=None)
        with patch.object(once,"locate_contact",return_value=(None,SimpleNamespace(unread=True))), \
             patch.object(once,"still_allowed",return_value=True),patch.object(once,"open_contact"), \
             patch.object(media,"get_pending",return_value=pending), \
             patch.object(mobile_agent,"authorization",return_value=role), \
             patch.object(once.native,"contact_from_chat") as profile:
            result=once.one(app,phone,{},None,item,None,None,{},send=False,progress=lambda _:None,
                            agent_draft=True,agent_occurrence=Mock(),policy_context={})
            self.assertEqual(result["status"],"needs_review")
            profile.assert_not_called()
            phone.tap.assert_not_called()

    def test_inbox_search_recovery_only_for_empty_native_field(self):
        from phoneflow.adapters import douyin_private_media as lib
        panel,root=base(P)
        field=node(root,P,"EditText","[135,142][880,241]","搜索私信",True)
        field.set("resource-id","et_search_kw")
        field.set("showing-hint-text","true")
        cancel=node(root,P,"TextView","[890,142][990,241]","取消",True)
        activity="example.ImSearchActivityV2"
        self.assertIsNone(lib._empty_inbox_search(panel,"example.SearchActivity"))
        self.assertEqual(lib._empty_inbox_search(panel,activity),(940,191))
        field.set("showing-hint-text","false")
        with self.assertRaises(TargetUnavailable):lib._empty_inbox_search(panel,activity)
        field.set("text","")
        cancel.set("bounds","[890,500][990,599]")
        with self.assertRaises(TargetUnavailable):lib._empty_inbox_search(panel,activity)

    def test_wrong_search_entrance_gets_only_one_recovery(self):
        from phoneflow.adapters import douyin_private_media as lib
        for second in (None,lib.EditorUnavailable):
            library=object.__new__(Library)
            library.phone=Mock()
            library.phone.focused_component.return_value=(P,b"example.ImSearchActivityV2")
            library.app=Mock()
            library.item=Mock()
            library.guard=Mock()
            library.check_chat=Mock()
            library.tap=Mock()
            write=Mock(side_effect=[lib.EditorUnavailable,second])
            with patch.object(once,"go_inbox"),patch.object(lib.native,"nav",return_value=(40,1800)), \
                 patch.object(lib.hn,"search_writer",return_value=(write,[(950,140)])), \
                 patch.object(lib.hn,"open_target"),patch.object(lib,"_empty_inbox_search",return_value=(930,182)), \
                 patch.object(lib,"inbox_parts",return_value=True):
                if second:
                    with self.assertRaises(lib.EditorUnavailable):library.search(None,"纸飞机")
                else:library.search(None,"纸飞机")
                library.tap.assert_called_once_with((930,182))
                self.assertEqual(write.call_count,2)
                self.assertEqual(library.phone.tap.call_count,2 if second else 3)

    def test_sticker_panel_hint_requires_native_hint_flag(self):
        from phoneflow.adapters.social_private_native import editor_busy,DOUYIN
        tree,frame=base(P)
        editor=node(frame,P,"EditText","[140,1200][695,1341]","\u2006发消息")
        editor.set("resource-id",P+":id/msg_et")
        editor.set("focused","false")
        self.assertTrue(editor_busy(editor,DOUYIN))
        editor.set("showing-hint-text","false")
        self.assertTrue(editor_busy(editor,DOUYIN))
        editor.set("showing-hint-text","true")
        self.assertFalse(editor_busy(editor,DOUYIN))
        editor.set("focused","true")
        self.assertTrue(editor_busy(editor,DOUYIN))

    def test_late_toolbar_is_recovered_once_only_on_the_same_turn(self):
        lib=object.__new__(Library)
        lib.item=SimpleNamespace(name="name")
        lib.phone=Mock()
        lib.guard=Mock()
        lib.check_chat=Mock()
        lib.tap=Mock()
        empty,frame=base(P)
        editor=node(frame,P,"EditText","[130,900][500,1000]")
        populated,toolbar=base(P)
        node(toolbar,P,"ImageView","[550,900][650,1000]","表情",True)
        lib.phone.layout.return_value=populated
        with patch("phoneflow.adapters.douyin_private_media.observed_rows",return_value=([],editor)):
            lib.sticker_panel(empty)
            lib.tap.assert_called_once_with((600,950))
            lib.phone.layout.assert_called_once()
            lib.tap.reset_mock()
            lib.check_chat.side_effect=[None,TargetUnavailable]
            with self.assertRaises(TargetUnavailable):lib.sticker_panel(empty)
            lib.tap.assert_not_called()
            lib.check_chat.side_effect=None
            lib.phone.layout.reset_mock()
            lib.phone.layout.return_value=empty
            with self.assertRaises(TargetUnavailable):lib.sticker_panel(empty)
            lib.phone.layout.assert_called_once()
            lib.tap.assert_not_called()

    def test_complex_frame_is_compressed_in_memory_without_recapture_or_crop_change(self):
        from phoneflow.adapters import douyin_private_media as lib
        phone=Mock()
        phone.control.remaining.return_value=40
        root,frame=base(P)
        w,h=lib.size(root)
        rect=(12,40,w-20,h-110)
        with patch.object(lib,"pixels",return_value=(w,h,b"pixels")), \
             patch.object(lib,"region_jpeg",side_effect=[ValueError,b"smaller",ValueError,ValueError]) as encode:
            self.assertEqual(lib._samples(phone,root,[rect]),[b"smaller"])
            phone.capture.assert_called_once_with(P)
            self.assertEqual(encode.call_args_list[0].args,encode.call_args_list[1].args)
            self.assertEqual(encode.call_args.kwargs,{"cap":90000,"compact":True})
            with self.assertRaises(TargetUnavailable):lib._samples(phone,root,[rect])
            self.assertEqual(encode.call_count,4)
        phone.tap.assert_not_called()

    def test_failed_snapshot_does_not_repeat_tap_and_can_be_cancelled(self):
        lib=object.__new__(Library)
        lib.phone=Mock()
        lib.guard=Mock()
        lib.phone.layout.side_effect=[LayoutUnavailable,"tree"]
        self.assertEqual(lib.tap((12,80)),"tree")
        lib.phone.tap.assert_called_once_with(12,80)
        lib.phone.layout.side_effect=[LayoutUnavailable,LayoutUnavailable,"never"]
        with self.assertRaises(LayoutUnavailable):lib.read()
        self.assertEqual(lib.phone.layout.call_count,4)
        lib.guard.side_effect=TargetUnavailable
        lib.phone.layout.side_effect=[LayoutUnavailable,"never"]
        with self.assertRaises(TargetUnavailable):lib.read()
        self.assertEqual(lib.phone.layout.call_count,5)

    def test_resume_sheet_is_scoped_to_the_plan_query_and_consent(self):
        phone=Mock()
        phone.hid=Mock(spec=Controller)
        phone.hid.package=P
        item=SimpleNamespace(name="A",account="me",contact="A",epoch=2,platform="douyin")
        key=mobile_agent.target_key("douyin","me","A")
        run=dict(plan="p",epoch=4,spec={"auto":dict(mode="social_dynamic",policy="topic",targets=[key],media_targets=[key])})
        tree,root=base(P)
        field=node(root,P,"EditText","[20,500][900,600]","晴天")
        field.set("resource-id","xkp")
        node(root,P,"RecyclerView","[0,600][1080,1810]").set("resource-id","s_k")
        auto=mobile_agent.authorization(run,item)
        proposal=private_media.reply_choice.search_plan("sticker","晴天","积极")["media_plan"]
        plan=dict(policy={"epoch":item.epoch,"auto":auto},proposal=proposal)
        saved=dict(source="source",status="needs_review",evidence=json.dumps(dict(media_plan=plan)))
        guard=Mock()
        def resume():return private_media.resume_sheet(phone,item,tree,saved,run,guard)
        with patch.object(Library,"dismiss_sticker",return_value="chat") as dismiss:
            self.assertEqual(resume(),"chat")
            dismiss.assert_called_once()
            dismiss.reset_mock()
            item.epoch+=1
            self.assertIs(resume(),tree)
            item.epoch-=1
            run["plan"]="other"
            self.assertIs(resume(),tree)
            run["plan"]="p"
            field.set("text","人工输入")
            with self.assertRaises(TargetUnavailable):resume()
            field.set("text","晴天")
            guard.side_effect=TargetUnavailable
            with self.assertRaises(TargetUnavailable):resume()
            saved["status"]="manual_closed"
            self.assertIs(resume(),tree)
            dismiss.assert_not_called()
        phone.tap.assert_not_called()

    def test_modal_search_returns_to_source_before_any_submit(self):
        lib=object.__new__(Library)
        lib.phone=Mock()
        lib.phone.keyboard_visible.return_value=False
        lib.proof=Mock()
        lib.phone.focused_component.return_value=lib.proof.component
        lib.check_chat=Mock()
        lib.restore_sticker_chat=Mock()
        lib.item=SimpleNamespace(name="name")
        root,frame=base(P)
        editor=node(frame,P,"EditText","[130,900][500,1000]")
        node(frame,P,"ImageView","[30,1030][170,1170]","表情搜索",True)
        cells=[(50,600,250,800),(300,600,500,800)]
        lib.sticker_results=Mock(side_effect=[(cells,[b"A",b"B"]),(cells,[b"B",b"A"])])
        choose=Mock(side_effect=[0,1])
        with patch("phoneflow.adapters.douyin_private_media.observed_rows",return_value=([],editor)), \
                patch("phoneflow.adapters.douyin_private_media.sticker_cells",return_value=cells):
            ready=lib.sticker(root,"笑",choose,set())
            lib.restore_sticker_chat.assert_called_once()
            self.assertEqual(choose.call_count,2)
            lib.phone.tap.assert_not_called()
            lib.phone.keyboard_visible.return_value=True
            with self.assertRaises(TargetUnavailable):ready.prepare()
            lib.phone.keyboard_visible.return_value=False
            send=ready.prepare()
            lib.phone.tap.assert_not_called()
            send()
            lib.phone.tap.assert_called_once_with(400,700)
            lib.sticker_results=Mock(return_value=(cells,[b"A",b"B"]))
            lib.restore_sticker_chat.side_effect=TargetUnavailable
            with self.assertRaises(TargetUnavailable):lib.sticker(root,"笑",lambda *a:0,set())
            self.assertEqual(lib.phone.tap.call_count,1)

    def test_continuity_requires_precise_history_not_display_name(self):
        phone=Mock()
        item=SimpleNamespace(platform="douyin",account="me",contact="user",name="name")
        inbound=dict(actor="customer",kind="text",text="question")
        card=dict(actor="operator",kind="video_attachment",text="视频",title="original",author="creator")
        pending=dict(status="needs_review",source=json.dumps(media.signature([inbound])),
                     evidence=json.dumps(dict(request_id="receipt",outgoing_kind="video_attachment",
                                              work_ref="existing",author="creator",title="original")))
        with patch.object(once,"observed_rows") as observe,patch.object(once,"editor_busy",return_value=False), \
                patch.object(once.native.ContactProof,"resolver",return_value=("me","user")) as identity:
            observe.return_value=([inbound,card,inbound],None)
            self.assertIsNotNone(once.recent_proof(phone,item,pending,object()))
            identity.return_value=("me","other")
            self.assertIsNone(once.recent_proof(phone,item,pending,object()))
            identity.return_value=("me","user")
            for altered in ({"title":"different"},{"title":""},{"author":"other"},{"actor":"customer"}):
                observe.return_value=([inbound,{**card,**altered},inbound],None)
                self.assertIsNone(once.recent_proof(phone,item,pending,object()))
            observe.return_value=([{**inbound,"text":"another"},card,inbound],None)
            self.assertIsNone(once.recent_proof(phone,item,pending,object()))

    def test_submitted_video_followup_reuses_evidence_but_unknown_requires_profile(self):
        item=SimpleNamespace(platform="douyin",account="me",contact="A",name="A",scope=("douyin","lab","me","A"))
        inbound=dict(actor="customer",kind="text",text="a video please")
        card=dict(actor="operator",kind="video_attachment",text="视频",title="title",author="creator")
        follow=dict(actor="customer",kind="text",text="another question")
        source=json.dumps(media.signature([inbound]))
        ev=dict(request_id=once.source_request_id(item.scope,source),work_ref="work",outgoing_kind="video_attachment",
                author="creator",title="title")
        pending=dict(status="submitted",source=source,evidence=json.dumps(ev))
        phone=Mock()
        with patch.object(once,"open_contact",return_value=SimpleNamespace(unread=1)), \
             patch.object(once,"observed_rows",return_value=([inbound,card,follow],None)), \
             patch.object(once,"editor_busy",return_value=False),patch.object(once,"go_inbox"), \
             patch.object(once.native.ContactProof,"resolver",return_value=("me","A")), \
             patch.object(once.native,"contact_from_chat",return_value=(None,object())) as profile, \
             patch.object(media,"finish_receipt") as retained:
            self.assertEqual(once.reconcile("lab",item,phone,None,pending,continuity=True),"confirmed")
            retained.assert_called_once_with("lab",item.scope,source,pending["evidence"],1)
            profile.assert_not_called()
            pending["status"]="unknown"
            once.reconcile("lab",item,phone,None,pending,continuity=True)
            profile.assert_called_once()
        phone.tap.assert_not_called()

    def test_cover_recovery_refuses_unrelated_button_or_profile(self):
        item=SimpleNamespace(platform="douyin",contact="user",name="name")
        phone=Mock()
        phone.focused_component.return_value=(b"package",b"app.ProfileCoverPreviewActivity")
        tree,frame=base(P)
        close=node(frame,P,"ImageView","[60,129][132,201]","关闭",True)
        with self.assertRaises(TargetUnavailable):once.native.recover_pending_profile(phone,item,tree)
        phone.tap.assert_not_called()
        close.set("resource-id",P+":id/cancel_btn")
        with patch.object(once.native,"require_ready"),patch.object(once.native,"account_id",return_value="wrong"):
            with self.assertRaises(TargetUnavailable):once.native.recover_pending_profile(phone,item,tree)
        self.assertEqual(phone.tap.call_count,1)

    def test_rejected_clip_cannot_be_prepared_and_changed_chat_cannot_forward(self):
        lib=object.__new__(Library)
        lib.phone=Mock()
        lib.app=Mock()
        lib.app.cards.return_value=[]
        lib.search=Mock()
        lib.detail=Mock()
        lib.frames=Mock(return_value=[b"a",b"b"])
        lib.reopen=Mock(side_effect=TargetUnavailable)
        clip={"title":"visible","ref":"approved","author_name":"artist"}
        lib.candidates=Mock(return_value=[clip])
        selected=lib.video(None,"an activity",lambda *a:0,set())
        with self.assertRaises(TargetUnavailable):selected.prepare()
        lib.phone.tap.assert_not_called()
        self.assertIsNone(lib.video(None,"an activity",lambda *a:None,set()))
        self.assertIsNone(lib.video(None,"an activity",lambda *a:0,{"approved"}))
        self.assertEqual(lib.detail.call_count,1)
        with patch("phoneflow.adapters.douyin_private_media.ui.feed",return_value=({"title":"different","author_name":"artist"},None)):
            with self.assertRaises(TargetUnavailable):
                lib.video(None,"an activity",lambda stage,*a:0 if stage=="videos" else None,set())
        lib.phone.tap.assert_not_called()

    def test_sticker_receipt_requires_full_turn_and_operator_anchor(self):
        earlier=("operator","text","previous","","",False)
        msg=("customer","text","test","","",False)
        s=("operator","image","自定义表情包","","",False)
        source=(earlier,msg)
        self.assertEqual(private_media.sticker_receipt(source+(s,msg),source),2)
        self.assertIsNone(private_media.sticker_receipt((msg,s),source))
        self.assertIsNone(private_media.sticker_receipt(source+(s,earlier),source))
        self.assertIsNone(private_media.sticker_receipt(source+(s,),source+(s,)+source))

    def test_codex_stop_and_wrong_scope_are_checked_before_process_creation(self):
        cfg=model.Settings("local://harness","fixture",provider="harness",allow_private=True)
        provider=codex_session.CodexDecision(cfg,lambda:False)
        request=dict(phase="agent",platform="douyin",private=True,private_scope="social",context={})
        with patch.object(codex_session,"binary",return_value="test"),patch.object(codex_session.subprocess,"Popen") as popen:
            with self.assertRaises(model.ModelCancelled):provider.complete(request,time.monotonic()+3)
            with self.assertRaises(model.ModelInvalid):provider.complete(dict(request,platform="xhs"),time.monotonic()+3)
            popen.assert_not_called()

    def test_opt_in_requires_a_bound_douyin_target(self):
        k=mobile_agent.target_key("douyin","a","b")
        x=mobile_agent.target_key("xhs","a","b")
        b=dict(contacts={"douyin":[["a","b"]],"xhs":[["a","b"]]})
        a=dict(policy="test",targets=[k],max_sends=1)
        self.assertNotIn("media_targets",mobile_agent.normalize_auto(b,a))
        with self.assertRaises(ValueError):mobile_agent.normalize_auto(b,dict(a,media_targets=[k]))
        b["hid_profile"]="board"
        for changed in (dict(media_targets=[x]),dict(targets=[x],media_targets=[x]),dict(decider="codex_session"),
                        dict(media_targets=[k],max_sends=0),dict(media_targets=[])):
            with self.assertRaises(ValueError):mobile_agent.normalize_auto(b,{**a,**changed})
        self.assertEqual(mobile_agent.normalize_auto(b,dict(a,media_targets=[k]))["media_targets"],[k])

    def test_private_provider_rejects_unlisted_tools_and_foreign_ids(self):
        req=dict(task_id="turn",task_epoch=2,decision_id="bound",
                 available_tools=[dict(id="read",parameters={},effect="read")])
        for response in [dict(tool="send",args={}),dict(tool="read",args={"recipient":"other"}),
                         dict(tool="read",args={},task_id="spoof")]:
            with self.assertRaises(model.ModelInvalid):codex_session.result(response,req|{"phase":"agent"})
        with self.assertRaises(model.ModelInvalid):
            media_selection.select(Provider(lambda r:decision(r,("conversation.choose",dict(number=2,basis="n")))),
                "x",1,time.monotonic()+10,"videos",{},[{}])
        with self.assertRaises(model.ModelInvalid):
            media_selection.select(None,"x",1,time.monotonic()+10,"frames",{},[{}],images=[b"one"])

    def test_duplicate_partial_or_unrelated_sticker_cells_are_not_taps(self):
        for w,h in ((1080,2400),(720,1600),(1440,3200)):
            root,frame=base(P);frame.set("bounds",f"[0,0][{w},{h}]")
            field=node(frame,P,"EditText",f"[0,450][{w},520]","开心")
            field.set("resource-id","xkp")
            grid=node(frame,P,"RecyclerView",f"[0,550][{w},{h}]")
            grid.set("resource-id","s_k")
            def cell(left):
                row=node(grid,P,"LinearLayout",f"[{left},600][{left+w//5},{600+w//5}]",click=True)
                n=node(row,P,"ImageView","[10,620][85,702]","图片表情")
                n.set("resource-id","h_k")
            cell(15);cell(w-10)
            self.assertEqual(len(sticker_cells(root,"开心")),1)
            with self.assertRaises(TargetUnavailable):sticker_cells(root,"别的")
            cell(15)
            with self.assertRaises(TargetUnavailable):sticker_cells(root,"开心")
