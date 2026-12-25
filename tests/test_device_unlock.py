"""Regression: configured PIN is used through the ordinary unlock path."""
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from contextlib import contextmanager
from unittest.mock import Mock,patch
from phoneflow.console.access import Access,AccessError
from phoneflow.console.device_unlock import DeviceUnlocks
from phoneflow.console.session_unlock import perform_managed
from phoneflow.assistant import wechat_watch

class DeviceUnlockTests(unittest.TestCase):
    def setUp(self):
        self.work=Path(self.enterContext(TemporaryDirectory()))
        self.a={"stable":True,"device_id":"a"}
        self.b={"stable":True,"device_id":"b"}
        self.access=Access({"a":(self.work/"a.toml",None),"b":(self.work/"b.toml",None)})
        self.store=DeviceUnlocks(self.work);self.access.device_unlocks=self.store
        self.enterContext(patch.object(self.store,"identity",side_effect=lambda access,alias:dict(self.a if alias=="a" else self.b)))
        self.enterContext(patch("phoneflow.console.device_unlock.dpapi",side_effect=lambda data,entropy,**kw:bytes(x^0x91 for x in data)))
        self.pin="745823"
        self.store.change(self.access,{"device":"a","op":"save","pin":self.pin})
        self.phone=Mock()
        @contextmanager
        def target(alias,**kw):
            yield self.phone,self.a if alias=="a" else self.b
        self.enterContext(patch.object(self.access,"target",side_effect=target))
        self.prepare=self.enterContext(patch("phoneflow.console.access.screen.prepare",return_value=SimpleNamespace(status="locked",awake=True,locked=True,obstructed=False)))
        self.recognize=self.enterContext(patch("phoneflow.console.access.screen.recognize_pin_screen",return_value=True))
        self.enter=self.enterContext(patch("phoneflow.console.access.screen.enter_pin",return_value=True))
    def test_saved_configuration_uses_pin_for_all_access_ready_callers(self):
        self.assertNotIn(self.pin,self.store.path.read_text())
        self.assertTrue(self.store.view(self.access,"a")["configured"])
        self.assertFalse(self.store.view(self.access,"b")["configured"])
        self.assertEqual(self.access.ready("a"),self.a)
        self.enter.assert_called_once()
        self.assertEqual(self.enter.call_args.args[1],self.pin)
        self.assertEqual(self.prepare.call_count,1)
        self.recognize.assert_not_called()
        self.assertEqual(self.store.view(self.access,"a")["last"]["result"],"ready")
        self.assertNotIn(self.pin,str(self.store.view(self.access,"a")))
        with self.assertRaises(AccessError) as cm:self.access.ready("b")
        self.assertEqual(cm.exception.status,"locked")
        self.enter.assert_called_once()
    def test_failed_credential_is_revoked_no_retry(self):
        def reject(phone,pin,on_attempt,on_stage):
            on_stage("credential_input");on_attempt();return False
        self.enter.side_effect=reject
        with self.assertRaises(AccessError) as cm:self.access.ready("a")
        self.assertEqual(cm.exception.status,"unlock_failed")
        self.assertFalse(self.store.view(self.access,"a")["configured"])
        self.assertEqual(self.store.view(self.access,"a")["last"]["result"],"entry_unconfirmed")
        with self.assertRaises(AccessError):self.access.ready("a")
        self.enter.assert_called_once()
    def test_unlocked_and_unknown_ui_do_not_enter(self):
        self.prepare.return_value=SimpleNamespace(status="ready")
        self.assertEqual(self.access.ready("a"),self.a)
        self.enter.assert_not_called()
        self.prepare.return_value=SimpleNamespace(status="locked",awake=True,locked=True,obstructed=True)
        with self.assertRaises(AccessError):self.access.ready("a")
        self.enter.assert_not_called()
        self.assertTrue(self.store.view(self.access,"a")["configured"])
    def test_transition_before_entry_does_not_report_bad_password(self):
        def delayed(phone,pin,on_attempt,on_stage):
            on_stage("recognize_pin");return False
        self.enter.side_effect=delayed
        with patch("phoneflow.console.access.screen.read_screen",return_value=SimpleNamespace(status="ready")):
            self.assertEqual(self.access.ready("a"),self.a)
        self.assertTrue(self.store.view(self.access,"a")["configured"])
        self.assertFalse(self.store.view(self.access,"a")["last"]["entry_started"])
        self.recognize.assert_not_called()
    def test_managed_worker_uses_normal_shared_path_and_cancel(self):
        sch=Mock();sch.current.return_value=True
        run={"spec":{"device":"a","customer_service":True}}
        with patch.object(wechat_watch,"unchanged",return_value=({"_binding":self.a},None,None)):
            self.assertEqual(perform_managed(sch,self.access,run),"ready")
            self.enter.assert_called_once()
            sch.current.return_value=False
            self.assertEqual(perform_managed(sch,self.access,run),"cancelled")
            self.enter.assert_called_once()

if __name__=="__main__":unittest.main()
