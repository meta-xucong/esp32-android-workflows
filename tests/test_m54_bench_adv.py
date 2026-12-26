import json
from pathlib import Path
import unittest
from phoneflow.device.bench_ble_diag import adv_diagnostic,ADV_CODES,ADV_UNSEEN
from phoneflow.device.bench_handshake import BenchError
from phoneflow.device.bench_serial import SerialBenchExchange
from test_m54_bench_serial import SerialFake,info
from test_m54_bench_session import BOARD,BOOT
import test_m54_bench_session as bench_session

BASE={"v":2,"diagnostic":"adv","query":"00000001","board":BOARD,"boot":BOOT,"generation":1,"certified":False,
      **dict.fromkeys(ADV_CODES,ADV_UNSEEN),"starts":0,"stops":0,"start_pending":False,"stop_pending":False,"active":False}
def raw(**change):return json.dumps(BASE|change,separators=(",",":")).encode()+b"\n"
class AdvTests(unittest.TestCase):
    def test_distinct_sdk_and_callback_states(self):
        self.assertEqual(adv_diagnostic(raw(),correlated=True)['adv_status'],ADV_UNSEEN)
        pending=adv_diagnostic(raw(adv_rc=0,rsp_rc=0,adv_status=0,rsp_status=0,starts=1,start_rc=0,start_pending=True),correlated=True)
        self.assertFalse(pending['active']);self.assertEqual(pending['start_status'],ADV_UNSEEN)
        started=adv_diagnostic(raw(adv_rc=0,rsp_rc=0,adv_status=0,rsp_status=0,starts=1,start_rc=0,start_status=0,active=True),correlated=True)
        self.assertTrue(started['active']);self.assertFalse(started['certified'])
        failure=adv_diagnostic(raw(starts=1,start_rc=0,start_status=2),correlated=True);self.assertFalse(failure['active'])
    def test_bad_diag_types_or_inconsistent_rejected(self):
        for d in ({'peer':'private'},{'certified':True},{'starts':True},{'stops':1},{'active':True},{'start_status':0},{'query':'00000000'},{'start_rc':2**32}):
            with self.subTest(d=d),self.assertRaises(BenchError):adv_diagnostic(raw(**d),correlated=True)
    def test_serial_diagnostic_only(self):
        for message,reply in ((b'v2 adv\n',raw()),(b'v2 info\n',raw()),(b'v2 adv\n',info('00000001')),(b'v2 adv\n',raw(query='00000002'))):
            s=SerialFake();x=SerialBenchExchange(s,clock=s.clock,nonce=lambda:'00000001');s.on_write=lambda _,r=reply:s.add(r)
            if message==b'v2 adv\n' and reply==raw():self.assertEqual(adv_diagnostic(x(message,1))['starts'],0);self.assertEqual(s.writes,[b'v2 adv 00000001\n'])
            else:
                with self.assertRaises(BenchError):x(message,1)
    def test_exact_legacy_packet_and_security_contract(self):
        root=Path(__file__).resolve().parents[1];text=(root/'firmware/PhoneFlowButton/PhoneFlowBench.cpp').read_text(encoding='utf-8')
        self.assertIn('benchAdvData[]={2,0x01,0x06,3,0x03,0x12,0x18,3,0x19,0xc2,0x03}',text)
        self.assertIn('benchScanData[1]=0x09',text);self.assertEqual(len('PhoneFlow Bench Pointer')+2,25);self.assertIn('esp_ble_gap_config_scan_rsp_data_raw',text)
        for token in ('ESP_GAP_BLE_ADV_DATA_RAW_SET_COMPLETE_EVT','ESP_GAP_BLE_SCAN_RSP_DATA_RAW_SET_COMPLETE_EVT','ESP_GAP_BLE_ADV_START_COMPLETE_EVT','ESP_GAP_BLE_ADV_STOP_COMPLETE_EVT','ESP_LE_AUTH_REQ_SC_BOND','ESP_IO_CAP_NONE','setKeySize(16)','pairUntil=now+30000','&&pointerAdvReady()'):
            self.assertIn(token,text)
        setup=text.split('void setup(){',1)[1].split('void loop(){',1)[0]
        # A declared helper is not a wired firmware entry. Verify exact active
        # pointer branch and keyboard-only old wrapper inside actual setup.
        self.assertRegex(setup,r'#ifdef PHONEFLOW_POINTER_BENCH\s+configurePointerAdvertising\(\);\s+#else\s+advertising->setAppearance\(BENCH_APPEARANCE\);\s+advertising->addServiceUUID\(hid\.hidService\(\)->getUUID\(\)\);\s+#endif')
        config=text.split('static void configurePointerAdvertising(){',1)[1].split('static bool pointerAdvReady()',1)[0]
        self.assertIn('BLEDevice::setCustomGapHandler(advGap);',config)
        self.assertIn('esp_ble_gap_config_adv_data_raw',config);self.assertIn('esp_ble_gap_config_scan_rsp_data_raw',config)
        self.assertNotIn('esp_ble_gap_start_advertising',setup);self.assertNotIn('esp_ble_gap_start_advertising',config)
        loop=text.split('void loop(){',1)[1]
        self.assertRegex(loop,r'#ifdef PHONEFLOW_POINTER_BENCH\s+&&pointerAdvReady\(\)\s+#endif')
        self.assertRegex(loop,r'#ifdef PHONEFLOW_POINTER_BENCH\s+startPointerAdvertising\(\);\s+#else\s+BLEDevice::startAdvertising\(\);\s+#endif')
        self.assertIn('pairUntil=now+30000;pairing=true;',loop)
        self.assertIn('pairing.exchange(false)&&(int32_t)(millis()-pairUntil.load())<0',text)
    def test_cli_read_only_adv(self):
        result=json.loads(raw());del result['query'];f=bench_session.BenchCliGatesTests();messages,output=f.run_read_only('--diagnose-adv',result);self.assertEqual(messages,[b'v2 info\n',b'v2 adv\n']);self.assertEqual(json.loads(output)['diagnostic'],'adv')
if __name__=='__main__':unittest.main()
