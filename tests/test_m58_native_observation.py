"""Synthetic evidence only; no Android/native data source or execution path."""
from dataclasses import replace
import unittest

from phoneflow.device import bench_native_observation as lab
from phoneflow.device.hardware_lab import EvidenceKind as Kind
from phoneflow.device.hardware_capabilities import production_hardware_ready


class NativeObservationTests(unittest.TestCase):
    def fixture(self,scenario):
        start=lab.Window.NEUTRAL_TARGET
        end=start
        if scenario in (lab.Scenario.ASCII_EDITOR,lab.Scenario.IME_EDITOR):start=end=lab.Window.NEUTRAL_EDITOR
        elif scenario is lab.Scenario.NORMAL_NAVIGATION:start=lab.Window.NEUTRAL_START
        elif scenario is lab.Scenario.NONSECURE_LOCK:start=lab.Window.NORMAL_LOCK
        p=lab.Observation("a"*32,7,1000,3,0,2,0,start,True,True,True,False,False,
                          start is lab.Window.NORMAL_LOCK,False)
        q=replace(p,sequence=8,elapsed_ms=1100,window=end,keyguard_showing=False)
        counts={k:0 for k in lab.COMMON|lab.SCENARIO_FIELDS[scenario]}
        if scenario is lab.Scenario.DIRECT_TOUCH:
            counts.update(source=lab.SOURCE_TOUCHSCREEN,tool_type=lab.TOOL_TYPE_FINGER,max_pointers=1,down=1,up=1,
                          same_neutral_target=1,absolute_axes=1,event_display_match=1)
        elif scenario in (lab.Scenario.ASCII_EDITOR,lab.Scenario.IME_EDITOR):
            counts.update(source=lab.SOURCE_KEYBOARD,matches=1,layout_unchanged=1,editor_unchanged=1)
            if scenario is lab.Scenario.IME_EDITOR:counts.update(ime_unchanged=1,owner_selected_ime=1)
        else:counts.update(normal_system_observed=1,owner_observed=1,target_verified=1)
        return dict(kind=Kind.ANDROID_NATIVE,before=p,after=q,counts=counts,
                    peripheral=lab.PeripheralEvidence.EXTERNAL_NONVIRTUAL_MATCH,
                    display_evidence=lab.DisplayEvidence.EVENT_AND_WINDOW,
                    candidate_evidence=lab.CandidateEvidence.INDEPENDENT_NEUTRAL_OBSERVATION)

    def test_all_consistent_samples_are_only_candidates_or_simulation(self):
        for scenario in lab.Scenario:
            args=self.fixture(scenario)
            native=lab.assess(scenario,**args)
            self.assertTrue(native["result"].startswith("candidate_"))
            for field in ("certified","production_ready","execution_authorized","actual_native_source_available"):
                self.assertIs(native[field],False)
            self.assertEqual(lab.assess(scenario,**(args|{"kind":Kind.SIMULATION}))["result"],"simulation_pass")
            self.assertEqual(lab.assess(scenario,**(args|{"kind":Kind.BROWSER}))["result"],"native_evidence_required")
        self.assertFalse(production_hardware_ready())

    def test_direct_touch_rejects_mouse_touchpad_stylus_multi_and_window_only(self):
        scenario=lab.Scenario.DIRECT_TOUCH; args=self.fixture(scenario)
        for patch in ({"source":0x2002},{"source":0x100008},{"tool_type":2},{"tool_type":3},
                      {"max_pointers":2},{"up":0},{"down":2},{"absolute_axes":0},{"event_display_match":0}):
            self.assertEqual(lab.assess(scenario,**(args|{"counts":args["counts"]|patch}))["result"],"mismatch")
        self.assertEqual(lab.assess(scenario,**(args|{"display_evidence":lab.DisplayEvidence.WINDOW_ONLY}))["result"],"event_display_evidence_required")
        for peripheral in (lab.PeripheralEvidence.UNKNOWN,lab.PeripheralEvidence.OTHER):
            self.assertEqual(lab.assess(scenario,**(args|{"peripheral":peripheral}))["result"],"independent_peripheral_evidence_required")

    def test_ascii_and_ime_distinguish_physical_layout_and_composition(self):
        for scenario in (lab.Scenario.ASCII_EDITOR,lab.Scenario.IME_EDITOR):
            args=self.fixture(scenario)
            for patch in ({"source":0x1002},{"matches":0},{"composing":1},{"paste_or_other_input":1},
                          {"layout_unchanged":0},{"editor_unchanged":0}):
                self.assertEqual(lab.assess(scenario,**(args|{"counts":args["counts"]|patch}))["result"],"mismatch")
        scenario=lab.Scenario.IME_EDITOR;args=self.fixture(scenario)
        self.assertEqual(lab.assess(scenario,**(args|{"candidate_evidence":lab.CandidateEvidence.UNKNOWN}))["result"],"ime_candidate_evidence_required")
        for key in ("ime_unchanged","owner_selected_ime"):
            self.assertEqual(lab.assess(scenario,**(args|{"counts":args["counts"]|{key:0}}))["result"],"mismatch")

    def test_system_navigation_not_hid_and_secure_lock_never_eligible(self):
        scenario=lab.Scenario.NONSECURE_LOCK;args=self.fixture(scenario)
        self.assertEqual(lab.assess(scenario,**args)["result"],"candidate_system_observation")
        for flag in ("secure_device","secure_keyguard","device_locked"):
            altered=replace(args["before"],**{flag:True})
            self.assertEqual(lab.assess(scenario,**(args|{"before":altered}))["result"],"secure_or_unknown_lock_not_eligible")
        args2=args|{"counts":args["counts"]|{"credential_challenge":1}}
        self.assertEqual(lab.assess(scenario,**args2)["result"],"mismatch")
        nav=self.fixture(lab.Scenario.NORMAL_NAVIGATION)
        # A secure device already normally unlocked can appear in a navigation
        # sample; it does not grant any lock or credential action.
        nav=nav|{"before":replace(nav["before"],secure_device=True),"after":replace(nav["after"],secure_device=True)}
        self.assertEqual(lab.assess(lab.Scenario.NORMAL_NAVIGATION,**nav)["result"],"candidate_system_observation")

    def test_cross_instance_device_display_rotation_replay_focus_or_call_rejected(self):
        scenario=lab.Scenario.DIRECT_TOUCH;args=self.fixture(scenario)
        for patch in ({"instance_nonce":"b"*32},{"device_epoch":4},{"display_id":1},{"display_epoch":3},
                      {"rotation":1},{"sequence":7},{"elapsed_ms":1000},{"elapsed_ms":40000},
                      {"call_idle":False},{"awake":False},{"display_on":False},{"window":lab.Window.UNKNOWN}):
            self.assertEqual(lab.assess(scenario,**(args|{"after":replace(args["after"],**patch)}))["result"],"mismatch")
        for category in lab.COMMON:
            self.assertEqual(lab.assess(scenario,**(args|{"counts":args["counts"]|{category:1}}))["result"],"mismatch")

    def test_schema_rejects_unknown_booleans_raw_data_and_fake_enums(self):
        scenario=lab.Scenario.IME_EDITOR;args=self.fixture(scenario)
        for patch in ({"counts":args["counts"]|{"matches":True}},{"counts":args["counts"]|{"text":"private"}},
                      {"peripheral":"external_nonvirtual_match"},{"display_evidence":"event_and_window"},
                      {"after":replace(args["after"],secure_keyguard=None)},{"before":replace(args["before"],display_id=True)}):
            with self.assertRaises(ValueError):lab.assess(scenario,**(args|patch))


if __name__=="__main__":unittest.main()
