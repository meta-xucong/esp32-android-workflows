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
        self.assertEqual(self.commands.calls, [("shell", "dumpsys window"),("shell", "am start -n com.tencent.mm/.ui.LauncherUI")])

    def test_chooser_only_taps_when_chooser_focus_is_confirmed(self):
        options = {"chooser": "fixed", "chooser_tap": [30, 55], "chooser_wait_s": 0}
        phone=Mock();phone.focused_component.side_effect=[(b"0",b"com.android.launcher"),(b"0",b"com.tencent.mm.ui.LauncherUI")]
        registry(phone, options)["wechat.open"].execute(None, account="main")
        phone.tap.assert_called_once_with(30,55)

    def test_already_open_wechat_does_not_tap_stale_chooser_coordinate(self):
        from phoneflow.device.android import LayoutUnavailable
        phone=Mock();phone.focused_component.return_value=(b"0",b"com.tencent.mm.ui.LauncherUI")
        registry(phone,{"chooser":"fixed","chooser_tap":[30,55]})["wechat.open"].execute(None,account="main")
        phone.tap.assert_not_called();phone.start.assert_not_called();phone.require_focus.assert_not_called()

    def test_correct_account_any_verified_wechat_activity_does_not_relaunch(self):
        phone=Mock()
        for activity in (b"com.tencent.mm.ui.chatting.variants.ChattingMainUI",b"com.tencent.mm.plugin.brandservice.ui.flutter.BizFlutterTLFlutterViewActivity"):
            phone.focused_component.return_value=(b"0",activity)
            registry(phone,{"chooser":"fixed","share_chooser_index":0})["wechat.open"].execute(None,account="main")
        phone.start.assert_not_called();phone.tap.assert_not_called()

    def test_wrong_android_user_never_reused_as_main(self):
        from phoneflow.device.android import LayoutUnavailable
        phone=Mock();phone.focused_component.return_value=(b"999",b"com.tencent.mm.ui.LauncherUI")
        phone.require_focus.side_effect=LayoutUnavailable()
        with self.assertRaises(ProfileUnavailable):registry(phone,{"chooser":"fixed","share_chooser_index":0})["wechat.open"].execute(None,account="main")
        phone.tap.assert_not_called()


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
        phone = Mock();phone.focused_component.return_value=(b"0",b"com.tencent.mm.ui.transmit.SelectConversationUI")
        action = registry(phone, {"allowed_recipients": ["demo"]})["wechat.send"]
        with patch("phoneflow.adapters.wechat.share_picker", side_effect=[(1, 2), (3, 4),(3,4)]):
            send = action.execute(None, account="main", target="demo", text="示例")
            phone.tap.assert_called_once_with(1, 2)
            send()
            phone.tap.assert_called_with(3, 4)


    def test_share_submit_rechecks_same_instance_exact_dialog_and_does_not_click_changed_control(self):
        phone=Mock();phone.focused_component.return_value=(b"0",b"com.tencent.mm.ui.transmit.SelectConversationUI")
        action=registry(phone,{"allowed_recipients":["demo"]})["wechat.send"]
        with patch("phoneflow.adapters.wechat.share_picker",side_effect=[(1,2),(3,4),(9,9)]):
            send=action.execute(None,account="main",target="demo",text="测试")
            with self.assertRaises(TargetUnavailable):send()
        phone.tap.assert_called_once_with(1,2)

    def test_share_submit_rejects_other_android_user(self):
        phone=Mock();phone.focused_component.side_effect=[(b"0",b"com.tencent.mm.ui.transmit.SelectConversationUI"),(b"999",b"com.tencent.mm.ui.transmit.SelectConversationUI")]
        action=registry(phone,{"allowed_recipients":["demo"]})["wechat.send"]
        with patch("phoneflow.adapters.wechat.share_picker",side_effect=[(1,2),(3,4)]):
            send=action.execute(None,account="main",target="demo",text="测试")
            with self.assertRaises(TargetUnavailable):send()
        phone.tap.assert_called_once_with(1,2)


    def test_outgoing_receipt_needs_unique_exact_customer_turn_and_outgoing(self):
        from phoneflow.adapters.wechat import outgoing_turn_confirmed
        a={"speaker":"operator","text":"上一轮"}
        b={"speaker":"customer","text":"第一句"};c={"speaker":"customer","text":"补充一句"}
        d={"speaker":"operator","text":"回复内容"}
        ctx={"messages":[a,b,c]}
        self.assertTrue(outgoing_turn_confirmed(ctx,[a,b,c,d],"回复内容"))
        self.assertFalse(outgoing_turn_confirmed(ctx,[a,b,c],"回复内容"))
        self.assertFalse(outgoing_turn_confirmed(ctx,[a,b,c,d,a,b,c,d],"回复内容"))
        self.assertFalse(outgoing_turn_confirmed(ctx,[a,b,c,{"speaker":"operator","text":"不同内容"}],"回复内容"))
