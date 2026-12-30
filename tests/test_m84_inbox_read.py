import unittest
from unittest.mock import Mock,patch
from phoneflow.adapters import social_identity as native
from phoneflow.device.android import LayoutUnavailable
from phoneflow.publishing import TargetUnavailable


class Product(unittest.TestCase):
    def test_recover_empty_profile_and_inbox_without_navigation_replay(self):
        p=Mock(cast_only=True)
        p.layout.side_effect=["home",LayoutUnavailable,"own",LayoutUnavailable,"inbox"]
        with (patch.object(native,"require_ready"),patch.object(native,"open_app"),
              patch.object(native,"dismiss_private_notice",side_effect=lambda p,f,t:t),
              patch.object(native,"leave_idle_douyin_detail",side_effect=lambda p,f,t:t),
              patch.object(native,"nav",return_value=(1,2)),
              patch.object(native,"account_id",side_effect=[TargetUnavailable,"myId"])):
            self.assertEqual(native.own_inbox(p,"xhs"),("myId","inbox"))
        self.assertEqual((p.tap.call_count,p.renew_window.call_count),(2,2))


class Compatibility(unittest.TestCase):
    def test_only_retry_failed_cast(self):
        with patch.object(native,"require_ready"):
            for platform in ("douyin","xhs"):
                p=Mock(cast_only=True)
                p.layout.side_effect=["ok",LayoutUnavailable,LayoutUnavailable]
                self.assertEqual(native._read_inbox_tab(p,platform),"ok")
                p.renew_window.assert_not_called()
                with self.assertRaises(LayoutUnavailable):native._read_inbox_tab(p,platform)
                p.renew_window.assert_called_once_with(native.SPECS[platform].package)
                p=Mock(cast_only=False)
                p.layout.side_effect=LayoutUnavailable
                with self.assertRaises(LayoutUnavailable):native._read_inbox_tab(p,platform)
                p.renew_window.assert_not_called()


class Counterexamples(unittest.TestCase):
    def test_owner_no_longer_available(self):
        p=Mock(cast_only=True)
        p.layout.side_effect=[LayoutUnavailable,"wrong app"]
        with patch.object(native,"require_ready",side_effect=[None,TargetUnavailable]):
            with self.assertRaises(TargetUnavailable):native._read_inbox_tab(p,"xhs")
        p.renew_window.assert_not_called()
        p.layout.assert_called_once()
        p.tap.assert_not_called()
