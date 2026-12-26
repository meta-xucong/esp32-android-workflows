import unittest
from phoneflow.device.bench_native_hover_receipt import assess_pointer_hover
from test_m54_native_categories import state,row


def baseline(**kw):
    v=dict(epoch=6,sequence=5,mouse_moves=0,positive_x=0,unclassified=0,zero=1)
    v.update(kw);return state(**v)


def posterior(**kw):
    v=dict(epoch=8,sequence=6,native_elapsed_ns=1_300_000_000)
    v.update(kw);return state(**v)


def categories(**kw):
    v=dict(epoch=8,native_elapsed_ns=1_600_000_000)
    v.update(kw);return row(**v)


class NativeHoverReceiptTests(unittest.TestCase):
    def test_normal_hover_retains_original_unknown(self):
        for kind in ("hover_enter","hover_exit"):
            detail={"hover_enter":0,kind:1}
            result=assess_pointer_hover(baseline(),posterior(),categories(**detail))
            self.assertTrue(result["candidate_observation"])
            self.assertEqual(result["unclassified"],1)
            self.assertEqual(result[kind],1)
            self.assertFalse(result["strict_receipt_eligible"])
            self.assertFalse(result["execution_authorized"])
            self.assertFalse(result["physical_provenance"])
            self.assertFalse(result["certified"])

    def test_both_hover_categories_and_plain_move(self):
        for count in (0,2):
            result=assess_pointer_hover(baseline(),posterior(epoch=7+count,unclassified=count),
                categories(epoch=7+count,unclassified=count,hover_enter=count//2,hover_exit=count//2))
            self.assertTrue(result["candidate_observation"],result)
            self.assertEqual(result["unclassified"],count)

    def test_other_unknown_and_source_changes_reject(self):
        for kind in ("scroll","key","other_mouse","other_source"):
            with self.subTest(kind=kind):
                result=assess_pointer_hover(baseline(),posterior(),categories(hover_enter=0,**{kind:1}))
                self.assertFalse(result["candidate_observation"]);self.assertEqual(result["unclassified"],1)
        for a,b in ((posterior(),categories(mouse_source_changes=1)),
                    (posterior(mouse_buttons=1,epoch=9),categories(epoch=9)),
                    (posterior(touch_pen=1,epoch=9),categories(epoch=9)),
                    (posterior(epoch=9,unclassified=2),categories(epoch=9,unclassified=2,hover_enter=2))):
            self.assertFalse(assess_pointer_hover(baseline(),a,b)["candidate_observation"])

    def test_wrong_nonce_epoch_or_freshness_and_no_movement_reject(self):
        for before,after,detail in (
            (baseline(),posterior(instance_nonce="2"*32),categories()),
            (baseline(),posterior(epoch=9),categories(epoch=9)),
            (baseline(),posterior(),categories(epoch=9)),
            (baseline(),posterior(sequence=7),categories()),
            (baseline(),posterior(),categories(native_elapsed_ns=1_200_000_000)),
            (baseline(),posterior(native_elapsed_ns=2_900_000_000),categories(native_elapsed_ns=3_100_000_000)),
            (baseline(),posterior(positive_x=0),categories()),
            (baseline(),posterior(visible=0),categories()),
            (baseline(secure=1),posterior(),categories()),
            (baseline(zero=0,mouse_moves=1),posterior(),categories()),
            (baseline(),posterior(),categories()+" extra")):
            with self.subTest(before=before,after=after,detail=detail):
                r=assess_pointer_hover(before,after,detail)
                self.assertFalse(r["candidate_observation"]);self.assertFalse(r["execution_authorized"])
