import json
import unittest
from phoneflow.device.bench_ble_diag import BLE_FIELDS, COUNTERS, ble_diagnostic, HID_FIELDS, hid_diagnostic
from phoneflow.device.bench_handshake import BenchError, INFO_FIELDS, RECEIPT_FIELDS, parse
from phoneflow.device.bench_serial import SerialBenchExchange
from test_m54_bench_serial import SerialFake, info

BASE = {"v":2,"diagnostic":"ble","query":"00000001","board":"123456789abc","boot":"87654321",
        "generation":1,"certified":False,**dict.fromkeys(COUNTERS,0),"connect_reason":0,
        "enc_result":0,"auth_mode":0,"auth_error":0,"auth_outcome":0,"disconnect_reason":0}


def raw(**overrides):
    return json.dumps({**BASE,**overrides},separators=(",",":")).encode()+b"\n"


class BleDiagnosticTests(unittest.TestCase):
    def test_correlated_read_only_round_trip_and_distinct_response_type(self):
        s=SerialFake()
        x=SerialBenchExchange(s, clock=s.clock, nonce=lambda:"00000001")
        s.on_write=lambda _:s.add(raw(windows=1,connects=1,connect_reason=1,enc_requests=1,
                                      auth_events=1,auth_ok=1,auth_outcome=1,auth_mode=9))
        value=ble_diagnostic(x(b"v2 ble\n",1))
        self.assertEqual(value["auth_ok"],1)
        self.assertEqual(s.writes,[b"v2 ble 00000001\n"])
        for fields in (INFO_FIELDS,RECEIPT_FIELDS):
            with self.assertRaises(BenchError):
                parse(raw(),fields=fields)

    def test_sanitized_standard_failure_code_is_evidence_not_diagnosis(self):
        result=ble_diagnostic(raw(windows=2,connects=1,connect_reason=1,enc_requests=1,
                                  auth_events=1,auth_fail=1,auth_error=5,auth_outcome=2,
                                  disconnects=1,disconnect_reason=19),correlated=True)
        self.assertEqual(result["auth_error"],5)
        self.assertFalse(result["certified"])
        self.assertNotIn("address", result)
        self.assertNotIn("pin",result)

    def test_wrong_nonce_type_and_action_route_cannot_consume_ble(self):
        for message,data in ((b"v2 info\n",raw()),(b"v2 ble\n",info("00000001")),
                             (b"v2 ble\n",raw(query="00000003")),
                             (b"v2 execute 123456789abc 87654321 01020304 1 00000001\n",raw())):
            s=SerialFake();x=SerialBenchExchange(s,clock=s.clock,nonce=lambda:"00000001")
            s.on_write=lambda _,d=data:s.add(d)
            with self.assertRaises(BenchError):x(message,1)
            self.assertEqual(len(s.writes),1)

    def test_extra_raw_data_noninteger_and_inconsistent_state_rejected(self):
        for change in ({"pin":0},{"address":"private"},{"key":"private"},{"certified":True},{"generation":True},
                       {"connects":True},{"auth_error":-1},{"enc_result":2**32},{"disconnect_reason":65536},
                       {"rejects":1},{"auth_ok":1},{"auth_outcome":1},{"auth_error":5},
                       {"connect_reason":1},{"query":"00000000"},{"boot":"00000000"}):
            with self.subTest(change=change):
                with self.assertRaises(BenchError):ble_diagnostic(raw(**change),correlated=True)

    def test_worst_case_frame_with_saturation_fits_transport(self):
        m=0xffffffff
        value={**BASE,**dict.fromkeys(COUNTERS,m),"connect_reason":3,
               "enc_result":-2147483648,"auth_mode":255,"auth_error":0,"auth_outcome":5,
               "disconnect_reason":65535}
        data=json.dumps(value,separators=(",",":")).encode()+b"\n"
        self.assertLessEqual(len(data),512)
        self.assertEqual(set(ble_diagnostic(data,correlated=True)), BLE_FIELDS)

    def test_late_ble_can_not_supply_new_info(self):
        s=SerialFake();tokens=iter(("00000001","00000002"));x=SerialBenchExchange(s,clock=s.clock,nonce=lambda:next(tokens))
        s.on_write=lambda _:s.add(raw())
        x(b"v2 ble\n",1)
        s.on_write=lambda _:s.add(raw()+info("00000002",state="idle"))
        self.assertEqual(json.loads(x(b"v2 info\n",1))["state"],"idle")


