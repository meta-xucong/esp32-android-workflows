import unittest

from phoneflow.device import screen
from tests.test_console_access import LOCK, phone


PANEL = (b'<hierarchy><node package="com.android.systemui" resource-id="com.android.systemui:id/keyguard_lock_screen_panel" '
         b'bounds="[0,0][1152,2256]"/><node package="com.android.systemui" '
         b'resource-id="com.android.systemui:id/hw_keyguard_bottom_area"/></hierarchy>')
PIN = (b'<hierarchy><node package="com.android.systemui" resource-id="com.android.systemui:id/keyguard_security_container"/>'
       b'<node package="com.android.systemui" resource-id="com.android.systemui:id/keyguard_fixed_length_pin_view"/>'
       b'<node package="com.android.systemui" resource-id="com.android.systemui:id/fixedPinEntry" '
       b'class="android.widget.EditText" focused="true" enabled="true" text=""/></hierarchy>')


class HuaweiLockTests(unittest.TestCase):
    def test_recognizes_system_pin_and_rejects_sim_or_unfocused_entry(self):
        self.assertTrue(screen.pin_screen(phone(PIN, LOCK, b""), require_empty=True))
        for tree in (PIN.replace(b'focused="true"', b'focused="false"'),
                     PIN.replace(b'fixedPinEntry', b'simPinEntry'),
                     PIN.replace(b'text=""', b'text="occupied"'),
                     PIN.replace(b'com.android.systemui', b'com.example.app')):
            self.assertFalse(screen.pin_screen(phone(tree), require_empty=True))

    def test_reveals_only_confirmed_huawei_lock_panel(self):
        d = phone(PANEL, LOCK, b"", PIN, LOCK, b"")
        self.assertTrue(screen.recognize_pin_screen(d, require_empty=True))
        self.assertTrue(any("swipe" in repr(call) for call in d.transport.calls))
        d = phone(PANEL.replace(b'hw_keyguard_bottom_area', b'other'))
        self.assertFalse(screen.recognize_pin_screen(d, require_empty=True))
        self.assertFalse(any("swipe" in repr(call) for call in d.transport.calls))


if __name__ == "__main__":
    unittest.main()
