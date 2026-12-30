"""Public visual browsing. Isolated provider, fake evdev and simulated v3 radio."""
from contextlib import contextmanager, nullcontext
from io import BytesIO
import json
from pathlib import Path
import tempfile
import time
from threading import Event
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch
from xml.etree import ElementTree as ET

from phoneflow.__main__ import parse_args
from phoneflow.assistant import ble_navigation as nav, screen_recovery, visual_interruptions as visual
from phoneflow.console.access import AccessError
from phoneflow.device import ble_navigation as ble, ble_observation as obs
from phoneflow.device.android import LayoutUnavailable
from phoneflow.device.commands import HidUncertain
from tests.test_m53_hid import bound_phone, Radio, LINK, DY, XHS
from tests.test_m53_integration import call, DIALOG


class Pixels(TestCase):
    def test_semantic_arrow_in_unlabelled_button(self):
        display=SimpleNamespace(width=1080,height=2400)
        xml=f"""<hierarchy><node package="{XHS}" enabled="true" clickable="true" bounds="[0,87][114,243]">
          <node package="{XHS}" enabled="true" clickable="false" content-desc="返回" bounds="[48,132][114,198]"/>
        </node></hierarchy>"""
        self.assertEqual(visual._back_points(ET.fromstring(xml),XHS,display),{(81,165)})
        for change in (xml.replace("114,243","1080,243"),xml.replace("返回","丢弃"),
                       xml.replace("48,132","140,132").replace("114,198","200,198"),
                       xml.replace('enabled="true"','enabled="false"')):
            self.assertFalse(visual._back_points(ET.fromstring(change),XHS,display))

    def test_getevent_requires_vertical_motion_while_pressed(self):
        start=b"EV_REL REL_Y ffffffff\nEV_KEY BTN_MOUSE DOWN\n"
        end=b"EV_KEY BTN_MOUSE UP\n"
        for movement in (b"",b"EV_REL REL_Y 0000000a\n",b"EV_REL REL_X 00000010\n"):
            self.assertFalse(obs.matches(start+movement+end,("next",))["matched"])
        drag=start+b"EV_REL REL_Y fffffff0\n"*45+end
        self.assertTrue(obs.matches(drag*4,("next",)*4)["matched"])
        self.assertTrue(obs.matches(drag+b"EV_REL REL_X 00000010\n",("next","move"))["matched"])

    def test_opaque_drawn_cross_no_labels_or_tree(self):
        w,h=540,1080
        for fg,bg in ((0,240),(250,12)):
            data=bytearray([bg]*(w*h*4))
            for dx in range(-9,10):
                for dy in (dx,-dx):
                    for d in (-1,0,1):
                        i=4*((618+dy)*w+455+dx+d)
                        data[i:i+4]=bytes([fg])*4
            pts=visual.close_marks(w,h,data)
            self.assertEqual(len(pts),1)
            self.assertLessEqual(max(abs(pts[0][0]-455),abs(pts[0][1]-618)),1)
        self.assertEqual(visual.close_marks(540,1080,b""),[])
        self.assertEqual(visual.close_marks(540,1080,bytes(w*h*4)),[])


