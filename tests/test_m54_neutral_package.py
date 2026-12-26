"""Offline packaging admission regression; no Android device or signing tool required."""
import importlib.util
from pathlib import Path
import tempfile
import unittest
import zipfile

ROOT=Path(__file__).resolve().parents[1]
SPEC=importlib.util.spec_from_file_location("neutral_package",ROOT/"android/bench-neutral/package_offline.py")
MOD=importlib.util.module_from_spec(SPEC); SPEC.loader.exec_module(MOD)
MANIFEST=(ROOT/"android/bench-neutral/AndroidManifest.xml").read_text(encoding="utf-8")
BADGING="package: name='org.phoneflow.benchneutral'\nminSdkVersion:'26'\ntargetSdkVersion:'35'\nlaunchable-activity: name='org.phoneflow.benchneutral.NeutralActivity'"

class NeutralPackageTest(unittest.TestCase):
    def manifest(self,text):
        with tempfile.TemporaryDirectory() as temp:
            p=Path(temp)/"manifest.xml";p.write_text(text,encoding="utf-8");MOD.validate_manifest(p)
    def archive(self,names,badging=BADGING,permissions=""):
        with tempfile.TemporaryDirectory() as temp:
            p=Path(temp)/"app.apk"
            with zipfile.ZipFile(p,"w") as z:
                for name in names:z.writestr(name,b"dex\n" if name=="classes.dex" else b"demo")
            MOD.validate_packaged(p,permissions,badging)
    def test_exact_manifest(self): self.manifest(MANIFEST)
    def test_permission_or_exported_service_rejected(self):
        for change in (MANIFEST.replace("<uses-sdk",'<uses-permission android:name="android.permission.INTERNET"/><uses-sdk'), MANIFEST.replace("<provider",'<service android:name=".Unexpected" android:exported="true"/><provider')):
            with self.subTest(change=change),self.assertRaises(ValueError):self.manifest(change)
    def test_manifest_root_attribute_rejected(self):
        with self.assertRaises(ValueError):self.manifest(MANIFEST.replace('package="org.phoneflow.benchneutral"', 'package="org.phoneflow.benchneutral" android:sharedUserId="android.uid.system"'))
    def test_restore_and_provider_security_drift(self):
        for old,new in (("allowBackup=\"false\"","allowBackup=\"true\""),("grantUriPermissions=\"false\"","grantUriPermissions=\"true\""),("android.permission.DUMP","android.permission.INTERNET"),("usesCleartextTraffic=\"false\"","usesCleartextTraffic=\"true\""),('android:targetSdkVersion="35"','android:targetSdkVersion="29"')):
            with self.subTest(old=old),self.assertRaises(ValueError):self.manifest(MANIFEST.replace(old,new))
    def test_expected_payload(self): self.archive(["AndroidManifest.xml","classes.dex","resources.arsc"])
    def test_unknown_payload_or_permissions_or_debug_rejected(self):
        names=["AndroidManifest.xml","classes.dex","resources.arsc"]
        for args in ((names+["assets/private.txt"],BADGING,""),(names,BADGING,"uses-permission: name='android.permission.INTERNET'"),(names,BADGING+"\napplication-debuggable",""),(names,BADGING.replace("26","23"),"")):
            with self.subTest(args=args),self.assertRaises(ValueError):self.archive(*args)

if __name__=='__main__':unittest.main()
