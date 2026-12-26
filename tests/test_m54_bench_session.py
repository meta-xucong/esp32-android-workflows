import io
import json
import types
import unittest
from contextlib import redirect_stdout, redirect_stderr
from unittest.mock import patch, MagicMock

from phoneflow.device.bench_handshake import BenchError
from phoneflow.device.bench_serial import DIAG_COUNTERS
from phoneflow.device.bench_visibility import (VisibilityGuard, VisibilitySample, LabTarget,
                                               PointerCounters, EvidenceSource)
from tools.bench_probe import run_neutral_session, main
from phoneflow.device.bench_ble_diag import COUNTERS


BOARD = "123456789abc"
BOOT = "12345678"
ZERO = "00000000"
OBS = "22334455"
EXEC = "33445566"
A1 = "77889911"
A2 = "77889922"
POINTER = "phoneflow-pointer-bench"


def info(session=ZERO, **changes):
    return {"v":2,"firmware":POINTER,"board":BOARD,"boot":BOOT,"session":session,
            "generation":1,"state":"idle","paired":True,"certified":False,**changes}


def diag(**changes):
    return {**dict.fromkeys(DIAG_COUNTERS,0),"v":2,"diagnostic":"button","board":BOARD,
            "boot":BOOT,"session":ZERO,"generation":1,"paired":True,"state":"idle",
            "reason":"attempt_ready","attempt":A1,"attempt_mode":"observe","attempt_state":"waiting",
            "certified":False,**changes}


