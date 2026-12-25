"""The animated social-page fallback is scoped, read-only and verified."""
import unittest
from unittest.mock import patch
from types import SimpleNamespace
from phoneflow.device.android import Android, LayoutUnavailable
from phoneflow.device.commands import Control, CommandTimeout, DeviceOffline, Scripted

PKG="com.ss.android.ugc.aweme"
COMPONENT=(b"0",b".Chat")
XML=("<hierarchy><node package='"+PKG+"'><node package='"+PKG+"'/></node></hierarchy>\nOK (1 test)\n").encode()

class SocialSnapshotTests(unittest.TestCase):
    def setUp(self):
        self.phone=Android(Scripted(),Control())
        self.phone._social_snapshot_package=PKG
        self.phone._social_snapshot_fast=False
        for target,kwargs in [
            ("phoneflow.device.screen.read_screen",{"return_value":SimpleNamespace(status="ready")}),
            ("phoneflow.device.text_input.helper_input",{"return_value":b"fixture-only"}),
        ]:
            patcher=patch(target,**kwargs);patcher.start();self.addCleanup(patcher.stop)
        focus=patch.object(self.phone,"focused_component",return_value=COMPONENT)
        self.focus=focus.start();self.addCleanup(focus.stop)
        guard=patch.object(self.phone,"guard_call");guard.start();self.addCleanup(guard.stop)

    def test_idle_timeout_switches_to_native_read_snapshot(self):
        with patch.object(self.phone,"_send",side_effect=[CommandTimeout(),XML,XML]) as send:
            self.assertEqual(self.phone.layout().find("node").get("package"),PKG)
            self.assertTrue(self.phone._social_snapshot_fast)
            self.phone.layout()
            self.assertEqual(send.call_count,3)
            self.assertIn("uiautomator dump",send.call_args_list[0].args[0][-1])
            self.assertIn("LayoutSnapshot#testRead",send.call_args_list[1].args[0][-1])
            self.assertEqual(send.call_args_list[1].kwargs["stdin"],b"fixture-only")

    def test_no_fallback_for_unconfigured_or_offline(self):
        self.phone._social_snapshot_package=None
        with patch.object(self.phone,"_send",side_effect=CommandTimeout) as send:
            with self.assertRaises(CommandTimeout):self.phone.layout()
            send.assert_called_once()
        self.phone._social_snapshot_package=PKG
        with patch.object(self.phone,"_send",side_effect=DeviceOffline) as send:
            with self.assertRaises(DeviceOffline):self.phone.layout()
            send.assert_called_once()

    def test_wrong_app_or_activity_change_never_returns_tree(self):
        with patch.object(self.phone,"_send",return_value=XML.replace(PKG.encode(),b"other.app")):
            with self.assertRaises(LayoutUnavailable):self.phone.social_layout(PKG)
        self.focus.side_effect=[COMPONENT,(b"0",b".Another")]
        with patch.object(self.phone,"_send",return_value=XML):
            with self.assertRaises(LayoutUnavailable):self.phone.social_layout(PKG)

    def test_helper_test_failure_is_not_a_valid_snapshot(self):
        with patch.object(self.phone,"_send",return_value=XML.replace(b"OK (1 test)",b"FAILURES!!!")):
            with self.assertRaises(LayoutUnavailable):self.phone.social_layout(PKG)
        with patch.object(self.phone,"_send") as send:
            with self.assertRaises(LayoutUnavailable):self.phone.social_layout("com.tencent.mm")
            send.assert_not_called()

if __name__=="__main__":unittest.main()
