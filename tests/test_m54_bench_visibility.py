"""Synthetic C1 visibility admission tests -- no native or hardware evidence."""
from dataclasses import replace
import unittest

from phoneflow.device.bench_visibility import (
    EvidenceSource, LabTarget, PointerCounters, VisibilityError,
    VisibilityGuard, VisibilitySample,
)


TARGET = LabTarget("opaque-board-phone-binding", "http://192.168.10.2:8769/pointer",
                   "1234567890abcdef1234567890abcdef")
ZERO = PointerCounters(0, 0, 0, 0, 0)


class FakeVisibility:
    """Injects contract shapes only; cannot provide real device attestation."""
    def __init__(self):
        self.now = 100.0
        self.sequence = 0
        self.edits = {}
        self.error = None
        self.delay = 0.01

    def clock(self):
        return self.now

    def observe(self):
        self.now += self.delay
        self.sequence += 1
        if self.error:
            raise self.error
        shape = VisibilitySample(
            source=EvidenceSource.NATIVE_OBSERVER, device_id=TARGET.device_id,
            page_url=TARGET.page_url, page_nonce=TARGET.page_nonce,
            sequence=self.sequence, observed_at=self.now, visibility_epoch=0,
            continuity_verified=True, device_verified=True,
            page_verified=True, awake=True, display_on=True, secure_keyguard=False,
            unlocked=True, foreground=True, visible=True, counters=ZERO,
        )
        return replace(shape, **self.edits)

    def guard(self, **kwargs):
        return VisibilityGuard(TARGET, observe=self.observe, clock=self.clock, **kwargs)


