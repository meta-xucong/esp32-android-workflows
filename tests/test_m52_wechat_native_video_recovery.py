"""Synthetic native WeChat viewer and scoped visual recovery; no actual handset."""
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from contextlib import ExitStack
from types import SimpleNamespace
from unittest.mock import patch,Mock
from xml.etree.ElementTree import Element,SubElement
from phoneflow.assistant import wechat_video as video,wechat_watch as watch,screen_recovery as recovery,model,scheduler
from phoneflow.adapters import wechat_message_meta as meta
from phoneflow.device.android import LayoutUnavailable
from phoneflow.device.commands import Control,PhoneOwnerActive
from phoneflow.video_media_evidence import Position
from test_m52_orchestrator import Provider,decision
import test_m52_wechat_agent as fixtures

P="com.tencent.mm";CHAT=(b"0",b"com.tencent.mm.ui.LauncherUI");GALLERY=(b"0",b"com.tencent.mm.ui.chatting.gallery.ImageGalleryUI")
JPEG="data:image/jpeg;base64,/9h0ZXN0/9k="

class Player:
    def __init__(self,tree=None):
        self.control=Control(run_timeout=90)
        self.component=CHAT;self.taps=[];self.keys=[];self.tree=tree
    def keyboard_visible(self):return False
    def guard_call(self,**kw):pass
    def focused_component(self,pkg):
        assert pkg==P;return self.component
    def require_focus(self,pkg,**kw):assert pkg==P
    def tap(self,*pt):self.taps.append(pt);self.component=GALLERY
    def pause(self,_):pass
    def key(self,key):self.keys.append(key);self.component=CHAT
    def layout(self,**kw):return self.tree
    def capture(self,pkg):assert pkg==P;return b"synthetic screenshot"

