"""Release-candidate handset parking; fixture pixels only, no real device."""
import time
from contextlib import ExitStack,nullcontext
from pathlib import Path
from unittest import TestCase
from unittest.mock import Mock,patch
from phoneflow.adapters import wechat_inbox_visual as visual
from phoneflow.assistant import wechat_watch as watch
from phoneflow.device.android import LayoutUnavailable
from phoneflow.device.commands import PhoneOwnerActive,Control

W,H=640,1280
COMPONENT=(b"0",b"com.tencent.mm.ui.LauncherUI")
def footer(*active):
    image=bytearray(4*W*H)
    for tab in active:
        for y in range(round(H*.925),round(H*.96)):
            a=round(W*(tab*.25+.10));b=round(W*(tab*.25+.15))
            image[4*(y*W+a):4*(y*W+b)]=bytes((75,190,40,255))*(b-a)
    return image

class ParkingTests(TestCase):
    def test_green_first_tab_and_other_tabs(self):
        self.assertTrue(visual.selected_wechat_tab(W,H,footer(0)))
        for active in ((),(1,),(2,),(3,),(0,2)):
            self.assertFalse(visual.selected_wechat_tab(W,H,footer(*active)),active)
        self.assertFalse(visual.selected_wechat_tab(W,H,b""))

    def park(self,*,active=(0,),component=COMPONENT,keyboard=False,footer_ok=True,changed=False,human=False,slow=False,plan_seconds=30):
        sch=Mock(work=Path("unused"));sch.current.return_value=True
        run={"spec":{}}
        phone=Mock()
        phone.layout.side_effect=LayoutUnavailable
        clock=[100.0]
        if slow:
            phone.control=Control(run_timeout=8)
            phone.control.deadline=108.0
            def slow_layout():
                clock[0]+=9.0
                raise LayoutUnavailable()
            phone.layout.side_effect=slow_layout
            phone.require_focus.side_effect=lambda *a,**kw:phone.control.remaining()
        else:phone.control.remaining.return_value=10
        phone.keyboard_visible.return_value=keyboard
        phone.focused_component.return_value=component
        if changed:phone.focused_component.side_effect=[COMPONENT,(b"10",COMPONENT[1])]
        state=Mock(status="ready")
        if human:phone.guard_call.side_effect=PhoneOwnerActive
        with ExitStack() as st:
            if slow:st.enter_context(patch.object(time,"monotonic",side_effect=lambda:clock[0]))
            st.enter_context(patch.object(watch,"unchanged",return_value=({"_lock_key":"fixture","apps":{"wechat":{"profile":"main"}}},"serial","service")))
            lock=st.enter_context(patch("phoneflow.device.queue.Foreground")).return_value
            lock.try_acquire.return_value=True
            st.enter_context(patch("phoneflow.device.screen.connected_phone",return_value=phone))
            st.enter_context(patch("phoneflow.device.human_priority.observe",return_value=nullcontext(object())))
            st.enter_context(patch("phoneflow.device.human_priority.admission",return_value=state))
            st.enter_context(patch("phoneflow.device.windows_ocr.pixels",return_value=(W,H,footer(*active))))
            ocr=st.enter_context(patch("phoneflow.device.windows_ocr.locations",return_value=[]))
            st.enter_context(patch.object(visual,"button",side_effect=None if footer_ok else LayoutUnavailable,return_value=(80,1240)))
            if human:
                with self.assertRaises(PhoneOwnerActive):watch.park_for_other_platform(sch,run,time.monotonic()+plan_seconds)
                ok=False
            else:ok=watch.park_for_other_platform(sch,run,time.monotonic()+plan_seconds)
            assert lock.release.call_count==1
        return ok,phone,ocr

    def test_dark_list_without_heading_can_park(self):
        ok,phone,ocr=self.park()
        self.assertTrue(ok);phone.key.assert_called_once_with("HOME")
        self.assertEqual(ocr.call_count,1)

    def test_visual_fallback_has_separate_park_budget(self):
        ok,phone,_=self.park(slow=True)
        self.assertTrue(ok);phone.key.assert_called_once_with("HOME")
        self.assertEqual(phone.control.deadline,120.0)

    def test_visual_fallback_respects_original_occurrence_deadline(self):
        ok,phone,_=self.park(slow=True,plan_seconds=8)
        self.assertFalse(ok);phone.key.assert_not_called()
        self.assertEqual(phone.control.deadline,108.0)

    def test_no_home_when_wrong_tab_or_account_or_editor(self):
        for options in ({"active":(2,)},{"component":(b"10",COMPONENT[1])},{"keyboard":True},
                        {"footer_ok":False},{"changed":True},{"human":True}):
            with self.subTest(options=options):
                ok,phone,_=self.park(**options)
                self.assertFalse(ok);phone.key.assert_not_called()