class VisibilityTests(unittest.TestCase):
    def assert_invalid(self, guard):
        with self.assertRaises(VisibilityError):
            guard("before_execute")
        self.assertTrue(guard.blocked)
        with self.assertRaises(VisibilityError):
            guard("before_execute")

    def test_normal_separate_hook_sites_keep_fresh_zero_baseline(self):
        fake = FakeVisibility()
        guard = fake.guard()
        for phase in ("before_observe", "after_observe", "observe_wait",
                      "before_independent_authorization", "execute_wait",
                      "before_prepare", "before_execute"):
            fake.now += 0.2
            self.assertIs(guard(phase), True)
        self.assertFalse(guard.blocked)

    def test_wake_keyguard_privacy_and_identity_checks_are_type_strict(self):
        for field, value in (
            ("awake", False), ("display_on", False), ("secure_keyguard", True),
            ("unlocked", False), ("foreground", False), ("visible", False),
            ("device_verified", False), ("page_verified", False),
            ("device_id", "another"), ("page_url", "http://192.168.10.2:8769/other"),
            ("page_nonce", "a" * 32),
            ("awake", "true"), ("display_on", 1), ("secure_keyguard", "false"),
            ("secure_keyguard", 0), ("unlocked", 1), ("foreground", 1),
            ("visible", "true"), ("device_verified", 1), ("page_verified", 1),
        ):
            with self.subTest(field=field, value=value):
                fake = FakeVisibility()
                guard = fake.guard()
                fake.edits[field] = value
                self.assert_invalid(guard)

    def test_missing_or_browser_only_page_attestation_cannot_be_accepted(self):
        for source in ("native_observer", EvidenceSource.SIMULATION, None):
            fake = FakeVisibility()
            fake.edits["source"] = source
            self.assert_invalid(fake.guard())
        fake = FakeVisibility()
        fake.edits["page_verified"] = None
        self.assert_invalid(fake.guard())
        fake = FakeVisibility()
        guard = VisibilityGuard(TARGET, observe=lambda: None, clock=fake.clock)
        self.assert_invalid(guard)

    def test_nonzero_and_noninteger_counts_latch_failure(self):
        for name in ("moves", "buttons", "touch_or_pen", "nonphysical", "positive_x"):
            for bad in (1, -1, False, "0", 0.0, None):
                with self.subTest(name=name, bad=bad):
                    fake = FakeVisibility()
                    guard = fake.guard()
                    self.assertTrue(guard("before_observe"))
                    fake.edits["counters"] = replace(ZERO, **{name: bad})
                    self.assert_invalid(guard)
                    fake.edits.clear()
                    self.assert_invalid(guard)

    def test_state_change_recovered_before_next_input_remains_blocked(self):
        fake = FakeVisibility()
        guard = fake.guard()
        self.assertTrue(guard("before_observe"))
        fake.edits["display_on"] = False
        self.assert_invalid(guard)
        fake.edits.clear()
        self.assert_invalid(guard)

    def test_intervening_change_or_monitor_coverage_gap_is_not_hidden_by_current_state(self):
        for edits in ({"continuity_verified": False}, {"continuity_verified": "true"},
                      {"visibility_epoch": False}, {"visibility_epoch": "0"},
                      {"visibility_epoch": 1}, {"visibility_epoch": -1}):
            fake = FakeVisibility()
            guard = fake.guard()
            self.assertTrue(guard("before_observe"))
            fake.edits.update(edits)
            # Current state/counters may be indistinguishable from baseline,
            # but intervening changes or an uncovered interval invalidate it.
            self.assert_invalid(guard)

    def test_future_stale_and_bad_timestamp(self):
        for bad in (98.0, 105.0, -1, "100.0", True, float("nan"), float("inf"), 10**500):
            fake = FakeVisibility()
            fake.edits["observed_at"] = bad
            self.assert_invalid(fake.guard())

    def test_sequence_replay_and_forward_sequence_with_replayed_time(self):
        for edits in ({"sequence": 0}, {"sequence": True}, {"sequence": "1"},
                      {"sequence": 1}, {"observed_at": 100.01}):
            fake = FakeVisibility()
            guard = fake.guard()
            self.assertTrue(guard("before_observe"))
            fake.edits.update(edits)
            self.assert_invalid(guard)

    def test_polling_gap_and_blocked_observer_never_close_hole(self):
        for delayed in ("between", "during", "combined", "backward"):
            fake = FakeVisibility()
            guard = fake.guard()
            self.assertTrue(guard("before_observe"))
            if delayed == "between":
                fake.now += 2.1
            elif delayed == "during":
                fake.delay = 2.1
            elif delayed == "combined":
                fake.now += 1.2
                fake.delay = 1.2  # each gap alone fine, combined not fine
            else:
                fake.now -= 1
            self.assert_invalid(guard)

    def test_observer_exception_cancellation_and_clock_invalid(self):
        fake = FakeVisibility()
        guard = fake.guard()
        self.assertTrue(guard("before_observe"))
        fake.error = TimeoutError("private observer details")
        with self.assertRaisesRegex(VisibilityError, "^visibility observer unavailable$"):
            guard("execute_wait")
        fake.error = None
        self.assert_invalid(guard)

        fake = FakeVisibility()
        guard = fake.guard()
        self.assertTrue(guard("before_observe"))
        guard.cancel()
        self.assert_invalid(guard)

        fake = FakeVisibility()
        fake.now = float("nan")
        self.assert_invalid(fake.guard())

    def test_simulated_snapshots_can_test_predicate_not_executable_guard(self):
        fake = FakeVisibility()
        fake.edits["source"] = EvidenceSource.SIMULATION
        guard = fake.guard(source=EvidenceSource.SIMULATION)
        self.assertTrue(guard.check())
        self.assert_invalid(guard)

    def test_non_neutral_public_ambiguous_or_userinfo_urls_and_no_nonce(self):
        for url in ("https://192.168.10.2:8769/pointer", "http://example.org:8769/pointer",
                    "http://192.168.10.2:8769/other", "http://192.168.10.2:8769/pointer?x=1",
                    "http://user@192.168.10.2:8769/pointer", "http://192.168.10.2/pointer",
                    "http://192.168.10.2:8769/pointer#fragment", "http://8.8.8.8:8769/pointer",
                    "http://192.168.10.2:8769/pointer?", " http://192.168.10.2:8769/pointer",
                    "http://192.168.10.2:99999/pointer", None):
            with self.subTest(url=url), self.assertRaises(VisibilityError):
                LabTarget(TARGET.device_id, url, TARGET.page_nonce)
        for nonce in (None, "0" * 32, "bad"):
            with self.assertRaises(VisibilityError):
                LabTarget(TARGET.device_id, TARGET.page_url, nonce)

    def test_no_large_or_inverted_timeouts(self):
        fake = FakeVisibility()
        for age, gap in ((0, 1), (1, 0), (2, 1), (1, 6), (True, 2),
                         (1, float("nan")), (10**500, 2)):
            with self.subTest(age=age, gap=gap), self.assertRaises(VisibilityError):
                fake.guard(max_age=age, max_gap=gap)


if __name__ == "__main__":
    unittest.main()
