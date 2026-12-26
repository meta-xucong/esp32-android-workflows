import importlib.util
from pathlib import Path
import tempfile
import unittest
import zipfile

ROOT=Path(__file__).resolve().parents[1]
BASE=ROOT/'android/bench-neutral-uid'
spec=importlib.util.spec_from_file_location('uid_pack',BASE/'package_offline.py')
mod=importlib.util.module_from_spec(spec);spec.loader.exec_module(mod)
MANIFEST=(BASE/'AndroidManifest.xml').read_text(encoding='utf-8')
SRC=(BASE/'src/org/phoneflow/benchneutraluid/UidCheckActivity.java').read_text(encoding='utf-8')
BADGING="package: name='org.phoneflow.benchneutraluid'\nminSdkVersion:'26'\ntargetSdkVersion:'35'\nlaunchable-activity: name='org.phoneflow.benchneutraluid.UidCheckActivity'"
TREE='\n'.join('E: '+x for x in ('manifest','uses-sdk','queries','provider','application','activity','intent-filter','action','category'))+'\norg.phoneflow.benchneutral.state\nallowBackup(0x01010280)=false\nusesCleartextTraffic(0x010104ec)=false'
class UidProbeTests(unittest.TestCase):
    def parse(self,text):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/'manifest.xml';p.write_text(text,encoding='utf-8');mod.validate_manifest(p)
    def apk(self,names=('AndroidManifest.xml','resources.arsc','classes.dex'),permissions='',badging=BADGING,tree=TREE):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/'app.apk'
            with zipfile.ZipFile(p,'w') as z:
                for name in names:z.writestr(name,b'dex\n' if name=='classes.dex' else b'fixture')
            mod.validate_apk(p,permissions,badging,tree)
    def test_manifest_fixed_query_no_permissions(self):self.parse(MANIFEST)
    def test_reject_scope_and_identity_drift(self):
        for change in (MANIFEST.replace('org.phoneflow.benchneutral.state','com.other.provider'),MANIFEST.replace('<queries>','<uses-permission android:name="android.permission.DUMP"/><queries>'),MANIFEST.replace('<queries>','<queries><package android:name="com.other"/>'),MANIFEST.replace('<activity','<service android:name=".Extra" android:exported="true"/><activity'),MANIFEST.replace('package="org.phoneflow.benchneutraluid"','package="org.phoneflow.benchneutraluid" android:sharedUserId="android.uid.shell"'),MANIFEST.replace('allowBackup="false"','allowBackup="true"')):
            with self.subTest(change=change),self.assertRaises(ValueError):self.parse(change)
    def test_exact_apk(self):self.apk()
    def test_reject_apk_permissions_extra_payload_components_debug(self):
        for changes in (dict(permissions="uses-permission: name='android.permission.DUMP'"),dict(names=('AndroidManifest.xml','resources.arsc','classes.dex','assets/extra')),dict(tree=TREE+'\nE: service'),dict(badging=BADGING+'\napplication-debuggable')):
            with self.subTest(changes=changes),self.assertRaises(ValueError):self.apk(**changes)
    def test_source_query_once_no_payload_read_or_write(self):
        self.assertEqual(SRC.count('getContentResolver().query('),1)
        self.assertIn('Process.isApplicationUid(Process.myUid())',SRC);self.assertIn('resolveContentProvider(AUTHORITY,0)',SRC);self.assertIn('!"android.permission.DUMP".equals(p.readPermission)',SRC)
        self.assertIn('if (started) return;',SRC);self.assertIn('check.setEnabled(false)',SRC)
        self.assertIn('query(Uri.parse(URI),null,null,null,null)',SRC)
        self.assertIn('catch(SecurityException denial)',SRC);self.assertIn('return "SECURITY_EXCEPTION";',SRC)
        self.assertIn('return "PROVIDER_NOT_FOUND";',SRC);self.assertIn('return "UNEXPECTED_SUCCESS";',SRC)
        for forbidden in ('getContentResolver().insert','getContentResolver().update','getContentResolver().delete','getContentResolver().call','moveToFirst','getString(','getColumn','openFile','java.net','android.accessibilityservice','Runtime.getRuntime','ProcessBuilder'):
            self.assertNotIn(forbidden,SRC)

if __name__=='__main__':unittest.main()
