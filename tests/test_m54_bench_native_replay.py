import dataclasses
import unittest
from phoneflow.device.bench_native_replay import (NativeLabTarget,NativeReplayFrame,NativeReplayGate,parse_native_row,FIELDS,PACKAGE,APK_SHA256,CERT_SHA256)
from phoneflow.device.bench_visibility import VisibilityError
from phoneflow.device.bench_handshake import BenchError
from tools.bench_probe import preview_native_observation,run_neutral_session
from test_m54_bench_session import SessionFixture,BOARD

NONCE='1'*32
TARGET=NativeLabTarget('synthetic-device','synthetic-transport',NONCE)
def row(seq=1,epoch=6,**changes):
    v=dict(version=1,source_kind='native_lab_prototype',instance_nonce=NONCE,sequence=seq,native_elapsed_ns=seq*360_000_000,
        epoch=epoch,callbacks_registered=1,continuity_verified=0,awake=1,display_on=1,secure=0,unlocked=1,
        foreground=1,visible=1,mouse_moves=0,mouse_buttons=0,touch_pen=0,unclassified=0,positive_x=0,zero=1);v.update(changes)
    return 'Row: 0 '+', '.join(f'{k}={v[k]}' for k in FIELDS)
def frame(seq=1,started=None,**kw):
    at=(seq-1)*.36 if started is None else started
    v=dict(device_before=TARGET.device_id,device_after=TARGET.device_id,transport_epoch=TARGET.transport_epoch,package=PACKAGE,apk_sha256=APK_SHA256,cert_sha256=CERT_SHA256,started_at=at,finished_at=at+.35,row=row(seq));v.update(kw)
    return NativeReplayFrame(**v)

class NativeReplayTest(unittest.TestCase):
    def test_finite_real_shape_not_authorization(self):
        gate=NativeReplayGate(TARGET)
        for i in range(1,13):
            f=frame(i);result=gate.inspect(f,now=f.finished_at);self.assertEqual(result.sequence,i);self.assertFalse(result.continuity_verified);self.assertFalse(result.execution_authorized)
        self.assertEqual(preview_native_observation(TARGET,tuple(frame(i) for i in range(1,13))),dict(status='observed_finite',observations=12,continuity_verified=False,execution_authorized=False))
    def test_schema_malformed_and_wrong_continuity(self):
        for r in ('No result found.',row()+'\n'+row(),row().replace('version=1','version=01'),row().replace('sequence=1','sequence=0'),row().replace('zero=1','zero=2'),row(continuity_verified=1),row(mouse_moves=1),row(instance_nonce='0'*32),row().replace('sequence=1, ','unknown=1, '),row().replace('epoch=6','epoch=9223372036854775808')):
            with self.subTest(r=r),self.assertRaises(VisibilityError):parse_native_row(r)
    def test_binding_latch_cancel_and_not_native_page(self):
        for changes in (dict(device_before='other'),dict(device_after='other'),dict(transport_epoch='new'),dict(package='other'),dict(apk_sha256='f'*64),dict(cert_sha256='f'*64),dict(row=row(instance_nonce='2'*32)),dict(row=row(callbacks_registered=0)),dict(row=row(secure=1)),dict(row=row(awake=0)),dict(row=row(display_on=0)),dict(row=row(unlocked=0)),dict(row=row(foreground=0)),dict(row=row(visible=0)),dict(row=row(unclassified=1,zero=0))):
            with self.subTest(changes=changes):
                gate=NativeReplayGate(TARGET); f=frame(**changes)
                with self.assertRaises(VisibilityError):gate.inspect(f,now=f.finished_at)
                self.assertTrue(gate.blocked)
                with self.assertRaises(VisibilityError):gate.inspect(frame(),now=.35)
    def test_host_native_gap_and_epoch_replay(self):
        for bad in (frame(2,started=3),frame(1,started=.36),frame(3),frame(2,started=.2),frame(2,row=row(2,epoch=8)),frame(2,row=row(2,native_elapsed_ns=1)),frame(2,row=row(2,native_elapsed_ns=4_000_000_000)),frame(2,finished_at=2)):
            gate=NativeReplayGate(TARGET);gate.inspect(frame(),now=.35)
            with self.subTest(bad=bad),self.assertRaises(VisibilityError):gate.inspect(bad,now=bad.finished_at)
            self.assertTrue(gate.blocked)
    def test_no_direct_controller_authority(self):
        f=SessionFixture();gate=NativeReplayGate(TARGET)
        with self.assertRaises(BenchError):run_neutral_session(f.exchange,expected_board=BOARD,authorized=True,guard=gate,clock=f.clock,sleep=f.sleep,ready=f.ready.append)
        self.assertFalse(f.calls);self.assertTrue(gate.blocked)
    def test_native_replay_drives_simulated_controller_only(self):
        # This hook belongs only to the test fixture; production gate is NOT callable.
        for bad_phase in (None,'observe-poll-before','execute-ready','prepare','execute'):
            f=SessionFixture();gate=NativeReplayGate(TARGET);seq=0
            def simulation_only(phase):
                nonlocal seq
                seq+=1;at=f.now;f.now+=.36
                fr=frame(seq,started=at,finished_at=f.now,row=row(seq,foreground=0 if phase==bad_phase else 1,visible=0 if phase==bad_phase else 1))
                gate.inspect(fr,now=f.now);return True
            if bad_phase:
                with self.assertRaises(BenchError):run_neutral_session(f.exchange,expected_board=BOARD,authorized=True,guard=simulation_only,clock=f.clock,sleep=f.sleep,ready=f.ready.append)
                self.assertNotIn('execute',[f.op(x) for x in f.calls]);self.assertTrue(gate.blocked)
            else:
                result=run_neutral_session(f.exchange,expected_board=BOARD,authorized=True,guard=simulation_only,clock=f.clock,sleep=f.sleep,ready=f.ready.append)
                self.assertIn(result['status'],('unknown','not_dispatched'));self.assertFalse(result['certified']);self.assertLessEqual([f.op(x) for x in f.calls].count('execute'),1)
    def test_preview_failure_never_authorized(self):
        r=preview_native_observation(TARGET,(frame(),frame(2,row=row(2,epoch=8))))
        self.assertEqual(r,dict(status='blocked',observations=1,continuity_verified=False,execution_authorized=False))
        with self.assertRaises(BenchError):preview_native_observation(TARGET,[])
        class Foreign:
            @property
            def finished_at(self):raise AssertionError("foreign property must not execute")
        self.assertEqual(preview_native_observation(TARGET,(Foreign(),))["status"],"blocked")
        with self.assertRaises(VisibilityError):NativeLabTarget('phone','route',NONCE,apk_sha256='f'*64)

if __name__=='__main__':unittest.main()