class PublicVision(TestCase):
    def setUp(self):
        folder=tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.work=Path(folder.name)
        self.radio=Radio()
        pointer=dict(width=1080,height=2400,travel_x=410,travel_y=902,step=26)
        link={**LINK,"pointer":pointer}
        self.p=p=bound_phone(pointer=pointer)
        p.transport.package=DY
        p.keyboard_visible=Mock(return_value=False)
        p.capture=Mock(return_value=b"private-pixels-never-logged")
        self.held=False
        self.options=(("icon-1",(1002,1447)),)
        self.patch=bytes(81)
        self.images=0
        self.decode_frame=visual._pixels
        def pixels(png,limit):
            self.images+=1
            return (1080,2400),b"\xff\xd8"+bytes([self.images]),self.options,(self.patch,)*len(self.options)
        @contextmanager
        def target(*args,**kwargs):
            self.assertFalse(self.held)
            self.held=True
            try:yield p,{}
            finally:self.held=False
        self.access=SimpleNamespace(identities={"lab":"v1"},profiles={"lab":"a"},
                                    reply_profiles={"lab":"one"},target=target)
        self.responses=[]
        self.messages=[]
        def complete(req,until):
            self.assertFalse(self.held)
            self.messages.append(req)
            response=self.responses.pop(0)
            if callable(response):return response(req)
            tool,args=response
            return call(req,tool,**args)
        self.provider=SimpleNamespace(complete=complete)
        for obj,key,value in [
            (nav,"route",lambda *a:(self.access,link)),
            (ble,"serial_link",lambda port:nullcontext(self.radio)),
            (visual,"configured",lambda work,stop:self.provider),
            (visual,"_pixels",pixels),
            (nav.screen,"prepare",lambda p:SimpleNamespace(status="ready")),
            (nav.screen,"read_screen",lambda p:SimpleNamespace(status="ready"))]:
            hook=patch.object(obj,key,value)
            hook.start()
            self.addCleanup(hook.stop)

    def cli(self,*args,app="douyin"):
        return nav.command(parse_args(["ble-navigate","--configured","--device","lab","--app",app,
                                       "--work-dir",str(self.work),*args]))

    def test_watch_no_tree_close_then_resume_remainder(self):
        self.responses=[("ui.close",{"label":"icon-1"}),("ui.continue",{}),("ui.continue",{})]
        with patch.object(self.p,"layout",side_effect=LayoutUnavailable):
            result=self.cli("--visual-watch",*(["next"]*5))
        self.assertEqual(result["status"],"completed",result)
        self.assertEqual([op[0] for op in self.radio.ops],["tap"]+["drag"]*5)
        self.assertEqual(len(self.messages),3)
        self.assertEqual(self.messages[0]["context"]["icon_centres_percent"],{"icon-1":[93,61]})
        self.assertTrue(self.messages[0]["last_result"][0]["image"].startswith("data:image/jpeg;base64,"))
        self.assertNotIn("base64",str(result))
        self.assertEqual(self.cli("--visual-watch","--resume")["reason"],"no_unissued_actions")
        self.assertFalse(any("input tap" in c[-1] or "input swipe" in c[-1] for c in self.p.transport.calls))

    def test_canvas_without_tree_ocr_or_window_hint_end_to_end(self):
        from phoneflow.device import windows_ocr
        w,h=1080,2400
        clear=bytes([255])*(4*w*h)
        opaque=bytearray(clear)
        for offset in range(-14,15):
            for delta in (-offset,offset):
                for width in range(-2,3):
                    i=4*((817+delta)*w+869+offset+width)
                    opaque[i:i+3]=bytes(3)

        def decide(req):
            self.assertEqual(req["context"]["dismiss_candidates"],["icon-1"])
            self.assertTrue(req["last_result"][0]["image"].startswith("data:image/jpeg;base64,/9j/"))
            return call(req,"ui.close",label="icon-1")
        def resume(req):
            self.assertFalse(req["context"]["dismiss_candidates"])
            self.assertNotIn("ui.close",[tool["id"] for tool in req["available_tools"]])
            return call(req,"ui.continue")
        self.responses=[decide,resume]
        # windows_ocr loads WinRT lazily. On hosts without that optional
        # codec, simulate only the codec boundary, never the visual detector.
        try:
            from winrt.windows.graphics.imaging import BitmapEncoder
        except ImportError:
            def encode(width,height,frame,rect,timeout,cap,*,compact):
                self.assertEqual((width,height,rect,cap,compact),(w,h,(0,96,w,2304),37000,True))
                self.assertIs(frame,clear if self.radio.ops else opaque)
                return b"\xff\xd8\xff"+(b"clear" if self.radio.ops else b"cross")
            encoder=patch.object(windows_ocr,"region_jpeg",side_effect=encode)
        else:
            encoder=nullcontext()
        with (encoder,patch.object(visual,"_pixels",self.decode_frame),
              patch.object(self.p,"layout",side_effect=LayoutUnavailable),
              patch.object(windows_ocr,"locations",return_value=[]),
              patch.object(windows_ocr,"pixels",side_effect=lambda *a:(w,h,clear if self.radio.ops else opaque))):
            r=self.cli("--visual-watch","next","next")
        self.assertEqual(r["status"],"completed",r)
        self.assertEqual([op[0] for op in self.radio.ops],["tap","drag","drag"])
        self.assertEqual(r["visual"]["steps"][0]["method"],"close_icon")
        self.assertEqual(self.p.capture.call_count,3)
        self.assertNotIn("base64",str(r))

    def test_real_missing_encoder_does_not_dismiss_or_advance(self):
        from phoneflow.device import windows_ocr
        with (patch.object(visual,"_pixels",self.decode_frame),
              patch.object(self.p,"layout",side_effect=LayoutUnavailable),
              patch.object(windows_ocr,"locations",return_value=[]),
              patch.object(windows_ocr,"pixels",return_value=(360,720,bytes(360*720*4))),
              patch.object(windows_ocr,"region_jpeg",side_effect=ImportError)):
            result=self.cli("--visual-watch","next","next")
        self.assertEqual(result["reason"],"vision_unavailable")
        self.assertEqual(result["unissued"],["next","next"])
        self.assertFalse(self.radio.ops)
        self.assertFalse(self.messages)

    def test_watch_hold_after_four_never_replays_prefix(self):
        self.p.transport.package=XHS
        self.responses=[("ui.continue",{}),("ui.close",{"label":"not-present"})]
        r=self.cli("--visual-watch",*(["next"]*6),app="xhs")
        self.assertEqual(r["unissued"],["next"]*2,r)
        self.assertEqual(len(self.radio.ops),4)
        self.assertEqual(self.cli("--resume",app="xhs")["reason"],"no_matching_plan")
        self.responses=[("ui.continue",{})]
        self.assertEqual(self.cli("--visual-watch","--resume",app="xhs")["status"],"completed")
        self.assertEqual(len(self.radio.ops),6)

    def test_default_normal_no_image_or_model(self):
        self.assertEqual(self.cli("next")["status"],"completed")
        self.p.capture.assert_not_called()
        self.assertFalse(self.messages)

    def test_browse_description_follows_only_the_current_batch(self):
        self.responses=[("ui.continue",{}),("ui.continue",{})]
        result=self.cli("--visual-watch",*(["next"]*5))
        self.assertEqual(result["status"],"completed",result)
        self.assertEqual([m["context"]["pending_motions"] for m in self.messages],
                         [["next"]*4,["next"]])
        self.assertIn("公开评论区",self.messages[0]["context"]["objective"])
        self.assertEqual(self.p.capture.call_count,2)
        self.assertEqual([op[0] for op in self.radio.ops],["drag"]*5)

    def test_browse_reconnect_keeps_back_consumed_only_for_this_episode(self):
        self.responses=[("ui.leave",{}),("ui.continue",{}),("ui.continue",{})]
        real=visual.observe
        interrupted=False
        def once(*args,**kwargs):
            nonlocal interrupted
            if self.radio.ops and not interrupted:
                interrupted=True
                raise AccessError("call","incoming")
            return real(*args,**kwargs)
        with patch.object(visual,"observe",side_effect=once):
            result=self.cli("--visual-watch",*(["next"]*5))
        self.assertEqual(result["status"],"completed",result)
        self.assertTrue(interrupted)
        self.assertEqual([any(t["id"]=="ui.leave" for t in m["available_tools"])
                          for m in self.messages],[True,False,True])
        self.assertEqual(len(self.radio.ops),6)

    def test_moving_video_does_not_grant_repeat_back(self):
        self.p.transport.package=XHS
        self.responses=[("ui.leave",{}),("ui.leave",{})]
        result=self.cli("--visual-watch","next",app="xhs")
        self.assertEqual(len(self.radio.ops),1)
        self.assertEqual(result["unissued"],["next"])
        self.assertEqual(self.images,2)

    def test_no_coordinates_or_write_tool_even_if_requested(self):
        for tool,args in (("ui.close",{"label":"立即安装"}),("ui.tap",{"x":44}),("ble.open",{"target":"feed"})):
            self.responses=[(tool,args)]
            r=self.cli("--visual-watch","next")
            self.assertEqual(r["unissued"],["next"],r)
            self.assertFalse(self.radio.ops)

    def test_relocation_and_owner_change_abort(self):
        def change(req):
            self.options=(("icon-1",(501,1400)),)
            return call(req,"ui.close",label="icon-1")
        def owner(req):
            self.p.owner_stamp=12345
            return call(req,"ui.continue")
        for decide in (change,owner):
            self.responses=[decide]
            self.assertEqual(self.cli("--visual-watch","next")["reason"],"scene_changed")
            self.assertFalse(self.radio.ops)

    def test_never_capture_keyboard_chat_or_unrelated_package(self):
        self.p.keyboard_visible.return_value=True
        self.assertEqual(self.cli("--visual-watch","next")["reason"],"protected_screen")
        self.p.keyboard_visible.return_value=False
        with patch.object(self.p,"focused_component",return_value=(b"0",b".ChatActivity")):
            self.assertEqual(self.cli("--visual-watch","next")["reason"],"protected_screen")
        self.p.transport.package=XHS
        self.assertEqual(self.cli("--visual-watch","next")["status"],"failed")
        self.p.capture.assert_not_called()
        self.assertFalse(self.radio.ops)

    def test_native_public_error_yields_for_each_decision(self):
        foreground=Mock()
        recovery=screen_recovery.ScreenRecovery(self.p,self.work,provider=self.provider,foreground=foreground)
        self.responses=[("ui.close",{"label":"icon-1"}),("ui.continue",{})]
        with patch.object(self.p,"layout",side_effect=LayoutUnavailable):
            self.assertTrue(recovery("douyin.browse",LayoutUnavailable()))
            self.assertFalse(recovery("douyin.browse",LayoutUnavailable()))
        self.assertEqual(foreground.release.call_count,2)
        self.assertEqual(foreground.acquire.call_count,2)
        self.assertEqual([op[0] for op in self.radio.ops],["tap"])

    def test_public_native_unfocusable_button_gets_visual_decision(self):
        self.p.transport.editor=DIALOG
        self.responses=[("ui.dismiss",{"label":"以后再说"}),("ui.close",{"label":"icon-1"}),("ui.continue",{})]
        recovery=screen_recovery.ScreenRecovery(self.p,self.work,provider=self.provider)
        self.assertTrue(recovery("douyin.read_list",LayoutUnavailable()))
        self.assertEqual(self.messages[1]["context"]["scope"],"public_browse_visual")
        self.assertEqual(self.radio.ops[:-1],[["key","TAB"]]*4)
        self.assertEqual(self.radio.ops[-1][0],"tap")

    def test_unknown_close_does_not_consume_navigation_slot(self):
        self.responses=[("ui.close",{"label":"icon-1"})]
        with patch.object(self.p.hid,"pointer",side_effect=HidUncertain):
            r=self.cli("--visual-watch","next")
        self.assertEqual(r["unissued"],["next"])
        self.assertTrue(r["visual"]["uncertain"])
        self.assertFalse(self.radio.ops)
        self.assertEqual(r["visual"]["model_calls"],1)

    def test_same_position_changed_background_is_stale(self):
        def replace(req):
            self.patch=bytes([240])*81
            return call(req,"ui.close",label="icon-1")
        self.responses=[replace]
        self.assertEqual(self.cli("--visual-watch","next")["reason"],"scene_changed")
        self.assertFalse(self.radio.ops)

    def test_cancel_during_decision(self):
        stop=Event()
        def stop_now(req):
            stop.set()
            return call(req,"ui.close",label="icon-1")
        self.responses=[stop_now]
        result=visual.review(lambda:nullcontext(self.p),"douyin",self.provider,operation="douyin.browse",
                             trigger="optional_dialog",stop=stop,deadline=time.monotonic()+60)
        self.assertEqual(result["status"],"blocked")
        self.assertFalse(self.radio.ops)

    def test_no_second_close_of_same_icon_over_moving_video(self):
        self.responses=[("ui.close",{"label":"icon-1"})]*2
        r=self.cli("--visual-watch","next")
        self.assertEqual(r["reason"],"same_scene")
        self.assertEqual(r["unissued"],["next"])
        self.assertEqual([op[0] for op in self.radio.ops],["tap"])

    def test_public_search_ime_hidden_by_hid_only(self):
        with patch.object(self.p,"focused_component",return_value=(b"0",b".SearchActivity")):
            self.p.keyboard_visible.side_effect=[True,True,False,False,False]
            self.responses=[("ui.continue",{})]
            r=self.cli("--visual-watch","next")
        self.assertEqual(r["status"],"completed",r)
        self.assertEqual(self.radio.ops[0],["key","ESCAPE"])
        self.assertEqual(self.messages[0]["context"]["previous"][0]["intent"],"hide_keyboard")

    def test_normal_browse_escalates_only_after_anomaly(self):
        self.responses=[("ui.close",{"label":"icon-1"}),("ui.continue",{})]
        with patch.object(nav,"_browse_target",side_effect=[ble.LinkError("optional_dialog"),None]), \
                patch.object(nav.interruptions,"exchange",return_value={"status":"ok","observation":{"dismiss_candidates":[]}}):
            r=self.cli("next")
        self.assertEqual(r["status"],"completed",r)
        self.assertEqual([op[0] for op in self.radio.ops],["tap","drag"])
        self.assertEqual(self.messages[0]["context"]["trigger"],"optional_dialog")

    def test_api_image_part_consent_and_no_screen_text_logging(self):
        config=SimpleNamespace(provider="openai",model="offline",max_output=500,
            endpoint="http://127.0.0.1:02345/test",allow_social_private=True)
        api=visual.model.OpenAIModel(config,key="")
        def answer(request,timeout):
            content=json.loads(request.data)["messages"][-1]["content"]
            self.assertEqual([c["type"] for c in content],["text","text","image_url"])
            self.assertNotIn("base64",content[0]["text"])
            self.assertTrue(content[-1]["image_url"]["url"].startswith("data:image/jpeg;base64,"))
            decision=call(json.loads(content[0]["text"]),"ui.continue")
            return BytesIO(json.dumps({"choices":[{"message":{"content":json.dumps(decision)}}]}).encode())
        api.opener=Mock()
        api.opener.open.side_effect=answer
        self.provider=api
        self.assertEqual(self.cli("--visual-watch","next")["status"],"completed")
        config.allow_social_private=False
        self.assertEqual(self.cli("--visual-watch","next")["unissued"],["next"])
        self.assertEqual(len(self.radio.ops),1)
        api.opener.open.assert_called_once()

    def test_no_private_or_write_fallback(self):
        with patch.object(self.p,"layout",side_effect=LayoutUnavailable):
            for action in ("douyin.reply","douyin.private_send","douyin.private_inbox","douyin.comment","douyin.forward"):
                provider=Mock()
                recovery=screen_recovery.ScreenRecovery(self.p,self.work,provider=provider)
                recovery(action,LayoutUnavailable())
                self.assertFalse(any("public_browse_visual" in str(c) for c in provider.complete.call_args_list))
        self.p.capture.assert_not_called()

    def test_temporary_interruption_releases_then_resumes(self):
        original=visual.resolve
        self.responses=[("ui.continue",{})]
        seen=[]
        def interruption(*args,**kwargs):
            seen.append(kwargs["trigger"])
            if len(seen)==1:return {"status":"blocked","reason":"call"}
            return original(*args,**kwargs)
        with patch.object(visual,"resolve",side_effect=interruption):
            r=self.cli("--visual-watch","next")
        self.assertEqual(r["status"],"completed")
        self.assertEqual(len(seen),2)
        self.assertEqual(len(self.radio.ops),1)

    def test_call_after_close_resumes_observation_not_click(self):
        self.responses=[("ui.close",{"label":"icon-1"}),("ui.continue",{})]
        original=visual.observe
        interrupted=False
        def incoming(*args,**kwargs):
            nonlocal interrupted
            if self.radio.ops and not interrupted:
                interrupted=True
                raise AccessError("call","incoming")
            return original(*args,**kwargs)
        with patch.object(visual,"observe",side_effect=incoming):
            r=self.cli("--visual-watch","next")
        self.assertTrue(interrupted)
        self.assertEqual(r["status"],"completed",r)
        self.assertEqual([op[0] for op in self.radio.ops],["tap","drag"])
        self.assertEqual(self.messages[1]["context"]["previous"][0]["method"],"close_icon")

    def test_new_owner_no_keyboard_or_capture_on_second_frame(self):
        episode=visual.Episode(first=(b"0",34))
        self.p.owner_stamp=35
        self.p.keyboard_visible.return_value=True
        with patch.object(self.p,"focused_component",return_value=(b"0",b".SearchActivity")):
            with self.assertRaisesRegex(ble.LinkError,"scene_changed"):
                visual.observe(self.p,"douyin",episode=episode)
        self.assertFalse(self.radio.ops)
        self.p.capture.assert_not_called()