class MiniProgramPreventionTests(TestCase):
    tabs=[("微信",(80,1245)),("通讯录",(240,1245)),("发现",(400,1245))]
    def scan(self,frames,hits):
        phone=Mock();phone.keyboard_visible.return_value=False;phone.capture.return_value=b"synthetic"
        ctx=Mock();ctx.control.remaining.return_value=30
        with ExitStack() as st:
            st.enter_context(patch("phoneflow.device.windows_ocr.locations",return_value=self.tabs))
            st.enter_context(patch("phoneflow.device.windows_ocr.pixels",side_effect=[(W,H,b) for b in frames]))
            st.enter_context(patch.object(visual,"recover_list",side_effect=lambda p,c,png,w,h,data:(png,w,h,data)))
            st.enter_context(patch.object(visual,"red_boxes",side_effect=lambda w,h,d,r: [(55,150,68,163)] if r[1]==.08 else [(80,1180,90,1190),(100,1180,111,1191)]))
            st.enter_context(patch.object(visual,"page_matches",side_effect=hits))
            result=visual.scan(phone,ctx,Mock(),"main",{"test"},list_only=True)
        return phone,result

    def test_at_top_when_target_found_no_more_actions(self):
        phone,result=self.scan([footer(0)],[{"test":[(True,None,False)]}])
        self.assertIn("test",result[0])
        phone.swipe.assert_not_called();phone.shell.assert_not_called()

    def test_stable_list_unknown_top_never_pulls_down(self):
        phone,result=self.scan([footer(0),footer(0)],[{},{}])
        self.assertEqual(result[1],2);self.assertEqual(phone.swipe.call_count,1)
        x,start,x2,end,_=phone.swipe.call_args.args
        self.assertGreater(start,end)
        phone.shell.assert_not_called()

    def test_dynamic_new_badge_does_not_get_lost_at_same_viewport(self):
        first=footer(0);second=bytearray(first)
        # A status/badge changes but avatar structure is stable.
        y,x=200,100;second[4*(y*W+x):4*(y*W+x)+4]=bytes((0,0,255,255))
        self.assertTrue(visual.same_viewport(visual.viewport_marker(W,H,first),visual.viewport_marker(W,H,second)))
        phone,result=self.scan([first,second],[{},{"test":[(True,None,False)]}])
        self.assertIn("test",result[0])
        self.assertEqual(phone.swipe.call_count,1)
        self.assertGreater(phone.swipe.call_args.args[1],phone.swipe.call_args.args[3])

    def test_other_tab_one_verified_transition_and_human_preempts(self):
        phone=Mock();phone.keyboard_visible.return_value=False;phone.capture.return_value=b"next"
        phone.focused_component.return_value=COMPONENT
        ctx=Mock();ctx.control.remaining.return_value=20
        with patch("phoneflow.device.windows_ocr.locations",return_value=self.tabs), \
             patch("phoneflow.device.windows_ocr.pixels",return_value=(W,H,footer(0))):
            result=visual.recover_list(phone,ctx,b"other",W,H,footer(2))
            self.assertEqual(result[0],b"next")
            phone.tap.assert_called_once_with(80,1245);phone.key.assert_not_called()
            phone.reset_mock();phone.guard_call.side_effect=PhoneOwnerActive
            with self.assertRaises(PhoneOwnerActive):visual.recover_list(phone,ctx,b"other",W,H,footer(2))
            phone.tap.assert_not_called();phone.key.assert_not_called()

    def test_unknown_selected_tab_never_assumed_as_list(self):
        with self.assertRaises(LayoutUnavailable):visual.verified_list_point(W,H,footer(),lambda region:self.tabs)
        with self.assertRaises(LayoutUnavailable):visual.verified_list_point(W,H,footer(3),lambda region:self.tabs)
        self.assertEqual(visual.verified_list_point(W,H,footer(0),lambda region:self.tabs),(80,1245))

    def test_embedded_chat_returned_to_list_before_history_pull(self):
        from phoneflow.adapters import wechat_context_visual as context
        phone=Mock();phone.focused_component.return_value=COMPONENT
        phone.capture.side_effect=[b"chat",b"list"]
        phone.keyboard_visible.return_value=False
        ctx=Mock();ctx.control.remaining.return_value=30
        latest=[{"speaker":"customer","text":"new synthetic message"}]
        with patch("phoneflow.device.windows_ocr.pixels",return_value=(W,H,b"pixels")), \
             patch("phoneflow.device.windows_ocr.locations",return_value=[]), \
             patch.object(context,"embedded_composer",side_effect=[True,False]), \
             patch.object(context,"title_matches",return_value=True), \
             patch.object(context,"extract",return_value=(latest,0)):
            result=context.read(phone,ctx,Mock(),"main","test")
        self.assertEqual(result["messages"],latest)
        self.assertTrue(result["history_gap"])
        phone.swipe.assert_not_called();phone.key.assert_not_called()