class SessionFixture:
    def __init__(self):
        self.now = 0
        self.calls = []
        self.phases = []
        self.ready = []
        self.bad_guard = None
        self.guard_value = False
        self.guard_latency = {}
        self.lost_execute = False
        self.responses = [
            info(),
            diag(uptime=100,diag_q=1),
            diag(uptime=250,diag_q=2,stable_press=1,stable_release=1,raw_press=1,raw_release=1,
                 stable_ms=245,raw_ms=205,edges=2,session=OBS,reason="armed",state="armed",attempt_state="complete"),
            diag(uptime=5250,diag_q=3,stable_press=1,stable_release=1,raw_press=1,raw_release=1,
                 stable_ms=245,raw_ms=205,edges=2,session=OBS,reason="armed",state="rejected",attempt_state="complete"),
            diag(uptime=5300,diag_q=4,stable_press=1,stable_release=1,raw_press=1,raw_release=1,
                 stable_ms=245,raw_ms=205,edges=2,session=OBS,state="rejected",attempt=A2,attempt_mode="execute"),
            diag(uptime=5600,diag_q=5,stable_press=2,stable_release=2,raw_press=2,raw_release=2,
                 stable_ms=5560,raw_ms=5520,edges=4,session=EXEC,state="armed",reason="armed",
                 attempt=A2,attempt_mode="execute",attempt_state="complete"),
            info(EXEC,state="armed"),
        ]
        self.read_index = 0

    def clock(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds

    def guard(self, phase):
        self.phases.append(phase)
        self.now += self.guard_latency.get(phase,0)
        return self.guard_value if phase==self.bad_guard else True

    def op(self, msg):
        return msg.decode().split()[1]

    def exchange(self, msg, timeout):
        self.calls.append(msg)
        self.now += .01
        op=self.op(msg)
        command=msg.decode().split()
        if op == "execute" and self.lost_execute:
            raise TimeoutError
        if op in ("prepare","execute"):
            return json.dumps({"v":2,"board":BOARD,"boot":BOOT,"session":EXEC,"generation":1,
                "state":"prepared" if op=="prepare" else "dispatched","certified":False,"command":command[6]}).encode()
        response=self.responses[self.read_index]
        self.read_index+=1
        if isinstance(response,Exception):
            raise response
        return json.dumps(response).encode()

    def run(self, **kwargs):
        return run_neutral_session(self.exchange,expected_board=BOARD,authorized=True,guard=self.guard,
                                   clock=self.clock,sleep=self.sleep,ready=self.ready.append,**kwargs)

    def no_action(self):
        return not any(self.op(x) in ("prepare","execute") for x in self.calls)


class SameSerialSessionTests(unittest.TestCase):
    def test_normal_one_exchange_two_attempts_one_unknown_and_all_guard_points(self):
        f=SessionFixture()
        result=f.run()
        self.assertEqual(result, {"status":"unknown","certified":False,
                                  "observation_session":OBS,"execution_session":EXEC})
        self.assertEqual(f.ready,["observe","execute"])
        ops=[f.op(x) for x in f.calls]
        self.assertEqual(ops,["info","begin","diag","diag","begin","diag","info","prepare","execute"])
        self.assertEqual(f.calls[1],b"v2 begin observe\n")
        self.assertEqual(f.calls[4],b"v2 begin execute\n")
        self.assertEqual(f.calls[-1].decode().split()[4],EXEC)
        for phase in ("session-info-before","session-info-after","observe-begin-before","observe-begin-after",
                      "observe-ready","observe-ready-after","observe-poll-before","observe-poll-after",
                      "execute-begin-before","execute-begin-after","execute-ready","execute-ready-after",
                      "execute-poll-before","execute-poll-after","probe-info-before","probe-info-after","prepare","execute"):
            self.assertIn(phase,f.phases)
        self.assertEqual(f.phases[-2:],["prepare","execute"])

    def test_visibility_invalid_at_each_phase_aborts_without_action(self):
        for phase in ("session-info-before","session-info-after","observe-begin-before","observe-begin-after",
                      "observe-ready","observe-ready-after","observe-poll-before","observe-poll-after",
                      "execute-begin-before","execute-begin-after","execute-ready","execute-ready-after",
                      "execute-poll-before","execute-poll-after","probe-info-before","probe-info-after","prepare"):
            with self.subTest(phase=phase):
                f=SessionFixture()
                f.bad_guard=phase
                with self.assertRaises(BenchError):
                    f.run()
                self.assertTrue(f.no_action())
                self.assertEqual(f.phases[-1],phase)

    def test_guard_nonbool_and_missing_decline_before_io(self):
        f=SessionFixture()
        f.bad_guard="session-info-before"
        f.guard_value=1
        with self.assertRaises(BenchError):
            f.run()
        self.assertEqual(f.calls,[])
        with self.assertRaises(BenchError):
            run_neutral_session(f.exchange,expected_board=BOARD,authorized=True,guard=None,
                                clock=f.clock,sleep=f.sleep,ready=f.ready.append)
        self.assertEqual(f.calls,[])

    def test_guard_at_execute_lost_or_late_does_not_send_and_never_retry(self):
        f=SessionFixture()
        f.bad_guard="execute"
        with self.assertRaises(BenchError):
            f.run()
        self.assertEqual([f.op(x) for x in f.calls][-1],"prepare")
        self.assertEqual(f.phases[-1],"execute")
        f=SessionFixture()
        f.guard_latency["execute"]=.6
        self.assertEqual(f.run()["status"],"not_dispatched")
        self.assertEqual([f.op(x) for x in f.calls][-1],"prepare")

    def test_lost_execute_receipt_once_unknown(self):
        f=SessionFixture()
        f.lost_execute=True
        self.assertEqual(f.run()["status"],"unknown")
        self.assertEqual([f.op(x) for x in f.calls].count("execute"),1)

    def test_reject_early_observation_rejection_and_cancel(self):
        for changes in ({"uptime":2000},{"reason":"cancelled"},{"session":"deadbeef"},
                        {"paired":False},{"attempt":A2},{"boot":"deadbeef"},{"diag_q":2}):
            with self.subTest(changes=changes):
                f=SessionFixture()
                f.responses[3].update(changes)
                with self.assertRaises(BenchError):
                    f.run()
                self.assertTrue(f.no_action())
                self.assertEqual(f.ready,["observe"])

    def test_execute_requires_new_released_baseline_and_independent_press(self):
        for index,changes in ((4,{"attempt":A1}),(4,{"stable_release":0}),
                              (4,{"stable_press":2,"stable_release":2}),(4,{"raw_press":2}),
                              (4,{"reason":"attempt_refused"}),(4,{"session":EXEC}),
                              (5,{"session":OBS}),(5,{"session":ZERO}),
                              (5,{"stable_press":1}),(5,{"stable_release":1}),
                              (5,{"stable_press":3,"stable_release":3}),(5,{"raw_press":1}),
                              (5,{"state":"unknown"}),(5,{"paired":False}),
                              (5,{"state":"rejected"}),(5,{"uptime":10600}),
                              (5,{"stable_ms":245}),(5,{"attempt":A1}),
                              (6,{"session":OBS}),(6,{"state":"rejected"})):
            with self.subTest(index=index,changes=changes):
                f=SessionFixture()
                f.responses[index].update(changes)
                with self.assertRaises(BenchError):
                    f.run()
                self.assertTrue(f.no_action())

    def test_wait_timeout_and_read_only_resync_do_not_retry_begin(self):
        f=SessionFixture()
        f.responses[2]=TimeoutError()
        with self.assertRaises(BenchError):
            f.run(observation_timeout=.1)
        self.assertTrue(f.no_action())
        self.assertEqual(f.calls.count(b"v2 begin observe\n"),1)
        self.assertNotIn(b"v2 begin execute\n",f.calls)
        f=SessionFixture()
        f.responses.insert(2,TimeoutError())
        self.assertEqual(f.run()["status"],"unknown")
        self.assertEqual(f.calls.count(b"v2 begin observe\n"),1)
        self.assertEqual(f.calls.count(b"v2 begin execute\n"),1)
        self.assertIn("observe-poll-timeout",f.phases)

    def test_readiness_never_notified_after_timeout_or_invalid_initial(self):
        f=SessionFixture()
        f.guard_latency["observe-ready"]=1
        with self.assertRaises(BenchError):
            f.run(observation_timeout=.5)
        self.assertEqual(f.ready,[])
        for changes in ({"firmware":"phoneflow-hid-bench"},{"state":"unknown"},{"paired":False},
                        {"board":"111111111111"},{"boot":ZERO},{"generation":True}):
            with self.subTest(changes=changes):
                f=SessionFixture()
                f.responses[0].update(changes)
                with self.assertRaises(BenchError):
                    f.run()
                self.assertEqual(f.calls,[b"v2 info\n"])
                self.assertEqual(f.ready,[])

    def test_visibility_callback_exception_and_guard_clock_reversal_fail_closed(self):
        f=SessionFixture()
        def broken_guard(phase):
            if phase=="observe-ready":
                raise RuntimeError("private witness message")
            return f.guard(phase)
        with self.assertRaisesRegex(BenchError,"^neutral page visibility unavailable$"):
            run_neutral_session(f.exchange,expected_board=BOARD,authorized=True,guard=broken_guard,
                                clock=f.clock,sleep=f.sleep,ready=f.ready.append)
        self.assertTrue(f.no_action())
        self.assertEqual(f.ready,[])
        f=SessionFixture()
        f.guard_latency["execute-ready-after"]=-2
        with self.assertRaisesRegex(BenchError,"invalid neutral-session clock"):
            f.run()
        self.assertTrue(f.no_action())

    def test_real_visibility_contract_with_mock_evidence_and_intervening_change(self):
        for changed in (False,True):
            with self.subTest(changed=changed):
                f=SessionFixture()
                target=LabTarget("fixture-phone","http://127.0.0.1:8769/pointer","1"*32)
                sequence=0
                def observer():
                    nonlocal sequence
                    f.now+=.001
                    sequence+=1
                    # Native-labeled fixture tests the predicate only; no
                    # actual observer is installed and no live I/O is used.
                    return VisibilitySample(
                        source=EvidenceSource.NATIVE_OBSERVER,device_id=target.device_id,
                        page_url=target.page_url,page_nonce=target.page_nonce,
                        sequence=sequence,observed_at=f.now,visibility_epoch=int(changed and f.ready==["observe","execute"]),
                        continuity_verified=True,device_verified=True,page_verified=True,
                        awake=True,display_on=True,secure_keyguard=False,unlocked=True,
                        foreground=True,visible=True,counters=PointerCounters(0,0,0,0,0))
                visibility=VisibilityGuard(target,observe=observer,clock=f.clock)
                def call():
                    return run_neutral_session(f.exchange,expected_board=BOARD,authorized=True,guard=visibility,
                                               clock=f.clock,sleep=f.sleep,ready=f.ready.append)
                if changed:
                    with self.assertRaises(BenchError):
                        call()
                    self.assertTrue(visibility.blocked)
                    self.assertTrue(f.no_action())
                else:
                    self.assertEqual(call()["status"],"unknown")
                    self.assertFalse(visibility.blocked)

    def test_read_only_begin_timeout_never_reissued(self):
        f=SessionFixture()
        f.responses[4]=TimeoutError()
        with self.assertRaises(TimeoutError):
            f.run()
        self.assertEqual(f.calls.count(b"v2 begin execute\n"),1)
        self.assertEqual(f.ready,["observe"])
        self.assertTrue(f.no_action())



class BenchCliGatesTests(unittest.TestCase):
    def manual_args(self, profile="pointer"):
        return ["bench_probe","--port","COM4","--profile",profile,"--board",BOARD,
                "--confirm-isolated-test-page","--observed-boot",BOOT,"--observed-session",OBS]

    def test_pointer_legacy_execute_refused_before_pyserial_import(self):
        stderr=io.StringIO()
        with patch("sys.argv",self.manual_args()), patch.dict("sys.modules",{"serial":None}), redirect_stderr(stderr):
            with self.assertRaises(SystemExit) as ctx:
                main()
        self.assertEqual(ctx.exception.code,2)
        self.assertIn("pointer execution disabled: trusted neutral-page observer not available",stderr.getvalue())

    def test_legacy_keyboard_valid_args_still_reach_serial_factory(self):
        # Parsing remains compatible with the earlier unrelated B keyboard lab,
        # but we abort before constructing its mock connection.
        fake=types.SimpleNamespace(Serial=MagicMock(side_effect=RuntimeError("mock serial factory")))
        with patch("sys.argv",self.manual_args("keyboard")),patch.dict("sys.modules",{"serial":fake}):
            with self.assertRaisesRegex(RuntimeError,"mock serial factory"):
                main()
        fake.Serial.assert_called_once()

    def run_read_only(self, mode, result, *, bad_identity=False):
        connection=MagicMock(is_open=True)
        serial=types.SimpleNamespace(Serial=MagicMock(return_value=connection))
        messages=[]
        def exchange(msg,timeout):
            messages.append(msg)
            if msg==b"v2 info\n":
                return json.dumps(info()).encode()
            return json.dumps(result).encode()
        stdout=io.StringIO()
        with patch("sys.argv",["bench_probe","--port","COM4","--profile","pointer",mode]), \
                patch.dict("sys.modules",{"serial":serial}), \
                patch("tools.bench_probe.SerialBenchExchange",return_value=exchange) as ctor,redirect_stdout(stdout):
            if bad_identity:
                with self.assertRaises(BenchError):
                    main()
            else:
                main()
        self.assertTrue(connection.open.called)
        self.assertTrue(connection.close.called)
        self.assertEqual(ctor.call_args.kwargs["expected_firmware"],POINTER)
        return messages,stdout.getvalue()

    def test_pointer_read_only_inspect_and_diagnose_paths_still_available(self):
        messages,output=self.run_read_only("--inspect",None)
        self.assertEqual(messages,[b"v2 info\n"])
        self.assertEqual(json.loads(output)["firmware"],POINTER)
        messages,output=self.run_read_only("--diagnose-button",diag())
        self.assertEqual(messages,[b"v2 info\n",b"v2 diag\n"])
        self.assertEqual(json.loads(output)["diagnostic"],"button")

    def test_pointer_read_only_anonymous_ble_diagnostics(self):
        ble={"v":2,"diagnostic":"ble","board":BOARD,"boot":BOOT,"generation":1,"certified":False,
             **dict.fromkeys(COUNTERS,0),"connect_reason":0,"enc_result":0,"auth_mode":0,
             "auth_error":0,"auth_outcome":0,"disconnect_reason":0}
        messages,output=self.run_read_only("--diagnose-ble",ble)
        self.assertEqual(messages,[b"v2 info\n",b"v2 ble\n"])
        self.assertEqual(json.loads(output),ble)
        for corrupted in (ble|{"boot":"deadbeef"},ble|{"address":"private"},ble|{"certified":True}):
            with self.subTest(corrupted=corrupted.keys()):
                messages,output=self.run_read_only("--diagnose-ble",corrupted,bad_identity=True)
                self.assertEqual(messages,[b"v2 info\n",b"v2 ble\n"])
                self.assertFalse(output)

    def test_pointer_read_only_anonymous_hid_diagnostics(self):
        hid={"v":2,"diagnostic":"hid","board":BOARD,"boot":BOOT,"generation":1,"certified":False,
             "actions":1,"neutrals":1,"sdk_calls":1,"sdk_accepted":1,"stage":7,"sdk_result":0,
             "interface_known":True,"notify_enabled":True}
        messages,output=self.run_read_only("--diagnose-hid",hid)
        self.assertEqual(messages,[b"v2 info\n",b"v2 hid\n"])
        self.assertEqual(json.loads(output),hid)
        for corrupted in (hid|{"boot":"deadbeef"},hid|{"delivered":True}):
            messages,output=self.run_read_only("--diagnose-hid",corrupted,bad_identity=True)
            self.assertEqual(messages,[b"v2 info\n",b"v2 hid\n"])
            self.assertFalse(output)


if __name__=="__main__":
    unittest.main()
