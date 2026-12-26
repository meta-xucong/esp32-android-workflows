import importlib.util
from pathlib import Path
import tempfile
import unittest

ROOT=Path(__file__).resolve().parent
SPEC=importlib.util.spec_from_file_location("rf_package",ROOT/"package_offline.py")
pack=importlib.util.module_from_spec(SPEC); SPEC.loader.exec_module(pack)

class ManifestTests(unittest.TestCase):
    def test_expected_manifest(self):
        pack.validate_manifest(ROOT/"AndroidManifest.xml")
    def test_changed_surface_rejected(self):
        original=(ROOT/"AndroidManifest.xml").read_text()
        for before,after in [
            ('android.permission.ACCESS_FINE_LOCATION','android.permission.INTERNET'),
            ('android:targetSdkVersion="29"','android:targetSdkVersion="35"'),
            ('android:allowBackup="false"','android:allowBackup="true"'),
            ('android:usesCleartextTraffic="false"','android:usesCleartextTraffic="true"'),
            ('</application>','<service android:name=".Unexpected" android:exported="true"/></application>'),
            ('</manifest>','<uses-permission android:name="android.permission.INTERNET"/></manifest>'),
        ]:
            self.assertIn(before,original)
            with tempfile.TemporaryDirectory() as td:
                path=Path(td)/"AndroidManifest.xml";path.write_text(original.replace(before,after))
                with self.assertRaises(ValueError):pack.validate_manifest(path)
    def test_scan_source_restrictions(self):
        text=(ROOT/"src/org/phoneflow/benchblescan/ScanActivity.java").read_text()
        self.assertIn("setDeviceAddress(TargetConfig.ADDRESS)",text)
        self.assertIn("if(!evidence.eligible(address))return;",text)
        self.assertIn("if(!active || !resumed || callback!=origin",text)
        self.assertIn('stop("PAUSED")',text)
        self.assertIn('stop("TIME_LIMIT")',text)
        self.assertIn("if(Build.VERSION.SDK_INT!=29)",text)
        self.assertNotIn("connectGatt(",text)
        self.assertEqual(text.count("exactDevice.createBond()"),1)
        self.assertIn("pair.setOnClickListener(v->requestPair())",text)
        self.assertEqual(text.count("requestPair()"),2)
        self.assertIn("gate.consume(SystemClock.elapsedRealtimeNanos())",text)
        self.assertIn("hasWindowFocus()",text)
        self.assertIn("BluetoothDevice.BOND_NONE",text)
        self.assertIn("BluetoothDevice.ACTION_BOND_STATE_CHANGED",text)
        self.assertIn("exactDevice.getBondState()",text)
        self.assertIn("BOND_RESULT_UNKNOWN_TIMEOUT",text)
        for forbidden in ("setPin(", "setPairingConfirmation(", "cancelBondProcess(", "removeBond(", "getDeclaredMethod(", "BluetoothDevice.TRANSPORT_", "sendBroadcast("):
            self.assertNotIn(forbidden,text)
        self.assertNotIn("startDiscovery(",text)
        self.assertNotIn("getBytes()",text)

if __name__=="__main__":unittest.main()