HID_BASE={"v":2,"diagnostic":"hid","query":"00000001","board":"123456789abc","boot":"87654321",
          "generation":1,"certified":False,"actions":0,"neutrals":0,"sdk_calls":0,"sdk_accepted":0,
          "stage":0,"sdk_result":0,"interface_known":False,"notify_enabled":False}

def hid_raw(**overrides):
    return json.dumps({**HID_BASE,**overrides},separators=(",",":")).encode()+b"\n"

class HidDiagnosticTests(unittest.TestCase):
    def test_no_subscription_distinct_from_sdk_acceptance_and_neutral_does_not_prove_delivery(self):
        missing=hid_diagnostic(hid_raw(actions=1,neutrals=1,stage=5,interface_known=True),correlated=True)
        self.assertEqual(missing["sdk_calls"],0)
        accepted=hid_diagnostic(hid_raw(actions=1,neutrals=1,sdk_calls=1,sdk_accepted=1,
                                         stage=7,interface_known=True,notify_enabled=True),correlated=True)
        self.assertFalse(accepted["certified"])
        self.assertNotIn("delivered",accepted)
        self.assertEqual(set(accepted),HID_FIELDS)
        self.assertEqual(hid_diagnostic(hid_raw(actions=1,sdk_calls=1,stage=8,sdk_result=1,
                                                 interface_known=True,notify_enabled=True),correlated=True)["sdk_accepted"],0)

    def test_hid_read_only_correlation_and_never_consumed_as_action(self):
        for message,value in ((b"v2 hid\n",hid_raw()),(b"v2 info\n",hid_raw()),
                              (b"v2 hid\n",raw()),(b"v2 execute 123456789abc 87654321 01020304 1 00000001\n",hid_raw())):
            s=SerialFake();x=SerialBenchExchange(s,clock=s.clock,nonce=lambda:"00000001")
            s.on_write=lambda _,v=value:s.add(v)
            if message==b"v2 hid\n" and value==hid_raw():
                self.assertEqual(hid_diagnostic(x(message,1))["actions"],0)
            else:
                with self.assertRaises(BenchError):x(message,1)
            self.assertEqual(len(s.writes),1)

    def test_fabricated_report_fields_and_wrong_types_rejected(self):
        for change in ({"coords":[1,0]},{"delivered":True},{"interface_known":1},{"sdk_calls":1},
                       {"actions":1,"stage":7},{"actions":1,"stage":5,"notify_enabled":True},
                       {"actions":1,"stage":8,"sdk_calls":1,"interface_known":True,"notify_enabled":True}):
            with self.subTest(change=change):
                with self.assertRaises(BenchError):hid_diagnostic(hid_raw(**change),correlated=True)


class SubscriptionDiagnosticTests(unittest.TestCase):
    def test_read_only_peer_subscription_distinguishes_bond_and_actual_callback(self):
        from phoneflow.device.bench_ble_diag import subscription_diagnostic
        base={"v":2,"diagnostic":"subscription","query":"00000001","board":"123456789abc","boot":"87654321",
              "generation":1,"certified":False,"writes":0,"enables":0,"disables":0,"invalid":0,"link_generation":1,
              "callback_enabled":False,"sdk_valid":True,"sdk_enabled":False,"interface_known":True,"ready":False,"sdk_result":0}
        def encode(v):return json.dumps(v,separators=(",",":")).encode()+b"\n"
        s=SerialFake();x=SerialBenchExchange(s,clock=s.clock,nonce=lambda:"00000001")
        s.on_write=lambda _:s.add(encode(base))
        self.assertFalse(subscription_diagnostic(x(b"v2 sub\n",1))["ready"])
        self.assertEqual(s.writes,[b"v2 sub 00000001\n"])
        valid={**base,"writes":1,"enables":1,"callback_enabled":True,"sdk_enabled":True,"ready":True}
        self.assertTrue(subscription_diagnostic(encode(valid),correlated=True)["ready"])
        self.assertFalse(subscription_diagnostic(encode({**valid,"callback_enabled":False,"ready":False}),correlated=True)["ready"])
        for over in ({"callback_enabled":False},{"sdk_enabled":False},{"sdk_valid":False},{"link_generation":0},{"sdk_result":1},
                     {"writes":0},{"certified":True},{"address":"private"},{"interface_known":False},{"enables":True}):
            with self.assertRaises(BenchError):subscription_diagnostic(encode({**valid,**over}),correlated=True)
        for cmd in (b"v2 info\n",b"v2 execute 123456789abc 87654321 01020304 1 00000001\n"):
            s=SerialFake();x=SerialBenchExchange(s,clock=s.clock,nonce=lambda:"00000001")
            s.on_write=lambda _:s.add(encode(valid))
            with self.assertRaises(BenchError):x(cmd,1)
            self.assertEqual(len(s.writes),1)


