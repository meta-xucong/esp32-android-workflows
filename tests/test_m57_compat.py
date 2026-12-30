"""Exercise physical business paths with an instrumented radio. No handset or live permit."""
from unittest import TestCase
from unittest.mock import patch,Mock
from xml.etree import ElementTree as ET

from phoneflow import live
from phoneflow.adapters import hid_navigation,social_identity
from phoneflow.assistant import screen_recovery as recovery
from phoneflow.device import hid_clearance,hid_calibration,hid_profile,hid_control
from phoneflow.device.android import LayoutUnavailable
from phoneflow.device.commands import HidUncertain
from tests import test_m56_public as base


class Physical(TestCase):
    def setUp(self):
        base.Job.setUp(self)
        self.p.layout=Mock(return_value=ET.fromstring(base.UI.format(base.XHS)))

    def tearDown(self):
        self.assertFalse(any("input tap" in a[-1] or "input keyevent" in a[-1] or
                       "input text" in a[-1] or "input swipe" in a[-1] or "am start" in a[-1]
                       for a in self.p.transport.calls))

    def test_registry_matches_legacy_read_and_authorized_only_actions(self):
        baseline=live.registry(Mock(),{})
        physical=live.registry(self.p,{})
        for platform in ("xhs","douyin"):
            entries={key for key in physical if key.startswith(platform+".")}
            self.assertEqual(entries,{key for key in baseline if key.startswith(platform+".")})
            writes={platform+"."+k for k in ("comment","reply","forward","message_note","like")}
            if platform=="douyin":writes|={"douyin.favorite","douyin.prepare_comment","douyin.prepare_reply"}
            self.assertEqual(writes,{key for key in entries if physical[key].publish})
            self.assertTrue(all(physical[k].device for k in entries))
            self.assertTrue((entries-writes)<=recovery.PUBLIC_READS)
            self.assertTrue({key for key in writes if not key.endswith((".forward",".message_note"))}
                            <=recovery.PUBLIC_PREPARATIONS)
        self.assertFalse(self.radio.ops)

    def test_private_foreground_bind_both_apps_and_no_consumer(self):
        self.radio.s["consumer"]=0
        for platform,package in (("xhs",base.XHS),("douyin",base.DY)):
            self.p.transport.package=package
            self.p.hid.package=None
            social_identity.open_app(self.p,platform)
            self.assertEqual(self.p.hid.package,package)
            self.p.key("BACK")
            hid_navigation.park_inbox(self.p,platform)
        self.assertEqual([x[0] for x in self.radio.ops],["key","drag"]*2)
        self.assertTrue(all(x==["key","ESCAPE"] for x in self.radio.ops[::2]))
        self.p.layout.assert_not_called()

    def test_silent_video_when_media_channel_missing(self):
        self.radio.s["consumer"]=0
        self.p.transport.package=base.DY
        self.p.hid.target(base.DY)
        base.pub.Douyin(self.p,{}).pause_video()
        self.assertTrue(self.p._social_snapshot_fast)
        self.assertFalse(self.radio.ops)

    def test_uncertain_report_is_not_a_refused_key(self):
        self.p._social_private=True
        with patch.object(self.p.hid,"key",side_effect=HidUncertain) as key:
            with self.assertRaises(HidUncertain):self.p.key("BACK")
        key.assert_called_once_with("BACK")

    def test_unbound_wechat_does_not_inherit_fallback(self):
        self.p.hid.target("com.tencent.mm")
        with patch.object(self.p.hid,"key",side_effect=hid_control.HidUnavailable("consumer_unavailable")) as key:
            with self.assertRaises(hid_control.HidUnavailable):self.p.key("BACK")
        key.assert_called_once_with("BACK")

    def test_two_wheel_directions_no_drag_or_button_down(self):
        app=base.pub.Xiaohongshu(self.p,{})
        app.width,app.height=1080,2400
        app.scroll(1)
        app.scroll(-1)
        self.assertEqual([op[0] for op in self.radio.ops],["point","wheel"]*2)
        self.assertEqual([op[1] for op in self.radio.ops[1::2]],["-4","4"])

    def test_overlapping_adjacent_interaction_moves_only_inside_control(self):
        tree=self.p.layout.return_value
        button=ET.SubElement(tree.find("node"),"node",package=base.XHS,text="点赞",bounds="[950,1320][1030,1380]")
        point=hid_clearance.safe_point(self.p,tree,base.XHS,(990,1280))
        self.assertEqual(point,(990,1260))
        button.set("bounds","[950,1270][1030,1380]")
        with self.assertRaises(LayoutUnavailable):
            hid_clearance.safe_point(self.p,tree,base.XHS,(990,1280))
        self.assertFalse(self.radio.ops)
        self.p.layout.assert_not_called()

    def test_calibration_persists_only_per_device_error_and_rejects_bad_pair(self):
        d=base.DISPLAY
        def probe(profile,point):
            x,y=profile.travel(*point)
            return round(x*1079/410)+1,round(y*2399/902)-2
        pointer,report=hid_calibration.fit(d,probe,known=True)
        self.assertEqual([pointer["error_x"],pointer["error_y"]],report["max_error_px"])
        hid_profile.validate_binding(base.LINK|dict(pointer=pointer))
        for errors in (dict(error_x=2),dict(error_x=True,error_y=2),dict(error_x=80,error_y=1)):
            with self.assertRaises(base.ble.LinkError):
                hid_profile.validate_binding(base.LINK|dict(pointer=base.PTR|errors))
        self.assertEqual(self.p.hid.link["pointer"],base.PTR)

    def test_drift_specific_to_one_device_blocks_same_target(self):
        tree=self.p.layout.return_value
        ET.SubElement(tree.find("node"),"node",package=base.XHS,text="收藏",bounds="[950,1350][1030,1440]")
        other=base.bound_phone(pointer=base.PTR|dict(error_x=25,error_y=117))
        self.assertEqual(hid_clearance.safe_point(self.p,tree,base.XHS,(990,1280)),(990,1280))
        with self.assertRaises(LayoutUnavailable):
            hid_clearance.safe_point(other,tree,base.XHS,(990,1280))

    def test_private_pickers_never_use_public_screenshot(self):
        guard=recovery.ScreenRecovery(self.p,self.root)
        with patch.object(guard,"_physical_visual") as capture:
            for action in ("xhs.forward","douyin.message_note","xhs.private_send"):
                self.assertFalse(guard(action,LayoutUnavailable()))
            capture.assert_not_called()

    def test_unexpected_recipient_sheet_in_legacy_reads_is_redacted(self):
        guard=recovery.ScreenRecovery(self.p,self.root)
        self.p.layout.return_value=base.scene("分享照片给","合成好友","取消")
        with patch.object(guard,"_physical_visual") as capture:
            self.assertTrue(guard("xhs.search",LayoutUnavailable()))
            self.assertFalse(guard("xhs.reply",LayoutUnavailable()))
            capture.assert_not_called()
        self.assertEqual(self.radio.ops,[["key","ESCAPE"]])

    def test_public_preparation_only_recovers_before_editor(self):
        guard=recovery.ScreenRecovery(self.p,self.root)
        self.assertFalse(guard("xhs.reply",LayoutUnavailable()))
        self.p.layout.return_value=base.scene("公开内容")
        with patch.object(guard,"_physical_visual",return_value=True) as seen:
            self.assertTrue(guard("xhs.reply",LayoutUnavailable()))
            seen.assert_called_once_with("xhs.reply")
        self.assertFalse(self.radio.ops)
