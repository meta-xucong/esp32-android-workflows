"""Readback of a single ordinary HOME, no native phone or ADB transport."""
import unittest
from unittest.mock import Mock
from phoneflow.device import goal_parking as park
from phoneflow.device.commands import CommandTimeout,PhoneCallActive,PhoneOwnerActive

HOME=(b"0",b"com.example.launcher",b"com.example.launcher.Home")
CURRENT=b"mCurrentFocus=Window{a u0 com.example.launcher/.Home}"
ORIGINAL=b"mCurrentFocus=Window{b u0 com.xingin.xhs/.Inbox}"

def displays(focus,*,before=b"0",after=b"0",other=b"mCurrentFocus=null"):
    return b"\n".join((b"PF_TOP_BEFORE",b"mTopFocusedDisplayId="+before,b"PF_DISPLAYS",
                      b"Display: mDisplayId=95555",other,b"Display: mDisplayId=0",focus,
                      b"PF_TOP_AFTER",b"mTopFocusedDisplayId="+after))


class GoalParking(unittest.TestCase):
    def phone(self, replies):
        phone=Mock(owner_state=None)
        phone.shell.side_effect=replies
        return phone

    def test_resolve_exact_current_user_and_component(self):
        p=self.phone([b"0\n",b"priority=0 preferredOrder=0\ncom.example.launcher/.Home\n"])
        self.assertEqual(park.home_target(p), HOME)
        p.shell.assert_called_with("cmd","package","resolve-activity","--brief","--user","0","-a","android.intent.action.MAIN","-c","android.intent.category.HOME")
        p.key.assert_not_called()

    def test_unknown_resolver_and_chooser_never_dispatch(self):
        for value in (b"",b"No activity found",b"android/com.android.internal.app.ResolverActivity",b"com.a/.Home\ncom.b/.Home",CommandTimeout()):
            with self.subTest(value=value):
                p=self.phone([b"0",value]);self.assertIsNone(park.home_target(p));p.key.assert_not_called()
        p=self.phone([b"current"]);self.assertIsNone(park.home_target(p));p.key.assert_not_called()

    def test_one_home_then_exact_readback_or_bounded_late_focus(self):
        for replies in ([CURRENT],[ORIGINAL,CURRENT],[b"mCurrentFocus=null",CURRENT]):
            with self.subTest(replies=replies):
                p=self.phone([displays(ORIGINAL),*[displays(x) for x in replies]]);self.assertTrue(park.send_home_once(p,HOME,"com.xingin.xhs",confirm_empty=lambda:True));p.key.assert_called_once_with("HOME")

    def test_delivery_not_equal_to_verified_exit(self):
        for replies in ([ORIGINAL]*3,[b"mCurrentFocus=null"]*3,[b"mCurrentFocus=Window{a u10 com.example.launcher/.Home}"],
                        [b"mCurrentFocus=Window{a u0 com.example.launcher/.Settings}"],
                        [b"mCurrentFocus=Window{a u0 com.other.app/.Overlay}"],[CURRENT+b"\n"+ORIGINAL]*3,[CommandTimeout()]):
            with self.subTest(replies=replies):
                p=self.phone([displays(ORIGINAL),*[displays(x) if isinstance(x,bytes) else x for x in replies]]);self.assertFalse(park.send_home_once(p,HOME,"com.xingin.xhs",confirm_empty=lambda:True));p.key.assert_called_once_with("HOME")
        p=self.phone([displays(ORIGINAL)]);p.key.side_effect=CommandTimeout();self.assertFalse(park.send_home_once(p,HOME,"com.xingin.xhs",confirm_empty=lambda:True));p.key.assert_called_once_with("HOME")
        p=self.phone([]);self.assertFalse(park.send_home_once(p,None,"com.xingin.xhs",confirm_empty=lambda:True));p.key.assert_not_called()

    def test_call_and_human_override_are_not_swallowed(self):
        p=self.phone([displays(ORIGINAL),displays(CURRENT)]);p.guard_call.side_effect=[None,None,None,PhoneCallActive()];self.assertRaises(PhoneCallActive,park.send_home_once,p,HOME,"com.xingin.xhs",confirm_empty=lambda:True);p.key.assert_called_once_with("HOME")
        p=self.phone([displays(ORIGINAL),displays(CURRENT)]);p.owner_state=Mock();p.owner_state.guard.side_effect=[None,None,None,None,PhoneOwnerActive()];self.assertRaises(PhoneOwnerActive,park.send_home_once,p,HOME,"com.xingin.xhs",confirm_empty=lambda:True);p.key.assert_called_once_with("HOME")

    def test_primary_display_exact_with_virtual_null_but_not_competing_focus(self):
        self.assertEqual(park.default_display_focus(displays(CURRENT)),HOME)
        for raw in (displays(CURRENT,before=b"95555"),displays(CURRENT,after=b"95555"),
                    displays(CURRENT,other=CURRENT),displays(CURRENT+b"\n"+ORIGINAL),
                    displays(CURRENT).replace(b"Display: mDisplayId=0",b"Display: mDisplayId=95555"),
                    displays(CURRENT).replace(b"PF_TOP_AFTER",b"missing")):
            self.assertIsNone(park.default_display_focus(raw))

    def test_pre_dispatch_focus_or_display_uncertain_no_home_key(self):
        for state in (displays(CURRENT),displays(ORIGINAL,after=b"95555"),displays(b"mCurrentFocus=null")):
            p=self.phone([state]);self.assertFalse(park.send_home_once(p,HOME,"com.xingin.xhs",confirm_empty=lambda:True));p.key.assert_not_called()

    def test_confirm_empty_is_fresh_and_retained_editor_never_dispatches(self):
        p=self.phone([displays(ORIGINAL)])
        ready=Mock(return_value=False)
        self.assertFalse(park.send_home_once(p,HOME,"com.xingin.xhs",confirm_empty=ready))
        ready.assert_called_once_with();p.key.assert_not_called()
        p=self.phone([displays(ORIGINAL),displays(CURRENT)])
        ready=Mock(side_effect=lambda: not p.key.called)
        self.assertTrue(park.send_home_once(p,HOME,"com.xingin.xhs",confirm_empty=ready))
        ready.assert_called_once_with();p.key.assert_called_once_with("HOME")

    def test_legacy_foreground_guard_recovers_only_matching_default_display(self):
        from phoneflow.device.foreground_focus import ambiguous_virtual_focus
        from phoneflow.device.human_priority import foreground_guard
        from phoneflow.device.android import Android,LayoutUnavailable
        raw=b"mCurrentFocus=null\n"+ORIGINAL
        p=self.phone([displays(ORIGINAL)])
        self.assertEqual(ambiguous_virtual_focus(p,raw),(b"0",b"com.xingin.xhs",b"com.xingin.xhs.Inbox"))
        p=self.phone([displays(CURRENT)])
        self.assertIsNone(ambiguous_virtual_focus(p,raw))  # changed during independent read
        p=self.phone([])
        self.assertIsNone(ambiguous_virtual_focus(p,ORIGINAL+b"\n"+CURRENT))
        p.shell.assert_not_called()
        p=self.phone([raw,displays(ORIGINAL)])
        Android.require_focus(p,"com.xingin.xhs",activity="com.xingin.xhs.Inbox")
        p=self.phone([raw,displays(ORIGINAL)])
        self.assertEqual(Android.focused_component(p,"com.xingin.xhs"),(b"0",b"com.xingin.xhs.Inbox"))
        p=self.phone([ORIGINAL+b"\n"+CURRENT]);self.assertRaises(LayoutUnavailable,Android.require_focus,p,"com.xingin.xhs")
        p=self.phone([raw,displays(ORIGINAL)]);state=Mock()
        foreground_guard(p,state,"com.xingin.xhs");state.pause_foreground.assert_not_called()
        p=self.phone([raw,displays(CURRENT)]);state=Mock()
        self.assertRaises(PhoneOwnerActive,foreground_guard,p,state,"com.xingin.xhs")
        state.pause_foreground.assert_called_once()
