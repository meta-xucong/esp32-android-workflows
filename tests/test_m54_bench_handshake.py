import json
import unittest

from phoneflow.device.bench_handshake import BenchError, probe


class BenchTest(unittest.TestCase):
    def setUp(self):
        self.t = 0
        self.calls = []
        self.info = {"v":2,"firmware":"phoneflow-hid-bench","board":"123456789abc","boot":"87654321","session":"01020304","generation":1,"paired":True,"state":"armed","certified":False}
        self.receipt = {"v":2,"board":self.info["board"],"boot":self.info["boot"],"session":self.info["session"],"generation":1,"certified":False}
        self.late = False
        self.lost = False

    def exchange(self, message, timeout):
        self.calls.append(message)
        op = message.decode().split()[1]
        if op == "info":
            return json.dumps(self.info).encode()
        if op == "prepare" and self.late:
            self.t = 1.5
        if op == "execute" and self.lost:
            raise TimeoutError
        state = "prepared" if op == "prepare" else "dispatched"
        return json.dumps({**self.receipt,"state":state,"command":message.decode().split()[6]}).encode()

    def run_probe(self, auth=True):
        return probe(self.exchange, expected_board=self.info["board"], authorized=auth, clock=lambda:self.t, deadline=2)

    def test_fixed_probe_lost_receipt_never_repeats(self):
        self.lost=True
        self.assertEqual(self.run_probe(), "unknown")
        self.assertEqual(len(self.calls),3)
        self.assertEqual(self.calls[-1].decode().split()[1],"execute")

    def test_late_ack_no_execute(self):
        self.late=True
        self.assertEqual(self.run_probe(), "not_dispatched")
        self.assertEqual(len(self.calls),2)

    def test_anonymous_late_arm_trace(self):
        self.late=True;trace=[]
        self.assertEqual(probe(self.exchange,expected_board=self.info["board"],authorized=True,clock=lambda:self.t,deadline=2,trace=trace),"not_dispatched")
        self.assertEqual(trace[-1]["stage"],"not_dispatched_arm_budget")
        self.assertEqual(trace[-1]["arm_remaining_ms"],500)
        self.assertNotIn(self.info["board"],json.dumps(trace))
    def test_measured_and_slow_prepare_window_traces(self):
        for latency,expected in ((.328,"unknown"),(.51,"not_dispatched")):
            self.t=0;self.calls=[];trace=[]
            def guard(phase):
                if phase=="execute":self.t+=latency
                return True
            result=probe(self.exchange,expected_board=self.info["board"],authorized=True,clock=lambda:self.t,deadline=2,trace=trace,guard=guard)
            self.assertEqual(result,expected)
            self.assertEqual(len(self.calls),3 if expected=="unknown" else 2)
            self.assertEqual(trace[-1]["stage"],"execute_receipt_dispatched" if expected=="unknown" else "not_dispatched_prepared_window")
    def test_explicit_physical_consent(self):
        with self.assertRaises(BenchError):
            self.run_probe(False)
        self.assertEqual(self.calls,[])
        self.info["state"]="idle"
        with self.assertRaises(BenchError):
            self.run_probe()
        self.assertEqual(len(self.calls),1)

    def test_even_response_dispatched_is_not_phone_success(self):
        self.assertEqual(self.run_probe(),"unknown")

    def test_mismatched_response_never_execute(self):
        self.receipt["boot"]="deadbeef"
        with self.assertRaises(BenchError):
            self.run_probe()
        self.assertEqual(len(self.calls),2)
