import unittest

from phoneflow.device.bench_native_gestures import FIELDS,parse_gestures,summarize_gestures
from phoneflow.device.bench_visibility import VisibilityError
from test_m54_native_categories import state,N


def row(**updates):
    v=dict(version=1,source_kind="native_lab_gestures",instance_nonce=N,epoch=8,native_elapsed_ns=1_100_000_000,
           down=1,up=1,button_press=1,button_release=1,moves=0,click_candidate=1,hold_candidate=0,
           drag_candidate=0,scroll_up=0,scroll_down=0,invalid=0,active=0,exhausted=0,
           strict_receipt_eligible=0,execution_authorized=0)
    v.update(updates)
    return "Row: 0 "+", ".join(f"{k}={v[k]}" for k in FIELDS)


class GestureDiagnosticTests(unittest.TestCase):
    def test_dual_callbacks_are_diagnostic_not_physical_counts(self):
        r=summarize_gestures(state(mouse_buttons=4),row())
        self.assertEqual((r["down"],r["button_press"],r["click_candidate"]),(1,1,1))
        self.assertTrue(r["visible_sample"])
        self.assertFalse(r["certified"]);self.assertFalse(r["execution_authorized"])
        self.assertFalse(r["strict_receipt_eligible"])
        self.assertFalse(r["physical_provenance"])
        self.assertNotIn("instance_nonce",r)

    def test_interrupted_visible_sample_remains_diagnostic(self):
        r=summarize_gestures(state(visible=0,mouse_buttons=4),row(active=1,invalid=1))
        self.assertEqual((r["active"],r["exhausted"],r["invalid"]),(1,0,1))
        self.assertFalse(r["visible_sample"]);self.assertFalse(r["execution_authorized"])

    def test_mismatch_or_stale_rows_never_join(self):
        for change in ({"epoch":9},{"instance_nonce":"2"*32},{"native_elapsed_ns":4_000_000_000},
                       {"native_elapsed_ns":900_000_000}):
            with self.subTest(change=change),self.assertRaises(VisibilityError):summarize_gestures(state(),row(**change))

    def test_wrong_schema_counts_or_authority_flags_rejected(self):
        for change in ({"click_candidate":2},{"down":0},{"up":0},{"invalid":-1},{"active":2},
                       {"strict_receipt_eligible":1},{"execution_authorized":1},{"instance_nonce":"0"*32},{"exhausted":1}):
            with self.subTest(change=change),self.assertRaises(VisibilityError):parse_gestures(row(**change))
        with self.assertRaises(VisibilityError):parse_gestures(row()+", text=private")

    def test_view_aggregate_cannot_exceed_activity_events(self):
        for change in ({"click_candidate":0,"drag_candidate":1},{"scroll_up":2},{"button_press":2}):
            with self.subTest(change=change),self.assertRaises(VisibilityError):
                summarize_gestures(state(mouse_buttons=4),row(**change))
        d=summarize_gestures(state(mouse_buttons=1),row(up=0,button_press=0,button_release=0,click_candidate=0,active=1,invalid=1))
        self.assertEqual((d["active"],d["invalid"],d["click_candidate"]),(1,1,0))
