from types import SimpleNamespace
import unittest
from unittest.mock import Mock,patch
from phoneflow import social_private_once
from phoneflow.device import screen
from phoneflow.device.commands import DeviceOffline,PhoneOwnerActive,PhoneCallActive,CommandError
from test_console_access import phone

SLEEP=b"mWakefulness=Asleep\nshowing=true\nsecure=false\noccluded=false\nmSimSecure=false\n"
LOCK=SLEEP.replace(b"Asleep",b"Awake")
READY=LOCK.replace(b"showing=true",b"showing=false")

class WakeTests(unittest.TestCase):
    def test_nonsecure_slow_transition_single_normal_wake_and_dismiss(self):
        d=phone(SLEEP,b"",LOCK,b"",LOCK,READY)
        self.assertEqual(screen.prepare(d).status,"ready")
        self.assertEqual([x for x in d.transport.calls if "input keyevent KEYCODE_WAKEUP" in x or "wm dismiss-keyguard" in x],
                         [("shell","input keyevent KEYCODE_WAKEUP"),("shell","wm dismiss-keyguard")])
        self.assertEqual(len(d.transport.calls),6)
    def test_secure_lock_never_tries_nonsecure_retry(self):
        secure=LOCK.replace(b"secure=false",b"secure=true")
        d=phone(secure,b"",secure)
        result=screen.prepare(d)
        self.assertEqual(result.status,"locked");self.assertTrue(result.secure)
        self.assertEqual(d.transport.calls.count(("shell","wm dismiss-keyguard")),1)
    def test_sim_and_unknown_protection_are_not_dismissed(self):
        d=phone(LOCK.replace(b"mSimSecure=false",b"mSimSecure=true"))
        self.assertTrue(screen.prepare(d).obstructed);self.assertEqual(len(d.transport.calls),1)
        with self.assertRaises(CommandError):screen.prepare(phone(LOCK.replace(b"secure=false",b"secure=unknown")))
    def test_ready_not_woken_and_failed_connection_not_retried(self):
        d=phone(READY)
        self.assertEqual(screen.prepare(d).status,"ready");self.assertEqual(len(d.transport.calls),1)
        with self.assertRaises(DeviceOffline):screen.prepare(phone(DeviceOffline()))
    def test_both_social_background_entrypoints_use_one_normal_prepare(self):
        for platform in ("douyin","xhs"):
            package=social_private_once.native.SPECS[platform].package
            app=SimpleNamespace(access=SimpleNamespace(device_unlocks=Mock()))
            device=Mock();device.owner_package=package
            state=Mock()
            with self.subTest(platform=platform),patch("phoneflow.device.human_priority.admission",
                    side_effect=[screen.Screen(False,True,False,False,False),screen.Screen(True,False,False,False,False)]) as admission,patch.object(screen,"prepare",return_value=screen.Screen(True,False,False,False,False)) as prepare:
                social_private_once.prepare_background(app,"test",device,{},state,package,None)
                prepare.assert_called_once_with(device)
                app.access.device_unlocks.attempt.assert_not_called()
                self.assertEqual(admission.call_count,2)
                self.assertEqual(device.owner_package,package)
            with patch("phoneflow.device.human_priority.admission",side_effect=PhoneOwnerActive()),patch.object(screen,"prepare") as prepare:
                with self.assertRaises(PhoneOwnerActive):social_private_once.prepare_background(app,"test",device,{},state,package,None)
                prepare.assert_not_called()
            with patch("phoneflow.device.human_priority.admission",return_value=screen.Screen(False,True,False)),patch.object(screen,"prepare",side_effect=PhoneCallActive()) as prepare:
                with self.assertRaises(PhoneCallActive):social_private_once.prepare_background(app,"test",device,{},state,package,None)
                app.access.device_unlocks.attempt.assert_not_called()

if __name__=="__main__":unittest.main()
