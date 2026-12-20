import unittest

from phoneflow.adapters.wechat import ProfileUnavailable, registry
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
