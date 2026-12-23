from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock,MagicMock,patch
from types import SimpleNamespace
from phoneflow.adapters import wechat_inbox as wx


def text(speaker,value):return {"speaker":speaker,"text":value}
def view(*rows):return {"messages":list(rows),"unclassified_lines":0}

class TargetWatch(TestCase):
    def setUp(self):
        self.work=Path(self.enterContext(TemporaryDirectory()));self.identity="phone";self.name="Demo_contact"
        wx.save_scope(self.work,self.identity,"main",[self.name]);self.old=view(text("customer","first"),text("operator","sent"),text("operator","hello"))
    def observe(self,data,key="p"):
        return wx.watch_observe(self.work,self.identity,"main",self.name,key,data)
    def test_baseline_then_new_deduplicated(self):
        self.assertEqual(self.observe(self.old),("baseline",0))
        self.assertEqual(self.observe(self.old),("unchanged",0))
        new=view(*self.old["messages"],text("customer","new question"))
        self.assertEqual(self.observe(new),("new",1));self.assertEqual(wx.pending(self.work,self.identity,"main",{self.name})[0]["state"],"needs_review")
        self.assertEqual(self.observe(new),("unchanged",0))
    def test_no_overlap_no_guess_new_plan_no_adoption(self):
        self.observe(self.old);self.assertEqual(self.observe(view(text("customer","different"))),("uncertain",0))
        self.assertEqual(self.observe(view(text("customer","different")),"new"),("baseline",0))
        self.assertEqual(wx.pending(self.work,self.identity,"main",{self.name}),[])
    def test_new_message_after_old_reopened_only(self):
        wx.mark(self.work,self.identity,"main",{self.name:(1,"pending")});rev=wx.store_context(self.work,self.identity,"main",self.name,self.old)
        wx.disposition(self.work,self.identity,"main",self.name,rev,"pending","handoff");rev=wx.get_context(self.work,self.identity,"main",self.name)["revision"]
        wx.disposition(self.work,self.identity,"main",self.name,rev,"handoff","reopen")
        self.observe(self.old);self.assertEqual(wx.pending(self.work,self.identity,"main",{self.name})[0]["state"],"reopened")
        self.observe(view(*self.old["messages"],text("customer","new")))
        self.assertEqual(wx.pending(self.work,self.identity,"main",{self.name})[0]["state"],"needs_review")
    def test_dedicated_action_reads_one_view_and_not_list(self):
        ctx=SimpleNamespace(output_dir=self.work/"outputs"/"id");phone=Mock()
        with patch("phoneflow.adapters.wechat_context_visual.read",return_value=self.old) as read:
            action=wx.action(phone,Mock(),{"search_mode":"windows_ocr"},self.identity)
            output=action.execute(ctx,account="main",watch_target=self.name,watch_key="p")
        self.assertEqual(output["watch_state"],"baseline");self.assertEqual(read.call_args.kwargs,{"max_screens":1,"prefer_search":True,"stay":True,"verify_unread":True});phone.swipe.assert_not_called()

    def test_one_view_main_chat_skips_relaunch_and_does_not_leave(self):
        from phoneflow.adapters import wechat_context_visual as v
        phone=Mock();phone.focused_component.return_value=(b"0",b"com.tencent.mm.ui.chatting.ChattingUI");phone.capture.return_value=b"one"
        ctx=SimpleNamespace(control=SimpleNamespace(remaining=lambda:30));launch=Mock();ocr=Mock()
        ocr.pixels.return_value=(800,1600,b"pixels");ocr.locations.return_value=[(self.name,(420,120))]
        with patch.dict("sys.modules",{"phoneflow.device.windows_ocr":ocr}),patch.object(v,"extract",return_value=(self.old["messages"],0)):
            result=v.read(phone,ctx,launch,"main",self.name,{},max_screens=1,prefer_search=True,stay=True)
        self.assertEqual(result["messages"],self.old["messages"]);launch.assert_not_called();phone.swipe.assert_not_called();phone.key.assert_not_called()

    def test_unknown_or_handoff_not_reopened_by_direct_watch(self):
        for mode in ("handoff","send_unknown"):
            with TemporaryDirectory() as d:
                w=Path(d);wx.save_scope(w,self.identity,"main",[self.name]);wx.mark(w,self.identity,"main",{self.name:(1,"pending")});rev=wx.store_context(w,self.identity,"main",self.name,self.old)
                if mode=="handoff":wx.disposition(w,self.identity,"main",self.name,rev,"pending","handoff")
                else:wx.finish(w,self.identity,"main",self.name,rev,"unknown")
                wx.watch_observe(w,self.identity,"main",self.name,"p",self.old)
                result=wx.watch_observe(w,self.identity,"main",self.name,"p",view(*self.old["messages"],text("customer","news")))
                self.assertEqual(result,("manual",0));self.assertEqual(wx.pending(w,self.identity,"main",{self.name})[0]["state"],mode)

    def test_old_positioned_unreadable_does_not_poison_fully_readable_new_turn(self):
        from phoneflow.assistant.wechat_reply import customer_text_ready
        older={"speaker":"customer","type":"unreadable","text":None}
        data=view(older,text("operator","sent"),text("customer","new"));data["unclassified_lines"]=1
        self.assertTrue(customer_text_ready(data))
        self.assertFalse(customer_text_ready({**data,"unclassified_lines":2}))
        self.assertFalse(customer_text_ready({**data,"history_gap":True}))
        self.assertFalse(customer_text_ready({**data,"messages":[text("operator","sent"),older,text("customer","new")]}))
        self.assertFalse(customer_text_ready({**data,"messages":[older,{"speaker":"operator","type":"unreadable","text":None},text("customer","new")]}))

    def test_identical_customer_text_after_distinct_outgoing_anchor_is_new_once(self):
        old=view(text("customer","hello"),text("operator","distinct"),text("operator","hello"));self.observe(old)
        new=view(*old["messages"],text("customer","hello"))
        self.assertEqual(self.observe(new),("new",1));self.assertEqual(self.observe(new),("unchanged",0))

    def test_externally_authorized_window_excludes_late_model_completion(self):
        from datetime import datetime,timezone
        from phoneflow.assistant import scheduler
        spec={"offset_minutes":480,"window_start":840,"window_end":1001,"end":10**12}
        self.assertTrue(scheduler.inside(spec,datetime(2026,12,23,8,40,59,tzinfo=timezone.utc).timestamp()))
        self.assertFalse(scheduler.inside(spec,datetime(2026,12,23,8,41,0,tzinfo=timezone.utc).timestamp()))

    def test_success_modal_restores_main_without_touching_send(self):
        from phoneflow.adapters.wechat import restore_sent_dialog
        phone=Mock();phone.control.remaining.return_value=30;phone.focused_component.side_effect=[(b"0",b"com.tencent.mm.ui.transmit.SendAppMessageWrapperUI"),(b"0",b"com.tencent.mm.ui.chatting.ChattingUI"),(b"0",b"com.tencent.mm.ui.LauncherUI")]
        local=Mock();local.locations.side_effect=[[("已发送",(600,1180)),("留在微信",(850,1674))],[(self.name,(570,180))],[("微信",(150,2644)),("通讯录",(450,2644)),("发现",(760,2644))]];local.pixels.return_value=(1216,2688,b"pixels")
        with patch.dict("sys.modules",{"phoneflow.device.windows_ocr":local}):self.assertTrue(restore_sent_dialog(phone,self.name))
        phone.tap.assert_called_once_with(850,1674);phone.key.assert_called_once_with("BACK")
    def test_no_success_text_never_taps_unknown_dialog(self):
        from phoneflow.adapters.wechat import restore_sent_dialog
        phone=Mock();phone.control.remaining.return_value=30;phone.focused_component.return_value=(b"0",b"com.tencent.mm.ui.transmit.SendAppMessageWrapperUI")
        local=Mock();local.locations.return_value=[("发送",(850,1674)),("留在微信",(800,1800))]
        with patch.dict("sys.modules",{"phoneflow.device.windows_ocr":local}):self.assertFalse(restore_sent_dialog(phone,self.name))
        phone.tap.assert_not_called();phone.key.assert_not_called()

    def test_exact_contact_text_on_launcher_is_not_chat_title(self):
        from phoneflow.adapters import wechat_context_visual as v
        from phoneflow.device.android import LayoutUnavailable
        phone=Mock();phone.focused_component.return_value=(b"0",b"com.tencent.mm.ui.LauncherUI");phone.capture.return_value=b"list"
        def focus(package,activity=None):
            if activity=="ChattingUI":raise LayoutUnavailable
        phone.require_focus.side_effect=focus
        ctx=SimpleNamespace(control=SimpleNamespace(remaining=lambda:30));ocr=Mock();ocr.pixels.return_value=(800,1600,b"pixels");ocr.locations.return_value=[(self.name,(420,120))]
        with patch.dict("sys.modules",{"phoneflow.device.windows_ocr":ocr}),patch.object(v,"extract") as extract,patch("phoneflow.adapters.wechat_inbox_visual.recover_list",side_effect=LayoutUnavailable()):
            with self.assertRaises(LayoutUnavailable):v.read(phone,ctx,Mock(),"main",self.name,{},max_screens=1,prefer_search=True,stay=True)
        extract.assert_not_called()

    def test_embedded_launcher_chat_uses_verified_composer(self):
        from phoneflow.adapters import wechat_context_visual as v
        from phoneflow.device.android import LayoutUnavailable
        phone=Mock();phone.focused_component.return_value=(b"0",b"com.tencent.mm.ui.LauncherUI");phone.capture.return_value=b"chat"
        def focus(package,activity=None):
            if activity=="ChattingUI":raise LayoutUnavailable
        phone.require_focus.side_effect=focus;ctx=SimpleNamespace(control=SimpleNamespace(remaining=lambda:30));ocr=Mock();ocr.pixels.return_value=(800,1600,b"pixels")
        def labels(png,region,*args):return [("可按住 转文字",(400,1510))] if region==(0,.89,1,.11) else [(self.name,(420,120))]
        ocr.locations.side_effect=labels;launch=Mock()
        with patch.dict("sys.modules",{"phoneflow.device.windows_ocr":ocr}),patch.object(v,"extract",return_value=(self.old["messages"],0)):
            data=v.read(phone,ctx,launch,"main",self.name,{},max_screens=1,prefer_search=True,stay=True)
        self.assertEqual(data["messages"],self.old["messages"]);launch.assert_not_called()

    def test_confirmed_send_anchor_handles_changed_older_ocr_without_guessing(self):
        old=view(text("operator","old OCR A"),text("customer","prior question"));self.observe(old)
        wx.mark(self.work,self.identity,"main",{self.name:(1,"pending")});rev=wx.store_context(self.work,self.identity,"main",self.name,old);wx.save_draft(self.work,self.identity,"main",self.name,rev,"sent reply");wx.finish(self.work,self.identity,"main",self.name,rev,"submitted")
        new=view(text("operator","old OCR B"),text("customer","prior question"),text("operator","sent\nreply"),text("customer","new question"))
        fake=MagicMock();fake.__enter__.return_value.db.execute.return_value.fetchone.return_value=("submitted",)
        with patch("phoneflow.storage.open_store",return_value=fake):self.assertEqual(self.observe(new),("new",1))
        self.assertEqual(self.observe(new),("unchanged",0))
    def test_no_receipt_no_fallback_anchor(self):
        old=view(text("operator","old OCR A"),text("customer","prior question"));self.observe(old)
        wx.mark(self.work,self.identity,"main",{self.name:(1,"pending")});rev=wx.store_context(self.work,self.identity,"main",self.name,old);wx.save_draft(self.work,self.identity,"main",self.name,rev,"sent reply");wx.finish(self.work,self.identity,"main",self.name,rev,"submitted")
        new=view(text("operator","old OCR B"),text("customer","prior question"),text("operator","sent reply"),text("customer","new question"))
        fake=MagicMock();fake.__enter__.return_value.db.execute.return_value.fetchone.return_value=None
        with patch("phoneflow.storage.open_store",return_value=fake):self.assertEqual(self.observe(new),("uncertain",0))

    def test_picker_prefers_unique_recent_chat_not_duplicate_forward_strip(self):
        from phoneflow.adapters.wechat import share_point
        from phoneflow.publishing import TargetUnavailable
        labels=[("选择一个聊天",(600,180)),("最近转发",(120,490)),("最近聊天",(130,1014))]
        a=("Demo_contact",(135,792));b=("Demo_contact",(327,1166))
        self.assertEqual(share_point("Demo_contact",1216,2688,labels,[a,b],False),b[1])
        with self.assertRaises(TargetUnavailable):share_point("Demo_contact",1216,2688,labels,[a,b,("Demo_contact",(327,1400))],False)


    def test_native_unread_after_exact_chat_badge_recovers_changed_history(self):
        self.observe(self.old)
        new=view(text("operator","different earlier text"),text("customer","new message"))
        self.assertEqual(self.observe(new),("uncertain",0))
        self.assertEqual(self.observe({**new,"verified_unread_badge":True}),("new",1))
        self.assertEqual(self.observe(new),("unchanged",0))

    def test_no_badge_no_inferred_new_turn_from_unrelated_history(self):
        self.observe(self.old)
        new=view(text("customer","no visible prior operator"))
        self.assertEqual(self.observe({**new,"verified_unread_badge":True}),("uncertain",0))
        self.assertEqual(wx.pending(self.work,self.identity,"main",{self.name}),[])

    def test_media_only_new_turn_is_preserved_not_silently_dropped(self):
        from phoneflow.assistant.wechat_reply import customer_text_ready
        self.observe(self.old)
        new=view(*self.old["messages"],{"speaker":"customer","type":"image","text":None})
        self.assertEqual(self.observe(new),("new",1))
        self.assertFalse(customer_text_ready(new))
        self.assertEqual(self.observe(new),("unchanged",0))

    def test_proven_manual_response_clears_pending_automatic_intent(self):
        old=view(text("operator","hello"),text("customer","question"))
        self.observe(old)
        wx.mark(self.work,self.identity,"main",{self.name:(1,"pending")})
        rev=wx.store_context(self.work,self.identity,"main",self.name,old)
        wx.save_draft(self.work,self.identity,"main",self.name,rev,"auto reply",auto_intent={"plan":"p","epoch":1,"reply_kind":"general"})
        self.assertEqual(self.observe(view(*old["messages"],text("operator","actual manual response"))),("operator_latest",0))
        self.assertEqual(wx.get_context(self.work,self.identity,"main",self.name)["handling_state"],"no_reply")
        self.assertIsNone(wx.automatic_intent(self.work,self.identity,"main",self.name,rev,"p",1))

    def test_safe_turn_comparison_never_ignores_actual_latest_changes(self):
        from phoneflow.assistant.wechat_reply import same_latest_turn
        a=view(text("customer","older OCR A"),text("operator","last sent"),text("customer","new message"))
        b=view(text("customer","older OCR B"),text("operator","last sent"),text("customer","new message"))
        self.assertTrue(same_latest_turn(a,b))
        self.assertFalse(same_latest_turn(a,view(*b["messages"],text("customer","one more"))))
        self.assertFalse(same_latest_turn(a,view(*b["messages"],text("operator","already replied"))))
        self.assertFalse(same_latest_turn(a,{**b,"unclassified_lines":1}))
        self.assertFalse(same_latest_turn(a,view(text("operator","different anchor"),text("customer","new message"))))


    def test_known_subscription_feed_returns_to_verified_main_list(self):
        from phoneflow.adapters.wechat_inbox_visual import recover_list
        phone=Mock();phone.focused_component.return_value=(b"0",b"com.tencent.mm.plugin.brandservice.ui.flutter.BizFlutterTLFlutterViewActivity")
        phone.keyboard_visible.return_value=False;phone.capture.return_value=b"main"
        local=Mock();local.pixels.return_value=(1216,2688,b"pixels")
        local.locations.return_value=[("微信",(150,2644)),("通讯录",(450,2644)),("发现",(760,2644))]
        ctx=SimpleNamespace(control=SimpleNamespace(remaining=lambda:30))
        with patch.dict("sys.modules",{"phoneflow.device.windows_ocr":local}):
            self.assertEqual(recover_list(phone,ctx,b"feed",1216,2688,b"pixels"),(b"main",1216,2688,b"pixels"))
        phone.key.assert_called_once_with("BACK");phone.tap.assert_not_called()


    def test_actual_new_variant_chat_activity_uses_exact_title_without_relaunch(self):
        from phoneflow.adapters import wechat_context_visual as v
        phone=Mock();phone.focused_component.return_value=(b"0",b"com.tencent.mm.ui.chatting.variants.ChattingMainUI");phone.capture.return_value=b"one"
        ctx=SimpleNamespace(control=SimpleNamespace(remaining=lambda:30));launch=Mock();ocr=Mock()
        ocr.pixels.return_value=(800,1600,b"pixels");ocr.locations.return_value=[(self.name,(420,120))]
        with patch.dict("sys.modules",{"phoneflow.device.windows_ocr":ocr}),patch.object(v,"extract",return_value=(self.old["messages"],0)):
            result=v.read(phone,ctx,launch,"main",self.name,{},max_screens=1,prefer_search=True,stay=True)
        self.assertEqual(result["messages"],self.old["messages"]);launch.assert_not_called();phone.key.assert_not_called()


    def test_confirmed_embedded_chat_is_restored_after_send(self):
        from phoneflow.adapters.wechat import restore_sent_dialog
        phone=Mock();phone.control.remaining.return_value=30;phone.keyboard_visible.return_value=False
        phone.focused_component.return_value=(b"0",b"com.tencent.mm.ui.LauncherUI")
        local=Mock();local.pixels.return_value=(1216,2688,b"pixels")
        local.locations.side_effect=[[("可按住 转文字",(600,2580))],[(self.name,(600,180))],[("微信",(150,2644)),("通讯录",(450,2644)),("发现",(760,2644))]]
        with patch.dict("sys.modules",{"phoneflow.device.windows_ocr":local}):
            self.assertTrue(restore_sent_dialog(phone,self.name))
        phone.key.assert_called_once_with("BACK");phone.tap.assert_not_called()


    def test_manual_keyboard_preempts_customer_service_without_capturing_or_launching(self):
        from phoneflow.adapters import wechat_context_visual as v
        from phoneflow.device.commands import PhoneOwnerActive
        phone=Mock();phone.keyboard_visible.return_value=True;launch=Mock()
        with self.assertRaises(PhoneOwnerActive):v.read(phone,Mock(),launch,"main",self.name,{})
        launch.assert_not_called();phone.capture.assert_not_called();phone.key.assert_not_called()


    def test_success_receipt_is_recorded_before_cleanup_and_not_invented(self):
        from phoneflow.adapters.wechat import restore_sent_dialog
        from phoneflow.device.android import LayoutUnavailable
        phone=Mock();phone.control.remaining.return_value=30
        phone.focused_component.return_value=(b"0",b"com.tencent.mm.ui.transmit.SendAppMessageWrapperUI")
        local=Mock();local.locations.return_value=[("已发送",(600,1180)),("留在微信",(850,1674))]
        callback=Mock();phone.tap.side_effect=LayoutUnavailable()
        with patch.dict("sys.modules",{"phoneflow.device.windows_ocr":local}):
            with self.assertRaises(LayoutUnavailable):restore_sent_dialog(phone,self.name,expected_user=b"0",on_receipt=callback)
        callback.assert_called_once()
        callback.reset_mock();local.locations.return_value=[("发送",(600,1180)),("留在微信",(850,1674))]
        phone.tap.reset_mock()
        with patch.dict("sys.modules",{"phoneflow.device.windows_ocr":local}):self.assertFalse(restore_sent_dialog(phone,self.name,on_receipt=callback))
        callback.assert_not_called();phone.tap.assert_not_called()


    def test_android_instance_change_changes_scope_identity_without_migrating_main(self):
        b={"device_id":"test-device","stable":True}
        old={"profile":"main","chooser":"fixed","chooser_tap":[1,2]}
        primary=wx.identity(b,old)
        self.assertEqual(wx.identity(b,{**old,"android_user_id":0,"share_chooser_index":0}),primary)
        self.assertNotEqual(wx.identity(b,{**old,"share_chooser_index":1}),primary)
        self.assertNotEqual(wx.identity(b,{**old,"android_user_id":999}),primary)


    def test_ime_preflight_dismisses_only_a_proven_empty_focused_editor(self):
        from phoneflow.adapters.wechat_context_visual import ime_preflight
        from phoneflow.device.commands import PhoneOwnerActive
        from xml.etree import ElementTree
        def editor(value,password="false"):
            return ElementTree.fromstring(f'<hierarchy><node package="com.tencent.mm" class="android.widget.EditText" bounds="[100,100][500,200]" focused="true" password="{password}" text="{value}"/></hierarchy>')
        for value,pw,allow in (("","false",True),("draft","false",False),("","true",False)):
            phone=Mock();phone.focused_component.return_value=(b"0",b"com.tencent.mm.ui.chatting.variants.ChattingMainUI")
            phone.layout.return_value=editor(value,pw)
            phone.keyboard_visible.side_effect=[True,True,False] if allow else [True]
            if allow:
                ime_preflight(phone,{})
                phone.key.assert_called_once_with("BACK")
            else:
                with self.assertRaises(PhoneOwnerActive):ime_preflight(phone,{})
                phone.key.assert_not_called();phone.tap.assert_not_called()
        phone=Mock();phone.keyboard_visible.return_value=True;phone.focused_component.return_value=(b"999",b"com.tencent.mm.ui.chatting.variants.ChattingMainUI")
        with self.assertRaises(PhoneOwnerActive):ime_preflight(phone,{})
        phone.layout.assert_not_called();phone.key.assert_not_called()

    def test_ime_top_parses_only_one_visible_nonzero_inset(self):
        from phoneflow.device.android import Android
        phone=Mock();phone.shell.return_value=b"InsetsSource id=3 type=ime frame=[0,1721][1216,2688] visible=true\nInsetsSource type=ime frame=[0,0][0,0] visible=false"
        self.assertEqual(Android.ime_top(phone),1721)
        phone.shell.return_value+=b"\nInsetsSource type=ime frame=[0,1500][1216,2688] visible=true"
        self.assertIsNone(Android.ime_top(phone))


    def test_visual_empty_editor_guard_rejects_text_and_green_send(self):
        from phoneflow.adapters.wechat_context_visual import editor_empty_pixels
        w,h,top=800,1600,1000
        image=bytearray(bytes((42,42,42,255))*(w*h))
        def block(x1,y1,x2,y2,color):
            for y in range(y1,y2):
                for x in range(x1,x2):
                    i=4*(y*w+x);image[i:i+4]=bytes((*color,255))
        # Empty field plus a contrasting right-side control.
        block(700,925,712,947,(230,230,230))
        self.assertTrue(editor_empty_pixels(w,h,image,top))
        # A previous outgoing green chat bubble lies immediately ABOVE the
        # composer. It must not be mistaken for its green Send control.
        block(660,862,780,896,(80,180,30))
        self.assertTrue(editor_empty_pixels(w,h,image,top))
        block(140,932,160,949,(210,210,210))
        self.assertFalse(editor_empty_pixels(w,h,image,top))
        block(140,932,160,949,(42,42,42))
        block(660,914,780,962,(80,180,30))
        self.assertFalse(editor_empty_pixels(w,h,image,top))