class SdkDeltaTests(unittest.TestCase):
    def test_same_boot_zero_baseline_and_one_report_only(self):
        from phoneflow.device.bench_ble_diag import assess_sdk_delta
        base=dict(v=2,diagnostic="hid",board="123456789abc",boot="98765432",generation=1,certified=False,
                  actions=0,neutrals=0,sdk_calls=0,sdk_accepted=0,stage=0,sdk_result=0,interface_known=False,notify_enabled=False)
        after={**base,"actions":1,"neutrals":1,"sdk_calls":1,"sdk_accepted":1,"stage":7,"interface_known":True,"notify_enabled":True}
        def assess(a,b,attempted=True):return assess_sdk_delta(a,b,expected_board=base["board"],expected_boot=base["boot"],attempted=attempted)
        self.assertEqual(assess(base,after)["observation"],"sdk_accepted_once")
        self.assertFalse(assess(base,after)["delivery_verified"])
        self.assertFalse(assess(base,after)["execution_authorized"])
        self.assertEqual(assess(base,base)["observation"],"unavailable")
        self.assertEqual(assess(base,after,False)["observation"],"not_attempted")
        self.assertEqual(assess(after,base)["observation"],"unavailable")
        self.assertEqual(assess({**after,"actions":0xffffffff},after)["observation"],"unavailable")
        for bad in ({**after,"boot":"98765433"},{**after,"board":"123456789abd"},
                    {**after,"actions":2,"neutrals":2,"sdk_calls":2,"sdk_accepted":2},
                    {k:v for k,v in after.items() if k!="stage"},None):
            self.assertEqual(assess(base,bad)["observation"],"unavailable")
        blocked={**base,"actions":1,"neutrals":1,"stage":5,"interface_known":True}
        self.assertEqual(assess(base,blocked)["observation"],"report_blocked_before_sdk")
        rejected={**after,"stage":8,"sdk_result":1,"sdk_accepted":0}
        self.assertEqual(assess(base,rejected)["observation"],"sdk_rejected_once")


class SubscriptionSourceScopeTests(unittest.TestCase):
    def test_exact_pointer_characteristic_current_authenticated_peer_and_no_notification_override(self):
        from pathlib import Path
        source=(Path(__file__).resolve().parents[1]/"firmware/PhoneFlowButton/PhoneFlowBench.cpp").read_text()
        callback=source[source.index("static void captureInterface("):source.index("struct SubscriptionState")]
        for condition in ("event==ESP_GATTS_WRITE_EVT","linked.load()","!invalidated.load()",
                          "connection.load()==p->write.conn_id","gattIf.load()==iface",
                          "p->write.handle==ccc->getHandle()"):
            self.assertIn(condition,callback)
        self.assertIn("if(ccc&&p->write.handle==ccc->getHandle())",callback)
        self.assertIn("subscription.written(p->write.value,p->write.len,p->write.offset,p->write.is_prep)",callback)
        self.assertIn("memcmp(peer,v.bd_addr,6)==0",source)
        self.assertIn("server->getConnectedCount()==1",source)
        self.assertGreaterEqual(source.count("subscription.resetLink()"),2)
        self.assertNotIn("setNotifications(",source)
        self.assertIn("esp_ble_gatts_send_indicate((esp_gatt_if_t)iface,conn,input->getHandle(),sizeof data,data,false)",source)