class NativeVideoTests(unittest.TestCase):
    def test_positive_card_geometry_requires_corner_duration_and_play_not_plain_photo_timestamp(self):
        w,h=1000,1800;top,bottom=300,650
        raw=bytearray(bytes([12,12,12,255])*(w*h))
        left,right=170,570
        for y in range(top,bottom):
            row=(y*w+left)*4
            raw[row:row+(right-left)*4]=bytes([35,75,160,255])*(right-left)
        cx,cy=(left+right)//2,(top+bottom)//2
        r=26
        # The actual sampled shape is a white right-pointing triangular glyph.
        for y in range(cy-r,cy+r+1):
            for x in range(cx-r,cx+r+1):
                if -.70<=((x-cx)/r)<=.70 and abs((y-cy)/r)<=.5-(x-cx)/r*.45:
                    at=(y*w+x)*4;raw[at:at+4]=bytes([255,255,255,255])
        self.assertEqual(meta.video_marker(w,h,raw,"customer",top,bottom,[("00:12",(530,620))]),12)
        self.assertIsNone(meta.video_marker(w,h,raw,"customer",top,bottom,[("00:12",(530,345))]))
        photo=bytearray(raw)
        for y in range(cy-r,cy+r+1):
            row=(y*w+cx-r)*4;photo[row:row+(2*r+1)*4]=bytes([35,75,160,255])*(2*r+1)
        self.assertIsNone(meta.video_marker(w,h,photo,"customer",top,bottom,[("00:12",(530,620))]))
        self.assertIsNone(meta.video_marker(w,h,raw,"customer",top,bottom,[("00:12",(530,620)),("00:14",(500,620))]))
        # Exercise actual extractor as well as the isolated geometry helper.
        for y in range(top,top+78):
            row=(y*w+40)*4;raw[row:row+72*4]=bytes([110,125,190,255])*72
        rows,_,regions=video.visual.extract(w,h,[("00:12",(530,620))],bytes(raw),with_regions=True)
        self.assertEqual(rows,[{"speaker":"customer","type":"video","text":None,"duration_seconds":12}])
        self.assertEqual(regions[0][-1],"video")

    def test_dark_thumbnail_tail_preserved_without_merging_next_message(self):
        w,h=1000,1800;top,split,end=300,600,780;left,right=170,570
        bg=bytes([12,12,12,255]);fill=bytes([35,75,160,255])
        raw=bytearray(bg*(w*h))
        for y in range(top,end):
            start=left if y<split else 235
            at=(y*w+start)*4;raw[at:at+(right-start)*4]=fill*(right-start)
        for y in range(top,top+78):
            row=(y*w+40)*4;raw[row:row+72*4]=bytes([110,125,190,255])*72
        cx,cy=370,540;r=26
        for y in range(cy-r,cy+r+1):
            for x in range(cx-r,cx+r+1):
                if -.70<=((x-cx)/r)<=.70 and abs((y-cy)/r)<=.5-(x-cx)/r*.45:
                    at=(y*w+x)*4;raw[at:at+4]=bytes([255,255,255,255])
        timer=[("1：15",(530,752))]
        extension=meta.video_tail(w,h,raw,"customer",top,split-2,timer)
        self.assertIsNotNone(extension)
        self.assertEqual(extension[1],75)
        rows,_,regions=video.visual.extract(w,h,timer,bytes(raw),with_regions=True)
        self.assertEqual(rows,[{"speaker":"customer","type":"video","text":None,"duration_seconds":75}])
        self.assertGreater(regions[0][2],752)
        self.assertIsNone(meta.video_tail(w,h,raw,"customer",top,split-2,timer,next_avatar=700))
        self.assertIsNone(meta.video_tail(w,h,raw,"customer",top,split-2,[("1：15",(250,752))]))
        # A genuine empty gap prevents joining two independent messages.
        divided=bytearray(raw)
        for y in range(625,665):
            at=(y*w+left)*4;divided[at:at+(right-left)*4]=bg*(right-left)
        self.assertIsNone(meta.video_tail(w,h,divided,"customer",top,split-2,timer))

    def test_play_ring_candidate_has_unknown_duration_until_verified_native_clock(self):
        w,h=1000,1800;top,bottom=300,650;left,right=170,570;cx,cy=370,475
        raw=bytearray(bytes([12,12,12,255])*(w*h))
        for y in range(top,bottom):
            at=(y*w+left)*4;raw[at:at+4*(right-left)]=bytes([35,75,160,255])*(right-left)
        for y in range(top,top+78):
            at=(y*w+40)*4;raw[at:at+72*4]=bytes([110,125,190,255])*72
        r=26
        for y in range(cy-r,cy+r+1):
            for x in range(cx-r,cx+r+1):
                if -.70<=((x-cx)/r)<=.70 and abs((y-cy)/r)<=.5-(x-cx)/r*.45:
                    at=(y*w+x)*4;raw[at:at+4]=bytes([255,255,255,255])
        self.assertFalse(meta.video_play_ring(w,h,raw,"customer",top,bottom))
        for y in range(cy-55,cy+56):
            for x in range(cx-55,cx+56):
                if 48**2<=(x-cx)**2+(y-cy)**2<=52**2:
                    at=(y*w+x)*4;raw[at:at+4]=bytes([255,255,255,255])
        self.assertTrue(meta.video_play_ring(w,h,raw,"customer",top,bottom))
        rows,_,regions=video.visual.extract(w,h,[],bytes(raw),with_regions=True)
        self.assertEqual(rows,[{"speaker":"customer","type":"video","text":None,"video_hint":"play_ring"}])
        from phoneflow.assistant import wechat_agent_media as agent
        current={"messages":rows,"revision":"r","current_view_start":0}
        self.assertEqual(agent.options(current),[{"index":0,"kind":"video"}])
        self.assertEqual(agent.options({**current,"messages":[{"speaker":"customer","type":"video","text":None}]}),[])
        evidence={"coverage":"verified_timed_samples","duration_seconds":10,"frame_positions":[1,4],"frames":[JPEG,JPEG],
                  "visual_complete":False,"audio_coverage":"unavailable","poster_digest":"a"*64}
        with patch.object(video,"capture",return_value=(0,evidence)):
            content,receipt=agent.capture_on_phone(None,None,None,"main","test",{},current,0)
        self.assertEqual(content["duration_seconds"],10);self.assertFalse(receipt["complete"])
        with patch.object(video,"capture",return_value=(0,{**evidence,"duration_seconds":0})):
            with self.assertRaises(LayoutUnavailable):agent.capture_on_phone(None,None,None,"main","test",{},current,0)

    def test_actual_style_embedded_footer_requires_clock_original_video_and_seekbar(self):
        w,h=1000,2200;clock_y=1935;bar_y=1974;cx=105
        raw=bytearray(bytes([0,0,0,255])*(w*h))
        for y in range(bar_y-3,bar_y+4):
            row=(y*w+195)*4;raw[row:row+745*4]=bytes([110,110,110,255])*745
        r=33
        for y in range(bar_y-r,bar_y+r+1):
            for x in range(cx-r,cx+r+1):
                if -.70<=((x-cx)/r)<=.70 and abs((y-bar_y)/r)<=.5-(x-cx)/r*.45:
                    at=(y*w+x)*4;raw[at:at+4]=bytes([255,255,255,255])
        english=[("0:00 / 0:10",(275,clock_y))]
        chinese=[("查看原视频3MB",(175,2125))]
        self.assertEqual(video.embedded_controls(w,h,raw,english,chinese),(Position(0,10),(105,bar_y)))
        self.assertIsNone(video.embedded_controls(w,h,raw,english,[]))
        self.assertIsNone(video.embedded_controls(w,h,raw,english+[("0:05 / 0:10",(280,clock_y+5))],chinese))
        self.assertIsNone(video.embedded_controls(w,h,bytes(len(raw)),english,chinese))
        # Text alone/non-player never permits a tap or Back.
        p=Player();p.tap=lambda *pt:p.taps.append(pt)
        with patch.object(video,"title",return_value=False),patch.object(video,"embedded_snapshot",return_value=(None,1,1,b"")):
            with self.assertRaises(LayoutUnavailable):video.open_samples(p,(100,200,400,500),"test chat",None)
        self.assertEqual(len(p.taps),1);self.assertFalse(p.keys)

    def test_inline_short_video_keeps_first_actual_frame_before_loop(self):
        p=Player();p.tap=lambda *pt:p.taps.append(pt)
        actual=(Position(5,10),None)
        with patch.object(video,"title",return_value=True),patch.object(video,"embedded_snapshot",return_value=(actual,100,100,b"")),patch.object(video,"encode_frame",return_value=(Position(5,10),JPEG)),patch.object(video,"player_sample",side_effect=[(Position(6,10),JPEG),(Position(0,10),JPEG)]):
            result=video.open_samples(p,(100,200,400,500),"test chat",None)
        self.assertEqual(result["frame_positions"],[5,6])
        self.assertEqual(result["duration_seconds"],10)
        self.assertEqual(p.taps,[(250,350)])
        self.assertEqual(p.keys,["BACK"])

    def test_native_timed_evidence_is_bounded_and_returns_exact_chat(self):
        p=Player()
        with patch.object(video,"title",return_value=True),patch.object(video,"player_sample",side_effect=[(Position(i,12),JPEG) for i in (1,4,8,11)]):
            result=video.open_samples(p,(100,200,400,500),"test chat",12)
        self.assertEqual(result["frame_positions"],[1,4,8,11])
        self.assertEqual(result["visual_complete"],False)
        self.assertEqual(result["audio_coverage"],"unavailable")
        self.assertEqual(p.taps,[(250,350)]);self.assertEqual(p.keys,["BACK"])
        self.assertEqual(p.component,CHAT)

    def test_loop_no_new_frame_and_unknown_view_never_fabricate(self):
        p=Player()
        with patch.object(video,"title",return_value=True),patch.object(video,"player_sample",side_effect=[(Position(i,12),JPEG) for i in (1,4,1)]):
            result=video.open_samples(p,(100,200,400,500),"test chat",12)
        self.assertEqual(result["frame_positions"],[1,4])
        p=Player()
        with patch.object(video,"title",return_value=True),patch.object(video,"player_sample",return_value=(Position(1,12),JPEG)):
            with self.assertRaises(LayoutUnavailable):video.open_samples(p,(100,200,400,500),"test chat",12)
        self.assertEqual(p.keys,["BACK"])
        p=Player();p.tap=lambda *pt:setattr(p,"component",(b"1",GALLERY[1]))
        with patch.object(video,"player_sample",side_effect=AssertionError("wrong Android instance")):
            with self.assertRaises(LayoutUnavailable):video.open_samples(p,(100,200,400,500),"test chat",12)
        self.assertFalse(p.keys)

    def test_player_progress_native_bracket_and_exact_duration(self):
        def tree(desc):
            root=Element("hierarchy");SubElement(root,"node",{"package":P,"class":"android.widget.SeekBar","content-desc":desc})
            return root
        self.assertEqual(video.native_position(tree("播放进度: 00:03 / 00:12")),Position(3,12))
        self.assertEqual(video.position("０：０３／０：１２",explicit=False),Position(3,12))
        self.assertIsNone(video.native_position(tree("00:03 / 00:12")))
        self.assertIsNone(video.native_position(tree("播放进度: 00:13 / 00:12")))
        p=Player();p.component=GALLERY
        p.layout=Mock(side_effect=[tree("播放进度: 00:03 / 00:12"),tree("播放进度: 00:04 / 00:12")])
        with patch("phoneflow.device.windows_ocr.pixels",return_value=(100,200,bytes(100*200*4))),patch.object(video.media,"viewer_bounds",return_value=(1,20,99,170)),patch("phoneflow.device.windows_ocr.region_jpeg",return_value=b"\xff\xd8test") as encode:
            clock,img=video.player_sample(p,GALLERY,12)
            self.assertEqual(clock,Position(3,12));self.assertTrue(img.startswith("data:image/jpeg"))
            self.assertEqual(encode.call_args.args[3],(1,20,99,170))
        p.layout=Mock(side_effect=[tree("播放进度: 00:03 / 00:12"),tree("播放进度: 00:07 / 00:12")])
        with patch("phoneflow.device.windows_ocr.pixels",return_value=(100,200,bytes(100*200*4))):
            self.assertIsNone(video.player_sample(p,GALLERY,12))

    def test_exact_latest_source_and_poster_verification_are_distinct_from_replay(self):
        curr={"messages":[{"speaker":"customer","type":"video","text":None,"duration_seconds":12}],"current_view_start":0,"unclassified_lines":0}
        raw=bytes(480*900*4)
        def read(phone,ctx,launch,account,name,settings,*,latest_view,**kw):
            latest_view(480,900,raw,curr["messages"],0,[("customer",100,300,"video")])
            return {"messages":curr["messages"]}
        with patch.object(video.visual,"read",side_effect=read),patch.object(video.media,"tile_bounds",return_value=(70,100,200,300)),patch.object(video,"open_samples",return_value={"coverage":"verified_timed_samples","duration_seconds":12}) as opened:
            i,e=video.capture(Mock(),Mock(),Mock(),"main","test",{},curr,selected=0,list_only=True)
            self.assertEqual(i,0);opened.assert_called_once()
            opened.reset_mock()
            self.assertEqual(video.verify_poster(Mock(),Mock(),Mock(),"main","test",{},curr,0),e["poster_digest"])
            opened.assert_not_called()
            with self.assertRaises(LayoutUnavailable):video.capture(Mock(),Mock(),Mock(),"main","test",{},curr,selected=2)
        self.assertEqual(video.media.media_choices(curr),[]) # old manual UI does not advertise a missing manual action
        self.assertEqual(video.media.media_choices(curr,include_video=True)[0]["kind"],"video")


