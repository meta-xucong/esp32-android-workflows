import unittest

from phoneflow.device.hardware_lab import EvidenceKind as Kind, LabScenario as Scenario, RULES, assess, lab_progress
from phoneflow.device.hardware_capabilities import status, production_hardware_ready

def valid(scenario):
    rule=RULES[scenario]
    c=dict.fromkeys(rule.required,0)
    c.update(dict.fromkeys(rule.ones|rule.positive,1))
    if "hold_ms" in c:c["hold_ms"]=700 if scenario==Scenario.MOUSE_HOLD else 100
    return c

class LabEvidenceTests(unittest.TestCase):
    def test_all_scenarios_only_simulation_pass_not_certification(self):
        for scenario in Scenario:
            counts=valid(scenario);r=assess(scenario,kind=Kind.SIMULATION,source=RULES[scenario].source,counts=counts)
            self.assertEqual(r["result"],"simulation_pass")
            self.assertIs(r["certified"],False)
            self.assertIs(r["production_ready"],False)

    def test_wrong_source_or_invalid_events_never_match(self):
        for scenario in Scenario:
            c=valid(scenario);source=RULES[scenario].source
            self.assertEqual(assess(scenario,kind=Kind.SIMULATION,source="touch",counts=c)["result"],"mismatch")
            for key in ("unexpected","cancel","synthetic"):
                self.assertEqual(assess(scenario,kind=Kind.SIMULATION,source=source,counts=c|{key:1})["result"],"mismatch")
            with self.assertRaises(ValueError):assess(scenario,kind=Kind.SIMULATION,source=source,counts=c|{"unexpected":True})
            with self.assertRaises(ValueError):assess(scenario,kind=Kind.SIMULATION,source=source,counts=c|{"text":"private"})
        c=valid(Scenario.MOUSE_CLICK)
        for key in ("down","up","same_target"):
            self.assertEqual(assess(Scenario.MOUSE_CLICK,kind=Kind.BROWSER,source="mouse",counts=c|{key:2})["result"],"mismatch")

    def test_hold_outside_bounded_interval_and_missing_drag_destination(self):
        for ms in (0,499,2001):
            self.assertEqual(assess(Scenario.MOUSE_HOLD,kind=Kind.BROWSER,source="mouse",counts=valid(Scenario.MOUSE_HOLD)|{"hold_ms":ms})["result"],"mismatch")
        self.assertEqual(assess(Scenario.MOUSE_DRAG,kind=Kind.BROWSER,source="mouse",counts=valid(Scenario.MOUSE_DRAG)|{"dest_target":0})["result"],"mismatch")

    def test_short_click_cannot_be_reclassified_from_hold_or_displaced_release(self):
        scenario=Scenario.MOUSE_CLICK
        for ms in (500,700,3000):
            self.assertEqual(assess(scenario,kind=Kind.BROWSER,source="mouse",counts=valid(scenario)|{"hold_ms":ms})["result"],"mismatch")
        self.assertEqual(assess(scenario,kind=Kind.BROWSER,source="mouse",counts=valid(scenario)|{"hold_ms":499})["result"],"candidate_observation")
        self.assertEqual(assess(scenario,kind=Kind.BROWSER,source="mouse",counts=valid(scenario)|{"moved":1})["result"],"mismatch")
        old=valid(scenario);old.pop("hold_ms")
        with self.assertRaises(ValueError):
            assess(scenario,kind=Kind.BROWSER,source="mouse",counts=old)

    def test_browser_native_boundaries_and_no_status_promotion(self):
        for scenario in (Scenario.MOUSE_WHEEL,Scenario.DIRECT_TOUCH,Scenario.ASCII_SAMPLE,Scenario.IME_SAMPLE,Scenario.SYSTEM_NAVIGATION):
            self.assertEqual(assess(scenario,kind=Kind.BROWSER,source=RULES[scenario].source,counts=valid(scenario))["result"],"native_evidence_required")
            r=assess(scenario,kind=Kind.ANDROID_NATIVE,source=RULES[scenario].source,counts=valid(scenario))
            self.assertEqual(r["result"],"candidate_observation")
            self.assertFalse(r["certified"])
        self.assertFalse(lab_progress()["production_ready"])
        self.assertEqual(lab_progress()["stages"]["relative_pointer"],"movement_observed_strict_pending")
        self.assertFalse(production_hardware_ready())
        self.assertTrue(all(x=="unverified" for x in status()["capabilities"].values()))
