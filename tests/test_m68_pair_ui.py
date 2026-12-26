import unittest
from tools.bench_pair_ui import parse_scan_screen, read_scan_screen


class ExactScannerVisualTests(unittest.TestCase):
    def fixture(self,state="TARGET_SEEN",counts=(13,13,13,13,13)):
        total,named,hid,legacy,connectable=counts
        return [("PF-BLE-SCAN",(238,170)),(state,(167,241)),
                (f"packets={total} named={named} hid={hid}",(521,317)),
                (f"legacy={legacy} connectable={connectable}",(450,389))]
    def parse(self,english,buttons=[("配对本实验设备",(540,777))]):
        return parse_scan_screen(english,buttons,width=1080,height=2400)
    def test_exact_target_and_unique_button(self):
        self.assertEqual(self.parse(self.fixture())["point"],(540,777))
        self.assertEqual(self.parse(self.fixture("TARGET SEEN"))["point"],(540,777))
        visual=[(text.replace("=","-"),point) for text,point in self.fixture("TARGET SEEN")]
        self.assertEqual(self.parse(visual)["point"],(540,777))
    def test_no_second_pair_or_pending_pair(self):
        for state in ("BONDING","BOND_REQUESTED","BOND_RESULT_UNKNOWN_TIMEOUT","BONDED_SYSTEM","SCAN_REQUESTED","EXISTING_OR_IN_PROGRESS","TIME_LIMIT"):
            self.assertIsNone(self.parse(self.fixture(state))["point"])
    def test_terminal_counters_ocr_error_never_reauthorizes_pair(self):
        result=self.parse([(t.replace("11","II"),p) for t,p in self.fixture("BONDED SYSTEM",(11,11,11,11,11))])
        self.assertEqual(result["state"],"BONDED_SYSTEM")
        self.assertIsNone(result["packets"])
        self.assertIsNone(result["point"])
        self.assertIsNone(self.parse([(t.replace("11","II"),p) for t,p in self.fixture("TARGET_SEEN",(11,11,11,11,11))]))

    def test_missing_or_ambiguous_evidence(self):
        for counts in ((0,0,0,0,0),(13,0,13,13,13),(13,13,0,13,13),(13,13,13,13,0)):
            self.assertIsNone(self.parse(self.fixture(counts=counts))["point"])
        self.assertIsNone(self.parse(self.fixture(counts=(3,4,3,3,3))))
        self.assertIsNone(self.parse(self.fixture(),[] )["point"])
        self.assertIsNone(self.parse(self.fixture(),[("配对本实验设备",(540,777))]*2)["point"])
        self.assertIsNone(self.parse(self.fixture(),[("配对本实验设备",(10,10))])["point"])
        self.assertIsNone(self.parse([("Other UI",(0,0)),*self.fixture()[1:]]))
        self.assertIsNone(read_scan_screen(b"not png",lambda *a,**k: self.fail("no OCR")))
