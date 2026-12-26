import json
import unittest
from pathlib import Path

from phoneflow.device.bench_handshake import BENCH_PROFILES, BenchError, probe
from phoneflow.device.bench_serial import SerialBenchExchange
from test_m54_bench_serial import SerialFake, INFO, info, receipt

class PointerProfileTests(unittest.TestCase):
    def test_explicit_pointer_profile_only_accepts_pointer_info(self):
        s=SerialFake()
        x=SerialBenchExchange(s,clock=s.clock,nonce=lambda:"00000001",expected_firmware=BENCH_PROFILES["pointer"])
        s.on_write=lambda _:s.add(info("00000001",firmware=BENCH_PROFILES["pointer"]))
        self.assertEqual(json.loads(x(b"v2 info\n",1))["firmware"],BENCH_PROFILES["pointer"])
        s=SerialFake()
        x=SerialBenchExchange(s,clock=s.clock,nonce=lambda:"00000001",expected_firmware=BENCH_PROFILES["pointer"])
        s.on_write=lambda _:s.add(info("00000001"))
        with self.assertRaisesRegex(BenchError,"wrong fixed bench profile"):x(b"v2 info\n",1)
        self.assertEqual(s.writes,[b"v2 info 00000001\n"])

    def test_keyboard_default_refuses_pointer_probe_before_prepare(self):
        calls=[]
        def exchange(message,timeout):
            calls.append(message);return json.dumps(INFO|{"firmware":BENCH_PROFILES["pointer"]}).encode()
        with self.assertRaises(BenchError):probe(exchange,expected_board=INFO["board"],authorized=True,clock=lambda:0,deadline=2)
        self.assertEqual(calls,[b"v2 info\n"])

    def test_pointer_probe_keeps_unknown_after_one_execute(self):
        calls=[]
        def exchange(message,timeout):
            calls.append(message)
            if message==b"v2 info\n":return json.dumps(INFO|{"firmware":BENCH_PROFILES["pointer"]}).encode()
            command=message.decode().split()[6]
            if b"execute" in message:raise TimeoutError
            return receipt(command)
        result=probe(exchange,expected_board=INFO["board"],authorized=True,clock=lambda:0,deadline=2,expected_firmware=BENCH_PROFILES["pointer"])
        self.assertEqual(result,"unknown")
        self.assertEqual(len([v for v in calls if b"execute" in v]),1)

    def test_no_production_routes_or_arbitrary_pointer_wire_payload(self):
        root=Path(__file__).resolve().parents[1]
        code=(root/"firmware/PhoneFlowButton/PhoneFlowBench.cpp").read_text()
        self.assertIn("pointerFixedReport(data)",code)
        self.assertIn("POINTER_MOVE[0],POINTER_MOVE[1],POINTER_MOVE[2]",code)
        source=(root/"firmware/platformio.ini").read_text()
        self.assertIn("esp32s3_pointer_bench_n16r8",source)
        self.assertIn("build_src_filter = +<*> -<PhoneFlowBench.cpp>",source)
