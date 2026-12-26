"""Synthetic parser fixtures only, never real native/visible capture evidence."""
from dataclasses import replace
import unittest

from phoneflow.device.bench_visibility import EvidenceSource, LabTarget, VisibilityError, VisibilityGuard
from phoneflow.device.bench_visibility_source import NativePageReadback, ReadbackObserver


TARGET = LabTarget("opaque-test-device", "http://192.168.10.2:8769/pointer",
                   "1234567890abcdef1234567890abcdef")
PKG = "com.example.browser"
POWER = "mWakefulness=Awake\nDisplay Power: state=ON\n"
POLICY = "  showing=false\n  inputRestricted=false\n  secure=false\n  mIsShowing=false\n  mInputRestricted=false\n"
FOCUS = "mCurrentFocus=null\n  mCurrentFocus=Window{a0b1 u0 com.example.browser/com.example.browser.TestActivity}\n"
MARKER = f"PF-LAB {TARGET.page_nonce} VISIBLE 1 M 0 B 0 T 0 U 0 X 0 E 0"


class Fixture:
    def __init__(self):
        self.now = 100.0
        self.seq = 0
        self.delay = 0.01
        self.edits = {}
        self.deadlines = []

    def clock(self):
        return self.now

    def read(self, deadline):
        self.deadlines.append(deadline)
        self.now += self.delay
        self.seq += 1
        raw = NativePageReadback(
            source=EvidenceSource.SIMULATION,
            raw_identity=TARGET.device_id+"\r\n", raw_power=POWER, raw_policy=POLICY, raw_focus=FOCUS,
            page_instance_url=TARGET.page_url, registered_nonce=TARGET.page_nonce,
            visible_marker=MARKER, marker_from_visible_surface=True, marker_count=1,
            page_binding_verified=True, native_identity_verified=True,
            native_continuity_verified=True, page_continuity_verified=True, native_epoch=0,
            sequence=self.seq, observed_at=self.now,
        )
        return replace(raw, **self.edits)

    def observer(self, **kwargs):
        return ReadbackObserver(TARGET, expected_package=PKG, reader=self.read, clock=self.clock, **kwargs)

    def guard(self):
        return VisibilityGuard(TARGET, observe=self.observer(), clock=self.clock, source=EvidenceSource.SIMULATION)


