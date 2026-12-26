import unittest
from phoneflow.device.bench_native_categories import parse_categories,summarize_categories,FIELDS
from phoneflow.device.bench_native_replay import FIELDS as STATE_FIELDS
from phoneflow.device.bench_visibility import VisibilityError

N="1"*32
def row(**updates):
    fields=dict(version=1,source_kind="native_lab_categories",instance_nonce=N,native_elapsed_ns=1_100_000_000,epoch=8,unclassified=1,
        hover_enter=1,hover_exit=0,scroll=0,key=0,other_mouse=0,other_source=0,mouse_source_changes=0,consistent=1)
    fields.update(updates)
    return "Row: 0 "+", ".join(f"{k}={fields[k]}" for k in FIELDS)

def state(**updates):
    fields=dict(version=1,source_kind='native_lab_prototype',instance_nonce=N,sequence=1,native_elapsed_ns=1_000_000_000,epoch=8,
        callbacks_registered=1,continuity_verified=0,awake=1,display_on=1,secure=0,unlocked=1,foreground=1,visible=1,
        mouse_moves=1,mouse_buttons=0,touch_pen=0,unclassified=1,positive_x=1,zero=0)
    fields.update(updates)
    return "Row: 0 "+", ".join(f"{k}={fields[k]}" for k in STATE_FIELDS)

class CategoriesTests(unittest.TestCase):
    def test_same_epoch_diagnostic_never_receipt(self):
        detail=summarize_categories(state(),row())
        self.assertEqual(detail["hover_enter"],1)
        self.assertEqual(detail["unclassified"],1)
        self.assertEqual(detail["mouse_moves"],1)
        self.assertFalse(detail["strict_receipt_eligible"]);self.assertFalse(detail["execution_authorized"])
    def test_unknown_subtypes_not_ignored(self):
        for name in ("scroll","key","other_mouse","other_source","hover_exit"):
            d=summarize_categories(state(),row(hover_enter=0,**{name:1}))
            self.assertEqual(d[name],1);self.assertFalse(d["execution_authorized"])
    def test_mismatch_stale_or_bad_aggregate_rejected(self):
        for kwargs in (dict(epoch=9),dict(instance_nonce="2"*32),dict(unclassified=2),dict(consistent=0),dict(native_elapsed_ns=4_000_000_000),dict(native_elapsed_ns=900_000_000),dict(hover_enter=-1),dict(hover_enter=0)):
            with self.subTest(kwargs=kwargs),self.assertRaises(VisibilityError):summarize_categories(state(),row(**kwargs))
        with self.assertRaises(VisibilityError):parse_categories(row()+" extra")
    def test_source_change_preserved(self):
        d=summarize_categories(state(),row(mouse_source_changes=1))
        self.assertEqual(d["mouse_source_changes"],1);self.assertFalse(d["strict_receipt_eligible"])

if __name__=="__main__":unittest.main()