def modal(*,sensitive=False,other=False,moved=False):
    root=Element("hierarchy")
    outer=SubElement(root,"node",{"package":P,"bounds":"[0,0][1000,2000]"})
    SubElement(outer,"node",{"package":P,"class":"android.widget.TextView","text":"UNAUTHORIZED_CONTACT_SECRET","bounds":"[20,100][800,200]"})
    if other:return root
    node=SubElement(outer,"node",{"package":P,"class":"android.app.Dialog","bounds":"[120,500][880,1300]"})
    SubElement(node,"node",{"package":P,"class":"android.widget.TextView","text":"登录密码" if sensitive else "新版本升级提示","bounds":"[150,540][850,620]"})
    SubElement(node,"node",{"package":P,"class":"android.widget.Button","text":"稍后再说","clickable":"true","enabled":"true","bounds":"[500,1000][800,1120]" if not moved else "[200,1000][500,1120]"})
    return root


class RecoveryPhone(Player):
    def __init__(self,*pages):
        super().__init__()
        self.pages=iter(pages)
    def layout(self,**kw):return next(self.pages)
    def tap(self,*pt):self.taps.append(pt)


class WechatRecoveryTests(unittest.TestCase):
    def test_scope_only_optional_dialog_can_be_inspected_and_dismissed(self):
        phone=RecoveryPhone(modal(),modal(),modal(),modal())
        def first(req):
            self.assertEqual(req["platform"],"wechat")
            self.assertNotIn("UNAUTHORIZED_CONTACT_SECRET",str(req))
            self.assertIn("稍后再说",req["context"]["observation"]["dismiss_candidates"])
            return decision(req,("ui.inspect",{}))
        def second(req):
            self.assertNotIn("UNAUTHORIZED_CONTACT_SECRET",str(req))
            self.assertEqual(req["last_result"][0]["image"],JPEG)
            return decision(req,("ui.dismiss",{"label":"稍后再说"}))
        provider=Provider(first,second)
        actual=recovery.ScreenRecovery(phone,Path("."),provider=provider,agent=True,private_dialog=True)
        with patch("phoneflow.device.windows_ocr.pixels",return_value=(1000,2000,bytes(1000*2000*4))),patch("phoneflow.device.windows_ocr.region_jpeg",return_value=b"\xff\xd8test\xff\xd9") as crop:
            self.assertTrue(actual("wechat.inbox_scan",LayoutUnavailable()))
            self.assertEqual(crop.call_args.args[3],(120,500,880,1300))
        self.assertEqual(phone.taps,[(650,1060)]);self.assertFalse(phone.keys)

    def test_no_private_list_or_sensitive_modal_ever_sent_and_no_blind_action(self):
        for tree in (modal(other=True),modal(sensitive=True)):
            with self.subTest(tree=tree):
                phone=RecoveryPhone(tree)
                def choose(req):
                    self.assertEqual(req["context"]["observation"]["labels"],[])
                    self.assertNotIn("UNAUTHORIZED_CONTACT_SECRET",str(req));self.assertNotIn("登录密码",str(req))
                    return decision(req,("ui.inspect",{}))
                def next(req):
                    self.assertEqual(req["last_result"][0]["status"],"unavailable")
                    return decision(req,("ui.back",{}))
                provider=Provider(choose,next)
                actual=recovery.ScreenRecovery(phone,Path("."),provider=provider,agent=True,private_dialog=True)
                with patch.object(phone,"capture",side_effect=AssertionError("no screenshot of unauthorized page")):
                    self.assertFalse(actual("wechat.inbox_scan",LayoutUnavailable()))
                self.assertFalse(phone.taps);self.assertFalse(phone.keys)

    def test_changed_modal_or_active_keyboard_stops_before_gesture(self):
        phone=RecoveryPhone(modal(),modal(moved=True))
        provider=Provider(lambda req:decision(req,("ui.dismiss",{"label":"稍后再说"})))
        self.assertFalse(recovery.ScreenRecovery(phone,Path("."),provider=provider,agent=True,private_dialog=True)("wechat.inbox_scan",LayoutUnavailable()))
        self.assertFalse(phone.taps)
        phone=RecoveryPhone();phone.keyboard_visible=lambda:True
        provider=Provider()
        with self.assertRaises(PhoneOwnerActive):
            recovery.ScreenRecovery(phone,Path("."),provider=provider,agent=True,private_dialog=True)("wechat.inbox_scan",LayoutUnavailable())
        self.assertFalse(provider.requests)

    def test_managed_drive_uses_shared_scan_provider_without_consuming_message_item(self):
        with TemporaryDirectory() as d,ExitStack() as st:
            sch,p,clock,flags,reads,sent,identity=fixtures.WechatAgentTests.fixture(self,Path(d),st,
              {"messages":[{"speaker":"customer","type":"text","text":"unused"}],"unclassified_lines":0})
            phone=RecoveryPhone(modal(),modal())
            fg=Mock()
            def do_phone(work,spec,stop,seconds,target=None,**kwargs):
                self.assertIsNone(target)
                r=kwargs["recovery"];recover=r.factory(phone,fg)
                self.assertTrue(recover("wechat.inbox_scan",LayoutUnavailable()))
                self.assertFalse(recover("wechat.inbox_scan",LayoutUnavailable()))
                self.assertFalse(recover("wechat.inbox_send",LayoutUnavailable()))
                return {"count":0}
            provider=Provider(lambda req:decision(req,("ui.dismiss",{"label":"稍后再说"})))
            with patch.object(watch,"do_phone",side_effect=do_phone):
                result=sch.tick(lambda _:provider)
            self.assertEqual(result["outcome"],"partial",result)
            last=sch.get(p["id"])["last"]
            self.assertEqual((last["used_items"],last["used_calls"]),(0,1))
            self.assertEqual(phone.taps,[(650,1060)]);self.assertEqual(sent,[])
            fg.release.assert_called_once();fg.acquire.assert_called_once()


    def test_agent_can_request_one_original_read_retry_after_loading_not_click(self):
        phone=RecoveryPhone(modal(),modal(other=True),modal(other=True))
        first=lambda req:decision(req,("ui.wait",{}))
        second=lambda req:decision(req,("ui.retry_original",{}))
        provider=Provider(first,second)
        self.assertTrue(recovery.ScreenRecovery(phone,Path("."),provider=provider,agent=True,private_dialog=True)("wechat.inbox_scan",LayoutUnavailable()))
        self.assertEqual(phone.taps,[]);self.assertEqual(phone.keys,[])


class VideoInterruptionTests(unittest.TestCase):
    def test_human_or_call_interrupt_does_not_issue_cleanup_back(self):
        from phoneflow.device.commands import PhoneCallActive
        for error in (PhoneOwnerActive(),PhoneCallActive()):
            p=Player()
            with patch.object(video,"title",return_value=True),patch.object(video,"player_sample",side_effect=[(Position(1,12),JPEG),error]):
                with self.assertRaises(type(error)):video.open_samples(p,(100,200,400,500),"test chat",12)
            self.assertEqual(p.keys,[])
