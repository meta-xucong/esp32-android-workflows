from collections import deque
import json
import unittest

from phoneflow.device.bench_handshake import BenchError, Identity, probe
from phoneflow.device.bench_serial import SerialBenchExchange

INFO={"v":2,"firmware":"phoneflow-hid-bench","board":"123456789abc","boot":"87654321","session":"01020304","generation":1,"paired":True,"state":"armed","certified":False}
def info(query, **kwargs):
    return json.dumps({**INFO,"query":query,**kwargs}).encode()+b"\n"
def receipt(command, state="prepared"):
    return json.dumps({k:v for k,v in INFO.items() if k not in ("firmware","paired","state")} | {"command":command,"state":state}).encode()+b"\n"

class SerialFake:
    def __init__(self):
        self.queue=deque();self.now=0;self.writes=[];self.on_write=lambda frame:None
    def clock(self):return self.now
    def write(self, data):
        self.writes.append(data);self.on_write(data);return len(data)
    def add(self, data):self.queue.extend(bytes([v]) for v in data)
    def read(self, count):
        self.now+=.0001 if self.queue else .05
        return self.queue.popleft() if self.queue else b""

class SerialBoundaryTests(unittest.TestCase):
    def setUp(self):
        self.s=SerialFake();self.tokens=iter(["00000001","00000002","00000003","00000004"])
        self.logs=[];self.x=SerialBenchExchange(self.s, clock=self.s.clock, nonce=lambda:next(self.tokens), diagnostic=self.logs.append)
    def test_empty_and_corrupt_read_frames_then_correlated_state(self):
        self.s.on_write=lambda _:self.s.add(b"\n\xffpartial garbage\n"+info("00000001"))
        self.assertEqual(json.loads(self.x(b"v2 info\n",1)),INFO)
        self.assertEqual(self.s.writes,[b"v2 info 00000001\n"])
        self.assertEqual(len(self.logs),2)
    def test_timeout_retains_partial_and_late_query_cannot_authorize_new_query(self):
        old=info("00000001")
        self.s.on_write=lambda _: self.s.add(old[:30])
        with self.assertRaises(TimeoutError):self.x(b"v2 info\n",.1)
        self.s.on_write=lambda _:self.s.add(old[30:]+info("00000002",state="rejected"))
        self.assertEqual(json.loads(self.x(b"v2 info\n",1))["state"],"rejected")
        self.assertIn("late info frame ignored",self.logs)
    def test_unknown_query_or_stale_unrelated_receipt_rejected(self):
        self.s.on_write=lambda _:self.s.add(info("00000099"))
        with self.assertRaises(BenchError):self.x(b"v2 info\n",1)
        self.s.on_write=lambda _:self.s.add(receipt("00000001"))
        with self.assertRaises(BenchError):self.x(b"v2 info\n",1)
    def test_oversized_line_never_becomes_receipt(self):
        self.s.on_write=lambda _:self.s.add(b"x"*600+info("00000001")+info("00000001",state="idle"))
        self.assertEqual(json.loads(self.x(b"v2 info\n",1))["state"],"idle")
    def test_command_corruption_fails_closed_without_retry(self):
        self.s.on_write=lambda _:self.s.add(b"\n"+receipt("00000001"))
        with self.assertRaises(BenchError):self.x(b"v2 execute 123456789abc 87654321 01020304 1 00000001\n",1)
        self.assertEqual(len(self.s.writes),1)
    def test_action_boot_diagnostic_fails_closed(self):
        diagnostic={"v":2,"diagnostic":"boot_stage","stage":"serial_ready","certified":False}
        self.s.on_write=lambda _:self.s.add(json.dumps(diagnostic).encode()+b"\n")
        with self.assertRaises(BenchError):self.x(b"v2 prepare 123456789abc 87654321 01020304 1 00000001 600\n",1)
        self.assertEqual(len(self.s.writes),1)
    def test_rearm_identity_change_does_not_prepare(self):
        old=Identity.from_info(INFO)
        self.s.on_write=lambda _:self.s.add(info("00000001",session="aabbccdd"))
        with self.assertRaises(BenchError):probe(self.x,expected_board=INFO["board"],authorized=True,clock=self.s.clock,deadline=4,expected_identity=old)
        self.assertEqual(self.s.writes,[b"v2 info 00000001\n"])
