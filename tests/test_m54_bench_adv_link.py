import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch
from tools.check_bench_adv_link import audit,LinkAuditError

CB='advGap(esp_gap_ble_cb_event_t, esp_ble_gap_cb_param_t*)'
SET='BLEDevice::setCustomGapHandler(void (*)(esp_gap_ble_cb_event_t, esp_ble_gap_cb_param_t*))'
DIS='BLEDevice::gapEventHandler(esp_gap_ble_cb_event_t, esp_ble_gap_cb_param_t*)'
def fixture(drop=None,bad_pointer=False,bad_forward=False):
    tables={
        'setup()':f'<setup()>:\n l32r a10, 1000\n call8 2010 <{SET}>\n movi a11, 11\n call8 2020 <esp_ble_gap_config_adv_data_raw>\n movi.n a11, 25\n call8 2030 <esp_ble_gap_config_scan_rsp_data_raw>',
        SET:f'<{SET}>:\n l32r a8, 1004\n s32i.n a2, a8, 0',
        DIS:f'<{DIS}>:\n l32r a4, 1004\n l32i.n a4, a4, 0\n callx8 a4',
        CB:f'<{CB}>:\n retw.n',
        'loop()':'<loop()>:\n call8 2024 <esp_ble_gap_start_advertising>\n call8 2028 <stopPointerAdvertising()>',
        'stopPointerAdvertising()':'<stopPointerAdvertising()>:\n call8 2034 <esp_ble_gap_stop_advertising>'}
    if drop:tables['setup()']=tables['setup()'].replace(drop,'other_call')
    if bad_forward:tables[DIS]=tables[DIS].replace('callx8 a4','callx8 a5')
    def run(*args):
        if '-C' in args and args[0]=='nm':return f'00002000 t {CB}\n00003000 B BLEDevice::m_customGapHandler\n'
        if any(str(a).startswith('--disassemble=') for a in args):return tables[next(a.split('=',1)[1] for a in args if str(a).startswith('--disassemble='))]
        if '--start-address=0x1000' in args:return ' 1000 '+('01200000' if bad_pointer else '00200000')+'   \n'
        if '--start-address=0x1004' in args:return ' 1004 00300000   \n'
        raise AssertionError(args)
    return run
class LinkTests(unittest.TestCase):
    def go(self,**opts):
        with tempfile.TemporaryDirectory() as d:
            elf=Path(d)/'fixture.elf';elf.touch()
            with patch('tools.check_bench_adv_link.run',fixture(**opts)):return audit(elf,'objdump','nm')
    def test_actual_call_path_and_pointer(self):
        r=self.go();self.assertTrue(r['callback_pointer_matches']);self.assertTrue(r['sdk_dispatch_matches']);self.assertFalse(r['hardware_verified'])
    def test_missing_config_call_fails(self):
        for name in ('esp_ble_gap_config_adv_data_raw','esp_ble_gap_config_scan_rsp_data_raw'):
            with self.subTest(name=name),self.assertRaises(LinkAuditError):self.go(drop=name)
    def test_wrong_registered_callback_and_sdk_dispatch_fail(self):
        for d in ({'bad_pointer':True},{'bad_forward':True}):
            with self.subTest(d=d),self.assertRaises(LinkAuditError):self.go(**d)
if __name__=='__main__':unittest.main()
