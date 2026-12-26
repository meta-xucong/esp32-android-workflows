from pathlib import Path
import json
import unittest

from phoneflow.device.bench_handshake import BOOT_FIELDS, BOOT_STAGES, INFO_FIELDS, BenchError, boot_stage, parse, probe

class StartupContract(unittest.TestCase):
    def test_optional_sdk_manufacturer_never_dereferenced(self):
        source=(Path(__file__).resolve().parents[1]/"firmware/PhoneFlowButton/PhoneFlowBench.cpp").read_text()
        # Pinned Arduino 2.0.17 manufacturer(name) assumes manufacturer() created its characteristic.
        # For this bench the optional characteristic is omitted entirely.
        self.assertNotIn("hid.manufacturer(",source)
        setup=source[source.index("void setup(){"):source.index("void loop(){")]
        self.assertLess(setup.index("if(!server)"),setup.index("server->setCallbacks"))
        self.assertLess(setup.index("if(!input)"),setup.index("hid.hidInfo"))
        self.assertLess(setup.index("esp_bluedroid_get_status"),setup.index("BLEDevice::createServer"))
        self.assertLess(setup.index("hid.startServices()"),setup.index("bootReady=watchdogReady"))
        self.assertNotIn("startAdvertising(",setup)
        self.assertIn("return bootReady&&watchdogReady",source)
        self.assertIn('if(!bootReady)return "unavailable"', source)

    def test_unexpected_pin_prompt_never_becomes_an_input_authorization(self):
        source=(Path(__file__).resolve().parents[1]/"firmware/PhoneFlowButton/PhoneFlowBench.cpp").read_text()
        for name,next_name in (("onPassKeyRequest()", "onPassKeyNotify("),
                               ("onPassKeyNotify(", "onSecurityRequest()"),
                               ("onConfirmPIN(", "onAuthenticationComplete(")):
            callback=source[source.index(name):source.index(next_name)]
            self.assertIn("authenticated=false;invalidated=true;",callback)
        self.assertIn("ESP_LE_AUTH_REQ_SC_BOND",source)
        self.assertIn("security.setCapability(ESP_IO_CAP_NONE)",source)

    def test_diagnostics_not_receipts(self):
        for stage in BOOT_STAGES:
            record={"v":2,"diagnostic":"boot_stage","stage":stage,"certified":False}
            raw=json.dumps(record).encode()
            self.assertEqual(boot_stage(raw),stage)
            with self.assertRaises(BenchError):parse(raw,fields=INFO_FIELDS)
            for change in ({"certified":True},{"stage":"forged"},{"v":True},{"stage":[]},{"board":"fake"}):
                self.assertIsNone(boot_stage(json.dumps({**record,**change}).encode()))
        self.assertIsNone(boot_stage(b'{"v":2,"v":2,"diagnostic":"boot_stage","stage":"ready","certified":false}'))

    def test_unavailable_and_boot_diagnostic_cannot_execute(self):
        info={"v":2,"firmware":"phoneflow-hid-bench","board":"123456789abc","boot":"87654321","session":"00000000","generation":1,"paired":False,"state":"unavailable","certified":False}
        for response in (info,{"v":2,"diagnostic":"boot_stage","stage":"ready","certified":False}):
            calls=[]
            def exchange(message, timeout):
                calls.append(message)
                return json.dumps(response).encode()
            with self.assertRaises(BenchError):
                probe(exchange,expected_board=info["board"],authorized=True,clock=lambda:0,deadline=2)
            self.assertEqual(calls,[b"v2 info\n"])
