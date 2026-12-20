import unittest
from unittest.mock import Mock, patch
from xml.etree import ElementTree

from phoneflow.adapters.wechat import ProfileUnavailable, main_instance, registry, share_point
from phoneflow.publishing import TargetUnavailable
from phoneflow.device.android import Android
from phoneflow.device.commands import Control, Scripted


class WechatTests(unittest.TestCase):
    def setUp(self):
        self.commands = Scripted()
        self.phone = Android(self.commands, Control())

    def test_single_instance_sends_only_one_launch_request(self):
        action = registry(self.phone, {})["wechat.open"]
        self.assertFalse(action.retry_safe)
        self.assertEqual(action.execute(None, account="main"), {"status": "submitted"})
        self.assertEqual(self.commands.calls, [("shell", "am start -n com.tencent.mm/.ui.LauncherUI")])

    def test_chooser_uses_local_position_without_a_layout_read(self):
        options = {"chooser": "fixed", "chooser_tap": [30, 55], "chooser_wait_s": 0}
        registry(self.phone, options)["wechat.open"].execute(None, account="main")
        self.assertEqual(len(self.commands.calls), 2)
        self.assertEqual(self.commands.calls[-1], ("shell", "input tap 30 55"))

    def test_unconfigured_profile_never_launches_a_different_account(self):
        with self.assertRaises(ProfileUnavailable):
            registry(self.phone, {})["wechat.open"].execute(None, account="unbound")
        self.assertEqual(self.commands.calls, [])

    def test_only_exact_local_contact_is_allowed(self):
        action = registry(self.phone, {"allowed_recipients": ["demo"]})["wechat.send"]
        for target in ("demo2", "Demo", "dem", ""):
            with self.assertRaises(TargetUnavailable):
                action.execute(None, account="main", target=target, text="message")
        self.assertEqual(self.commands.calls, [])

    def test_main_chooser_in_landscape(self):
        tree = ElementTree.fromstring('<hierarchy><node package="com.zte.cn.doubleapp" '
            'text="微信" bounds="[650,500][750,600]"/><node package="com.zte.cn.doubleapp" '
            'text="微信" bounds="[80,500][120,600]"/></hierarchy>')
        self.assertEqual(main_instance(tree, 0), (100, 550))
        with self.assertRaises(ProfileUnavailable):
            main_instance(tree, None)

    def test_no_approximate_names_ambiguous_names_or_wrong_sheet(self):
        header = [("选择一个聊天", (500, 90))]
        names = [("Test_x", (300, 420))]
        self.assertEqual(share_point("Test_x", 1000, 2000, header, names, False), (300, 420))
        for rows in (names * 2, [("Test x", (300, 420))], []):
            with self.assertRaises(TargetUnavailable):
                share_point("Test_x", 1000, 2000, header, rows, False)
        sheet = [("发送给：", (100, 1100)), ("发送", (700, 1800))]
        with self.assertRaises(TargetUnavailable):
            share_point("Test_x", 1000, 2000, sheet, names, True)
        self.assertEqual(share_point("Test_x", 1000, 2000, sheet,
                                     names + [("Test_x", (220, 1250))], True), (700, 1800))

    def test_share_selects_one_target_and_defers_send(self):
        phone = Mock()
        action = registry(phone, {"allowed_recipients": ["demo"]})["wechat.send"]
        with patch("phoneflow.adapters.wechat.share_picker", side_effect=[(1, 2), (3, 4)]):
            send = action.execute(None, account="main", target="demo", text="示例")
            phone.tap.assert_called_once_with(1, 2)
            send()
            phone.tap.assert_called_with(3, 4)
