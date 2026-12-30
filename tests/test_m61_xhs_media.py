"""Real XHS scheduler and native send ledger, all tests use an offline handset."""
import time
import unittest
from unittest.mock import patch,Mock
from phoneflow.assistant import (codex_session,model,private_watch,private_media,
                                 reply_choice,media_selection,scheduler)
from phoneflow.adapters import xhs_private_media as lib
from phoneflow.publishing import TargetUnavailable
from test_m52_orchestrator import decision
from test_social_private_native import n,native_inbox
import test_m60_xhs_incoming as base


class Media(unittest.TestCase):
    def test_sticker_toolbar_can_be_retried_only_in_the_unchanged_composer(self):
        from xml.etree import ElementTree as ET
        pkg=lib.PACKAGE
        tree=ET.Element("hierarchy")
        root=n(tree,pkg,"android.widget.FrameLayout","[0,0][1080,2400]")
        editor=n(root,pkg,"android.widget.EditText","[180,2250][786,2370]")
        pt=(852,2310)
        n(root,pkg,"android.widget.ImageView","[810,2268][894,2352]",click=True)
        n(root,pkg,"android.widget.ImageView","[924,2268][1008,2352]",click=True)
        obj=object.__new__(lib.Library)
        obj.initial_toolbar=(lib.bounds(editor),pt)
        obj.read=Mock(return_value=tree)
        obj.chat=Mock(return_value=editor)
        obj.phone=Mock()
        obj.tap=Mock(return_value=tree)
        for visible in (True,None,False):
            obj.phone.keyboard_visible.return_value=visible
            with self.assertRaises(TargetUnavailable):obj.sticker_entry(tree,editor)
            self.assertEqual(obj.tap.call_count,int(visible is False))
        obj.tap.assert_called_once_with(pt)
        obj.tap.reset_mock()
        editor.set("bounds","[180,1398][786,1518]")
        with self.assertRaises(TargetUnavailable):obj.sticker_entry(tree,editor)
        obj.tap.assert_not_called()

    def test_expanded_caption_rejects_same_prefix_or_another_author(self):
        pkg=lib.PACKAGE
        tree,root,_,_=native_inbox(pkg)
        target=dict(kind="video",title="运镜教学示例 全文",author_name="作者甲")
        n(root,pkg,"android.widget.TextView","[186,1877][684,1951]","matrixNickNameView",text="作者甲")
        caption=n(root,pkg,"android.widget.TextView","[48,1998][1032,2064]","noteContentText",text="运镜教学示例 ... 展开",click=True)
        self.assertIs(lib.folded_video(tree,target),caption)
        with self.assertRaises(TargetUnavailable):lib.folded_video(tree,dict(target,author_name="作者乙"))
        tree,root,_,_=native_inbox(pkg)
        n(root,pkg,"android.view.View","[0,87][1216,2688]",click=True)
        n(root,pkg,"android.widget.TextView","[15,813][337,945]",text="共 3 条评论")
        n(root,pkg,"android.widget.TextView","[183,981][855,1042]",text="作者甲")
        n(root,pkg,"android.widget.TextView","[870,984][966,1039]",text="作者")
        n(root,pkg,"android.widget.TextView","[183,1048][1035,1248]",text=target["title"])
        self.assertTrue(lib.caption_panel(tree))
        self.assertTrue(lib.caption_matches(tree,target))
        self.assertFalse(lib.caption_matches(tree,dict(target,title="运镜教学示例 其他")))
        self.assertFalse(lib.caption_matches(tree,dict(target,author_name="作者乙")))

    def test_search_return_nonclickable_label_in_a_single_small_button(self):
        tree,root,_,_=native_inbox(lib.PACKAGE)
        wrapper=n(root,lib.PACKAGE,"android.widget.Button","[0,87][114,243]",click=True)
        n(wrapper,lib.PACKAGE,"android.widget.ImageView","[48,132][114,198]",desc="返回")
        self.assertEqual(lib.back_point(tree),(81,165))
        wrapper.set("bounds","[0,0][1216,250]")
        with self.assertRaises(TargetUnavailable):lib.back_point(tree)

    def test_note_requires_both_caption_parts_and_never_taps_the_avatar(self):
        pkg=lib.PACKAGE
        tree,root,_,_=native_inbox(pkg)
        n(root,pkg,"android.widget.ImageView","[45,144][75,198]",click=True)
        n(root,pkg,"android.widget.ImageView","[951,131][1020,210]",click=True)
        n(root,pkg,"android.widget.ImageView","[1070,132][1160,210]","moreOperateIV",click=True)
        n(root,pkg,"android.widget.TextView","[270,145][450,196]",text="author")
        n(root,pkg,"android.widget.TextView","[45,1728][1035,1787]",text="title")
        n(root,pkg,"android.widget.TextView","[45,1817][1035,2400]",text="body with more")
        n(root,pkg,"android.widget.Button","[990,2466][1210,2650]",desc="评论 21",click=True)
        target=dict(author_name="author",title="title body",kind="note")
        self.assertEqual(lib.back_point(tree),(60,171))
        self.assertIs(lib.approved_detail(tree,target),tree)
        for wrong in (dict(target,title="title different"),dict(target,kind="video"),dict(target,author_name="else")):
            with self.assertRaises(TargetUnavailable):lib.approved_detail(tree,wrong)

    def test_failed_inbox_return_does_not_hold_an_already_confirmed_turn(self):
        from phoneflow.assistant import xhs_incoming as incoming
        from phoneflow.adapters import xhs_private_inbox
        root,ph,sch,p,tick,seen=base.XhsWatch.setup_watch(self,media=True,limit="until_stopped")
        event=xhs_private_inbox.arrivals(ph.layout())[0]
        tick()
        ph.active.page="chat"
        for _ in range(3):incoming._queue(root,p["id"],entry=event)
        result=tick()
        self.assertEqual((ph.sends,ph.active.page),(1,"inbox"),result)
        self.assertFalse(incoming._queue(root,p["id"]))

    def test_interrupted_search_only_unwinds_own_query_never_confirmation(self):
        pkg=lib.PACKAGE
        tree,root,_,_=native_inbox(pkg)
        node=n(root,pkg,"android.widget.EditText","[120,95][819,205]",text="公开主题")
        plan=dict(proposal=dict(kind="note",query="公开主题"))
        self.assertEqual(lib.interrupted_view(tree,"x.GlobalSearchActivity",plan),"public")
        node.set("text","另一个搜索")
        self.assertIsNone(lib.interrupted_view(tree,"x.GlobalSearchActivity",plan))
        node.set("text","公开主题")
        self.assertIsNone(lib.interrupted_view(tree,"x.ChatActivity",plan))
        plan["selected"]=dict(kind="note",title="a",author="a")
        for text in ("私信好友","关闭","发送"):
            n(root,pkg,"android.widget.Button","[120,1600][819,1700]",text=text,click=True)
        self.assertIsNone(lib.interrupted_view(tree,"x.NoteDetailActivity",plan))

    def test_followup_during_selection_gets_new_decision_without_a_badge(self):
        ph,sch,plan,tick,stages,sent=self.fixture(change=True)
        tick()
        self.assertEqual(sent,[])
        self.assertEqual(ph.active.page,"chat")
        ph.active.rows.append(dict(actor="customer",kind="text",text="改用文字"))
        ph.active.unread=0
        updated=[]
        def answer(req,deadline):
            updated.append(req["context"]["conversation"][-1]["text"])
            return decision(req,("conversation.draft",dict(text="好的",grounded=False,auto_eligible=True)))
        with patch.object(codex_session.CodexDecision,"complete",side_effect=answer):
            result=tick()
        self.assertEqual((updated,sent,ph.sends),(["改用文字"],[],1),result)
        self.assertEqual(sch.get(plan["id"])["send_status"],{"submitted":1})

    def test_search_recovery_cannot_take_over_after_human_or_epoch_change(self):
        from phoneflow.assistant import xhs_incoming as xi
        ph,sch,p,tick,stages,sent=self.fixture(change=True)
        tick()
        queue=xi._queue(sch.work,p["id"])
        self.assertEqual(len(queue),1)
        run=dict(plan=p["id"],spec=sch.spec(p["id"]),epoch=sch.get(p["id"])["epoch"])
        tree=ph.layout()
        with patch.object(lib,"interrupted_view",return_value="public") as recognize:
            ph.owner_stamp+=1
            xi._recover_media(sch.work,ph,tree,run,queue,lambda:None,lambda x:None)
            ph.owner_stamp-=1
            xi._recover_media(sch.work,ph,tree,dict(run,epoch=-1),queue,lambda:None,lambda x:None)
            recognize.assert_not_called()
            lib.Library.return_value.back_to_inbox.side_effect=lambda t:t
            xi._recover_media(sch.work,ph,tree,run,queue,lambda:None,lambda x:None)
            recognize.assert_called_once()
            lib.Library.return_value.back_to_inbox.assert_called_once_with(tree)
        self.assertEqual((sent,ph.sends),([],0))

    def test_failed_exit_after_submit_cleans_up_without_another_tap(self):
        from phoneflow.assistant import xhs_incoming as xi
        ph,sch,p,tick,stages,sent=self.fixture()
        lib.Library.return_value.back_to_inbox.side_effect=TargetUnavailable
        tick()
        self.assertEqual(len(xi._queue(sch.work,p["id"])),1)
        ph.active.page="inbox"
        tick()
        self.assertEqual((sent,ph.sends),(["note"],0))
        self.assertFalse(xi._queue(sch.work,p["id"]))

    def fixture(self,kind="note",*,empty=False,error=False,stall=False,change=False):
        root,phone,sch,p,tick,_=base.XhsWatch.setup_watch(self,media=True,limit="until_stopped")
        phases=[];sent=[]
        def complete(req,deadline):
            self.assertEqual(req["platform"],"xhs")
            stage=req["context"].get("stage","proposal")
            phases.append(stage)
            if stage=="proposal":
                if "search_outcome" in req["context"] or sent:
                    return decision(req,("conversation.draft",dict(text="还是说下关键一步吧",grounded=False,auto_eligible=True)))
                return decision(req,("conversation.media_plan",dict(kind=kind,query="纸飞机",criteria="折法清晰")))
            if stall:sch.enable(p["id"],False)
            return decision(req,("conversation.choose",dict(number=0 if empty else 1,basis="有折法")))
        def dispatch():
            sent.append(kind)
            if error:raise TargetUnavailable
        def prepare():
            if change:raise TargetUnavailable
            return dispatch
        def resolve(chat,plan,choose,excluded):
            if kind=="sticker":
                if choose("stickers",[{}],[b"preview"]) is None:return None
                return lib.Ready(dict(kind=kind,preview="a"*64),prepare)
            candidate=dict(title="折纸",author_name="作者")
            if choose("notes" if kind=="note" else "videos",[candidate]) is None:return None
            if choose("post" if kind=="note" else "frames",[candidate],[b"pic",b"pic2"]) is None:return None
            return lib.Ready(dict(kind=kind,work_ref="post",title="折纸",author="作者"),prepare)
        library=Mock()
        library.resolve.side_effect=resolve
        def leave():phone.active.page="inbox"
        library.back_to_inbox.side_effect=leave
        library.leave_sticker.side_effect=leave
        if change:library.reopen.side_effect=TargetUnavailable
        else:library.reopen.side_effect=lambda:phone.layout()
        library.restore_sticker_chat.side_effect=lambda:phone.layout()
        for scope in (patch.object(lib,"Library",return_value=library),
                      patch.object(codex_session.CodexDecision,"complete",side_effect=complete)):
            scope.start();self.addCleanup(scope.stop)
        return phone,sch,p,tick,phases,sent

    def test_three_forms_and_following_text_share_one_host(self):
        for kind,steps in (("note",["notes","post"]),("video",["videos","frames"]),("sticker",["stickers"])):
            with self.subTest(kind=kind):
                ph,sch,p,tick,phases,sent=self.fixture(kind)
                result=tick()
                self.assertEqual((phases,sent,ph.sends),(["proposal",*steps],[kind],0),result)
                tick()
                self.assertEqual(sent,[kind])
                ph.active.rows.append(dict(actor="customer",kind="text",text="after"))
                ph.active.unread=1
                result=tick()
                self.assertEqual((ph.sends,sent),(1,[kind]),result)
                self.assertEqual(sch.get(p["id"])["send_status"],{"submitted":2})

    def test_no_match_gets_one_text_decision(self):
        ph,sch,p,tick,stages,sent=self.fixture(empty=True)
        result=tick()
        self.assertEqual((ph.sends,sent,stages),(1,[],["proposal","notes","proposal"]),result)

    def test_uncertain_share_has_no_second_tap_or_text(self):
        ph,sch,p,tick,stages,sent=self.fixture(error=True)
        tick();tick()
        self.assertEqual((ph.sends,sent),(0,["note"]))
        self.assertEqual(sch.get(p["id"])["send_status"],{"unknown":1})

    def test_stop_or_unrestorable_turn_never_submits(self):
        for opt in ({"stall":True},{"change":True}):
            ph,sch,p,tick,stages,sent=self.fixture(**opt)
            result=tick()
            self.assertEqual((ph.sends,sent,sch.get(p["id"])["sent_attempts"]),(0,[],0),result)

    def test_opt_in_only_for_paused_original(self):
        root,ph,sch,p,tick,seen=base.XhsWatch.setup_watch(self,policy=private_watch.XHS_POLICY,limit="until_stopped")
        tick()
        with self.assertRaises(ValueError):private_watch.opt_in_media(sch,p["id"],authorized=True)
        sch.enable(p["id"],False)
        with self.assertRaises(PermissionError):private_watch.opt_in_media(sch,p["id"])
        private_watch.opt_in_media(sch,p["id"],authorized=True)
        plan=sch.enable(p["id"],True,authorized=True,configuration=model.load_settings(root))
        self.assertTrue(plan["auto"]["xhs_media"])
        self.assertTrue(scheduler.until_stopped(sch.spec(p["id"])))
        self.assertEqual(plan["send_status"],{"submitted":1})
        tick()
        self.assertEqual(ph.sends,1)

    def test_private_terms_wrong_platform_or_extra_destination(self):
        for q in ["@朋友","www.example.com","１３８００００００００","验证码1234"]:
            self.assertEqual(reply_choice.search_plan("note",q,"图解",platform="xhs")["status"],"blocked")
        self.assertEqual(reply_choice.search_plan("note","折纸","图解")["status"],"blocked")
        plan=reply_choice.search_plan("note","折纸","图解",platform="xhs")["media_plan"]
        details=dict(kind="note",work_ref="a",title="b",author="c")
        self.assertTrue(private_media.valid_xhs_selection(dict(proposal=plan,selected=details)))
        for detail in (dict(details,recipient="other"),dict(details,kind="video"),dict(details,author="")):
            self.assertFalse(private_media.valid_xhs_selection(dict(proposal=plan,selected=detail)))

    def test_candidate_must_be_in_the_current_platform_and_screen(self):
        provider=Mock()
        for stage,images,app in (("post",[],"xhs"),("post",[b"a"],"douyin"),("frames",[b"one"],"xhs")):
            with self.assertRaises(model.ModelInvalid):
                media_selection.select(provider,"task",1,time.monotonic()+2,stage,{},[{}],images=images,platform=app)
        provider.complete.assert_not_called()

    def test_sticker_grid_has_no_system_buttons_or_offscreen_cells(self):
        pkg=lib.PACKAGE
        tree,root,_,_=native_inbox(pkg)
        field=n(root,pkg,"android.widget.EditText","[220,1480][879,1590]")
        grid=n(root,pkg,"androidx.recyclerview.widget.RecyclerView","[0,1610][1216,2680]")
        for i in range(4):
            box=f"[{i*300+10},1660][{i*300+286},1920]"
            n(grid,pkg,"android.widget.ImageView",box,desc="添加表情" if i==2 else "",click=True)
        n(grid,pkg,"android.widget.ImageView","[10,2570][286,2820]",click=True)
        cells=lib.sticker_cells(tree,field)
        self.assertEqual(len(cells),3)
        self.assertEqual([x[0] for x in cells],[10,310,910])
        grid.set("bounds","[0,100][1216,1450]")
        with self.assertRaises(TargetUnavailable):lib.sticker_cells(tree,field)

    def test_native_sticker_search_separate_from_small_emoji(self):
        pkg=lib.PACKAGE
        tree,root,_,_=native_inbox(pkg)
        editor=n(root,pkg,"android.widget.EditText","[180,1398][786,1518]")
        for i in range(4):
            n(root,pkg,"android.app.ActionBar$Tab",f"[{168+i*156},1548][{324+i*156},1680]",click=True)
        n(root,pkg,"androidx.viewpager.widget.ViewPager","[0,1682][1080,2400]")
        n(root,pkg,"android.widget.ImageView","[36,1548][144,1656]",click=True)
        self.assertEqual(lib.sticker_search_button(tree,editor),(90,1602))
        with self.assertRaises(TargetUnavailable):lib.sticker_sheet(tree,"ok")
        tree,root,_,_=native_inbox(pkg)
        n(root,pkg,"android.widget.TextView","[132,695][948,750]",text="表情搜索")
        n(root,pkg,"android.widget.ImageView","[1080,693][1152,753]",click=True)
        n(root,pkg,"android.widget.EditText","[150,830][918,879]",text="开心")
        self.assertEqual(lib.sticker_sheet(tree,"开心")[1],(1116,723))
        with self.assertRaises(TargetUnavailable):lib.sticker_sheet(tree,"另一个词")
        with self.assertRaises(TargetUnavailable):lib.sticker_sheet(tree)

    def test_sticker_bubble_is_not_an_arbitrary_view(self):
        from phoneflow.adapters.social_private_native import xhs_row
        pkg=lib.PACKAGE
        tree,root,_,_=native_inbox(pkg)
        row=n(root,pkg,"android.widget.LinearLayout","[0,586][1080,1035]")
        shell=n(row,pkg,"android.widget.FrameLayout","[0,675][1080,1035]")
        group=n(shell,pkg,"android.widget.ViewGroup","[48,699][915,1011]")
        avatar=n(group,pkg,"android.widget.RelativeLayout","[48,699][156,813]")
        n(avatar,pkg,"android.widget.ImageView","[48,705][156,813]",click=True)
        box="[180,699][492,1011]"
        bubble=n(group,pkg,"android.widget.FrameLayout",box,click=True)
        bubble.set("long-clickable","true")
        parent=bubble
        for role in ("LinearLayout","LinearLayout","FrameLayout","FrameLayout","View"):
            parent=n(parent,pkg,"android.widget."+role,box)
        self.assertEqual(xhs_row(row,1080)["preview_rect"],(180,699,492,1011))
        parent.set("bounds","[180,700][492,1011]")
        self.assertIsNone(xhs_row(row,1080))
