import json
import unittest
from unittest.mock import patch
from test_m54_bench_serial import SerialFake

from phoneflow.device.bench_handshake import BenchError
from phoneflow.device.bench_serial import DIAG_COUNTERS, button_diagnostic, SerialBenchExchange
from tools.bench_probe import observe_button, main

def sample(**changes):
    return {**dict.fromkeys(DIAG_COUNTERS,0),"v":2,"diagnostic":"button","board":"123456789abc",
            "boot":"11223344","session":"00000000","generation":1,"paired":True,"state":"idle",
            "reason":"attempt_ready","attempt":"12345678","attempt_mode":"observe","attempt_state":"waiting","certified":False,**changes}

class ButtonDiagnosticTests(unittest.TestCase):
    def test_schema_strict_and_firmware_frame_fits(self):
        maximum=sample(**dict.fromkeys(DIAG_COUNTERS,0xffffffff),query="12345678",reason="attempt_refused",state="unavailable",attempt_state="complete",attempt_mode="execute")
        compact=json.dumps(maximum,separators=(",",":")).encode()+b"\n"
        self.assertLessEqual(len(compact),512)
        self.assertEqual(button_diagnostic(compact,correlated=True),maximum)
        for bad in ({"edges":True},{"stable_ms":-1},{"reason":"other"},{"session":"foo"},{"certified":True},{"query":"00000000"}):
            with self.assertRaises(BenchError):button_diagnostic(json.dumps(maximum|bad).encode(),correlated=True)

    def test_unsubscribed_board_refuses_before_ready_without_input(self):
        denied=sample(query="00000001",reason="subscription_missing",attempt_state="idle",attempt="00000000")
        raw=json.dumps(denied,separators=(",",":")).encode()+b"\n"
        serial=SerialFake();exchange=SerialBenchExchange(serial,clock=serial.clock,nonce=lambda:"00000001")
        serial.on_write=lambda _:serial.add(raw)
        with self.assertRaisesRegex(BenchError,"no physical press needed"):
            exchange(b"v2 begin observe\n",1)
        self.assertEqual(serial.writes,[b"v2 begin 00000001 observe\n"])

    def test_observation_only_and_waits_for_expiration(self):
        a=sample(uptime=1,diag_q=1)
        b=sample(uptime=20,diag_q=2,edges=2,raw_press=1,raw_release=1,stable_press=1,stable_release=1,session="01020304",state="armed",reason="armed",attempt_state="complete")
        c=b|{"uptime":5010,"diag_q":3,"state":"rejected"}
        answers=iter([a,b,c]);calls=[];clock=[0]
        def exchange(msg,timeout):
            calls.append(msg);return json.dumps(next(answers)).encode()
        def sleep(t):clock[0]+=t
        result=observe_button(exchange,clock=lambda:clock[0],sleep=sleep)
        self.assertEqual(result["status"],"observed")
        self.assertEqual(calls,[b"v2 begin observe\n",b"v2 diag\n",b"v2 diag\n"])
        self.assertEqual(result["final"]["state"],"rejected")
        self.assertIs(result["grant_observed"],True)

    def test_isr_edges_alone_never_count_as_observed(self):
        calls=[];clock=[0];n=[0]
        def exchange(msg,timeout):
            calls.append(msg);n[0]+=1
            return json.dumps(sample(diag_q=n[0],uptime=n[0],edges=n[0])).encode()
        def sleep(t):clock[0]+=t
        result=observe_button(exchange,clock=lambda:clock[0],sleep=sleep,timeout=.3)
        self.assertEqual(result["status"],"not_observed")
        self.assertEqual(calls[0],b"v2 begin observe\n")
        self.assertTrue(all(m==b"v2 diag\n" for m in calls[1:]))
        self.assertGreater(result["final"]["edges"],result["initial"]["edges"])

    def test_observe_stops_on_restart(self):
        answers=iter([sample(diag_q=1),sample(boot="99999999",diag_q=2)])
        with self.assertRaises(BenchError):observe_button(lambda *args:json.dumps(next(answers)).encode(),clock=lambda:0,sleep=lambda t:None)

    def test_diagnostic_query_correlated_and_not_an_action_receipt(self):
        s=SerialFake();x=SerialBenchExchange(s,clock=s.clock,nonce=lambda:"12345678")
        s.on_write=lambda _:s.add(json.dumps(sample(query="12345678"),separators=(",",":")).encode()+b"\n")
        self.assertEqual(button_diagnostic(x(b"v2 diag\n",1)),sample())
        self.assertEqual(s.writes,[b"v2 diag 12345678\n"])

    def test_action_cli_requires_prior_observation_identity_before_serial_open(self):
        with patch("sys.argv",["bench_probe","--port","COM4","--board","123456789abc","--confirm-isolated-test-page"]):
            with self.assertRaises(SystemExit):main()

    def test_refused_begin_does_not_notify_operator_or_execute(self):
        s=SerialFake();x=SerialBenchExchange(s,clock=s.clock,nonce=lambda:"12345678")
        s.on_write=lambda _:s.add(json.dumps(sample(query="12345678",attempt="00000000",attempt_mode="none",attempt_state="idle",reason="attempt_refused"),separators=(",",":")).encode()+b"\n")
        ready=[]
        with self.assertRaises(BenchError):observe_button(x,clock=s.clock,sleep=lambda t:None,ready=lambda:ready.append(1))
        self.assertEqual(ready,[])
        self.assertEqual(s.writes,[b"v2 begin 12345678 observe\n"])