class ReadbackTests(unittest.TestCase):
    def test_exact_native_fields_and_visible_marker_fixture_only(self):
        fixture = Fixture()
        observer = fixture.observer()
        sample = observer()
        self.assertIs(sample.source, EvidenceSource.SIMULATION)
        self.assertTrue(sample.awake and sample.display_on and sample.unlocked and sample.foreground and sample.visible)
        self.assertIs(sample.secure_keyguard, False)
        self.assertTrue(sample.counters.is_zero())
        self.assertEqual(fixture.deadlines[0], 101.0)
        guard = VisibilityGuard(TARGET, observe=observer, clock=fixture.clock, source=EvidenceSource.SIMULATION)
        self.assertTrue(guard.check())
        with self.assertRaises(VisibilityError):
            guard("before_execute")

    def test_native_power_keyguard_and_focus_negative_states(self):
        for field, value in (
            ("raw_power", POWER.replace("Awake", "Asleep")),
            ("raw_power", POWER.replace("state=ON", "state=OFF")),
            ("raw_policy", POLICY.replace("secure=false", "secure=true")),
            ("raw_policy", POLICY.replace("showing=false", "showing=true").replace("mIsShowing=false", "mIsShowing=true")),
            ("raw_policy", POLICY.replace("inputRestricted=false", "inputRestricted=true").replace("mInputRestricted=false", "mInputRestricted=true")),
            ("raw_focus", FOCUS.replace(PKG, "com.example.other")),
            ("visible_marker", MARKER.replace("VISIBLE 1", "VISIBLE 0")),
            ("visible_marker", MARKER.replace("M 0", "M 1")),
        ):
            with self.subTest(field=field, value=value):
                fixture = Fixture()
                fixture.edits[field] = value
                guard = fixture.guard()
                with self.assertRaises(VisibilityError):
                    guard.check()
                self.assertTrue(guard.blocked)

    def test_reject_ambiguous_or_missing_native_readbacks_even_if_one_matches(self):
        for field, value in (
            ("raw_power", POWER+"mWakefulness=Awake\n"),
            ("raw_power", POWER+"Display Power: state=OFF\n"),
            ("raw_power", "mWakefulness=Awake"),
            ("raw_policy", POLICY+"secure=false\n"),
            ("raw_policy", POLICY.replace("secure=false\n", "")),
            ("raw_policy", POLICY.replace("mIsShowing=false", "mIsShowing=true")),
            ("raw_focus", FOCUS+FOCUS.splitlines()[1]),
            ("raw_focus", "mCurrentFocus=null\n"),
            ("raw_focus", FOCUS.replace("u0", "u10")),
            ("raw_focus", "browser title "+PKG),
            ("raw_power", "\x00"+POWER),
        ):
            with self.subTest(field=field, value=value):
                fixture = Fixture()
                fixture.edits[field] = value
                with self.assertRaises(VisibilityError):
                    fixture.observer()()

    def test_never_infer_url_identity_nonce_or_visible_marker_from_config(self):
        for field, value in (
            ("raw_identity", TARGET.device_id+"\n"+TARGET.device_id),
            ("raw_identity", "192.168.10.2"),
            ("native_identity_verified", 1),
            ("page_instance_url", None),
            ("page_instance_url", TARGET.page_url+"/lookalike"),
            ("registered_nonce", "a"*32),
            ("page_binding_verified", "true"),
            ("marker_from_visible_surface", 1),
            ("marker_count", True),
            ("marker_count", 2),
            ("visible_marker", MARKER.replace(TARGET.page_nonce, "a"*32)),
            ("visible_marker", MARKER+"\n"+MARKER),
            ("visible_marker", MARKER.replace("E 0", "E 9007199254740992")),
            ("visible_marker", MARKER.replace("M 0", "M -1")),
            ("visible_marker", MARKER.replace("M 0", "M 01")),
            ("visible_marker", MARKER+" "),
            ("visible_marker", "browser title PhoneFlow 中立鼠标检测"),
        ):
            with self.subTest(field=field, value=value):
                fixture = Fixture()
                fixture.edits[field] = value
                with self.assertRaises(VisibilityError):
                    fixture.observer()()

    def test_independent_continuity_missing_or_transient_change_epochs(self):
        for field, value in (
            ("native_continuity_verified", False), ("page_continuity_verified", "true"),
            ("native_continuity_verified", 1), ("native_epoch", True), ("sequence", True),
            ("sequence", -1), ("native_epoch", -1),
            ("observed_at", 99.9), ("observed_at", 101.5),
        ):
            fixture = Fixture()
            fixture.edits[field] = value
            with self.subTest(field=field), self.assertRaises(VisibilityError):
                fixture.observer()()
        for edits in ({"native_epoch": 1}, {"visible_marker": MARKER.replace("E 0", "E 1")}):
            fixture = Fixture()
            guard = fixture.guard()
            self.assertTrue(guard.check())
            fixture.edits.update(edits)
            with self.assertRaises(VisibilityError):
                guard.check()
            fixture.edits.clear()
            with self.assertRaises(VisibilityError):
                guard.check()

    def test_authenticated_reader_is_missing_default_and_receipt_mandatory(self):
        fixture = Fixture()
        with self.assertRaises(VisibilityError):
            fixture.observer(source=EvidenceSource.NATIVE_OBSERVER)
        fixture.edits["source"] = EvidenceSource.NATIVE_OBSERVER
        with self.assertRaises(VisibilityError):
            fixture.observer()()  # default simulation denies mismatched native label
        with self.assertRaises(VisibilityError):
            fixture.observer(source=EvidenceSource.NATIVE_OBSERVER, verify_receipt=lambda raw: True)()
        fixture.edits["receipt"] = b"synthetic invalid receipt"
        for bad in (False, 1, "true", None):
            with self.assertRaises(VisibilityError):
                fixture.observer(source=EvidenceSource.NATIVE_OBSERVER, verify_receipt=lambda raw: bad)()
        # Test positive receipt plumbing in isolation (NOT a real attestation
        # or simulated serial execution).
        seen = []
        def verifier(raw):
            seen.append(raw.receipt)
            return True
        observer = fixture.observer(source=EvidenceSource.NATIVE_OBSERVER, verify_receipt=verifier)
        self.assertEqual(observer().source, EvidenceSource.NATIVE_OBSERVER)
        self.assertEqual(seen, [b"synthetic invalid receipt"])

    def test_bounded_readback_and_verifier_deadlines(self):
        fixture = Fixture()
        fixture.delay = 1.1
        with self.assertRaises(VisibilityError):
            fixture.observer()()

        fixture = Fixture()
        fixture.edits.update(source=EvidenceSource.NATIVE_OBSERVER, receipt=b"synthetic")
        def slow(raw):
            fixture.now += 1.1
            return True
        observer = fixture.observer(source=EvidenceSource.NATIVE_OBSERVER, verify_receipt=slow)
        with self.assertRaises(VisibilityError):
            observer()

    def test_marker_terminal_newline_and_epoch_no_cancellation(self):
        fixture = Fixture()
        fixture.edits.update(native_epoch=1, visible_marker=MARKER+"\r\n")
        guard = fixture.guard()
        self.assertTrue(guard.check())
        fixture.edits.update(native_epoch=0, visible_marker=MARKER.replace("E 0", "E 1"))
        with self.assertRaises(VisibilityError):
            guard.check()


if __name__ == "__main__":
    unittest.main()
