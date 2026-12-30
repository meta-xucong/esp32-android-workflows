"""APK transfer checks use loopback only. No phones or debug tools."""
from hashlib import sha256
from http.client import HTTPConnection
from ipaddress import IPv4Interface
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
import os
from unittest import TestCase,skipUnless
from unittest.mock import patch
from tools.build_hid_ime import cast_signer, build
from phoneflow.device.commands import DeviceOffline

from tools.cast_install import Transfer, PAGE, artifact, select


class Local(TestCase):
    def setUp(self):
        self.data=b"PK\x03\x04sample"
        self.server=Transfer(IPv4Interface("127.0.0.1/32"),self.data)
        self.thread=Thread(target=self.server.run,daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.stop.set()
        self.thread.join(2)
        self.server.server_close()
        self.assertFalse(self.thread.is_alive())

    def request(self,path="",method="GET",host=None):
        client=HTTPConnection("127.0.0.1",self.server.server_port,timeout=2)
        try:
            client.request(method,self.server.route+path,headers={"Host":host or self.server.host})
            r=client.getresponse()
            return r.status,r.read(),r.headers
        finally:client.close()


class Product(Local):
    @skipUnless(os.name=="nt","Windows profile")
    def test_viewer_can_be_updated_with_the_same_signing_identity(self):
        with TemporaryDirectory() as name,patch.object(Path,"home",return_value=Path(name)):
            stage=Path(name)/"temp"
            stage.mkdir()
            key=stage/"test.p12"
            def generate(env):key.write_bytes(b"local fixture only")
            first=cast_signer(stage,generate)
            key.unlink()
            second=cast_signer(stage,lambda _:self.fail("replaced existing signer"))
            self.assertTrue(first["PHONEFLOW_BUILD_SECRET"]==second["PHONEFLOW_BUILD_SECRET"])
            self.assertEqual(key.read_bytes(),b"local fixture only")
            persisted=next(Path(name).rglob("*.dpapi")).read_bytes()
            self.assertFalse(first["PHONEFLOW_BUILD_SECRET"].encode() in persisted)
            self.assertNotIn(key.read_bytes(),persisted)

    def test_only_expected_app(self):
        status,body,headers=self.request()
        self.assertEqual((status,body),(200,PAGE))
        self.assertIn(b'PhoneFlow-Cast.apk',body)
        status,data,headers=self.request("PhoneFlow-Cast.apk")
        self.assertEqual((status,data),(200,self.data))
        self.assertEqual(headers["Cache-Control"],"no-store")
        self.assertEqual(headers.get_content_type(),"application/vnd.android.package-archive")

    def test_local_file(self):
        with TemporaryDirectory() as d:
            root=Path(d)
            (root/"phoneflow-cast-test.apk").write_bytes(self.data)
            (root/"phoneflow-cast-test.apk.sha256").write_text(sha256(self.data).hexdigest(),encoding="ascii")
            self.assertEqual(artifact(root),self.data)


class Compatibility(Local):
    def test_no_accidental_reuse_in_other_apps(self):
        for options in (dict(local_sign=True),dict(cast=True,local_sign=True,test_sign=True)):
            with self.assertRaises(ValueError):build(None,None,None,None,**options)

    def test_two_phones_and_preview(self):
        self.assertEqual(self.request(method="HEAD")[1],b"")
        for _ in range(2):self.assertEqual(self.request("PhoneFlow-Cast.apk")[1],self.data)

    def test_wifi_only(self):
        self.assertEqual(str(select(["192.168.8.13/24","169.254.1.1/16"])),"192.168.8.13/24")
        for rows in ([],["192.168.8.13/24","10.1.1.4/24"],["127.0.0.1/8"],["8.8.8.8/24"]):
            with self.assertRaises(ValueError):select(rows)

    def test_stops(self):
        self.assertFalse(self.server.allowed("127.0.0.2"))
        self.assertTrue(self.server.allowed("127.0.0.1"))
        self.server.deadline=0
        self.assertFalse(self.server.allowed("127.0.0.1"))


class Counterexamples(Local):
    @skipUnless(os.name=="nt","Windows profile")
    def test_unreadable_key_must_not_rotate_identity(self):
        with TemporaryDirectory() as name,patch.object(Path,"home",return_value=Path(name)):
            store=Path(name)/".phoneflow"/"android-signing"/"viewer.dpapi"
            store.parent.mkdir(parents=True)
            store.write_bytes(b"invalid")
            with self.assertRaises(DeviceOffline):
                cast_signer(Path(name),lambda _:self.fail("not authorized to replace signer"))
            self.assertEqual(store.read_bytes(),b"invalid")

    def test_reject_mismatched_host_traversal_and_writes(self):
        for path in ("../config/local.toml","%2e%2e/","PhoneFlow-Cast.apk.bak","?file=other"):
            self.assertEqual(self.request(path)[0],404)
        self.assertEqual(self.request(host="untrusted.invalid")[0],403)
        self.assertEqual(self.request(method="POST")[0],501)
        c=HTTPConnection("127.0.0.1",self.server.server_port,timeout=2)
        try:
            c.request("GET","/PhoneFlow-Cast.apk")
            self.assertEqual(c.getresponse().status,404)
        finally:c.close()

    def test_corrupt_apk_is_not_served(self):
        with TemporaryDirectory() as d:
            root=Path(d)
            (root/"phoneflow-cast-test.apk").write_bytes(self.data+b"tampered")
            (root/"phoneflow-cast-test.apk.sha256").write_text(sha256(self.data).hexdigest(),encoding="ascii")
            with self.assertRaises(ValueError):artifact(root)
