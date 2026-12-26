import types
import json
import unittest
from unittest.mock import patch
from phoneflow.device.bench_native_vivo import NativeVivoReader,NativeVivoFiniteWitness,APK_SHA256,MODEL,URI,CATEGORY_URI
from phoneflow.device.bench_native_replay import FIELDS,DIAGNOSTIC_APK_SHA256,DIAGNOSTIC_CERT_SHA256,NativeLabTarget
from phoneflow.device.bench_native_categories import FIELDS as CATEGORY_FIELDS
from phoneflow.device.bench_visibility import VisibilityError
from phoneflow.device.bench_handshake import BenchError
from tools.bench_probe import run_native_vivo_once
from tools.bench_native_preflight import preflight
from test_m54_bench_session import SessionFixture,BOARD,BOOT

ID='abcdef0123456789';NONCE='1'*32;PATH='/data/app/org.phoneflow.benchneutral-aabbcc==/base.apk'
class ReaderFixture:
    def __init__(self,board):self.board=board;self.seq=0;self.calls=[];self.bad=None;self.post=None;self.category_bad=False
    def runner(self,args,**kw):
        self.calls.append(tuple(args));self.board.now+=.36
        if args[1:3]!=['-t','23']:raise AssertionError('unbound transport')
        tail=args[3:]
        if tail==['shell','getprop','ro.serialno']:out=ID
        elif tail==['shell','getprop','ro.product.model']:out=MODEL
        elif tail==['shell','getprop','ro.build.version.sdk']:out='29'
        elif tail==['shell','pm','path','org.phoneflow.benchneutral']:out='package:'+PATH
        elif tail==['exec-out','cat',PATH]:return types.SimpleNamespace(stdout=b'fixture-apk',stderr=b'',returncode=0)
        elif tail==['shell','getprop ro.serialno; content query --uri '+CATEGORY_URI+'; getprop ro.serialno']:
            values=dict(version=1,source_kind='native_lab_categories',instance_nonce=NONCE,
                native_elapsed_ns=int(self.board.now*1e9),epoch=8,unclassified=1,
                hover_enter=1,hover_exit=0,scroll=0,key=0,other_mouse=0,other_source=0,
                mouse_source_changes=0,consistent=1)
            row='Row: 0 '+', '.join(f'{k}={values[k]}' for k in CATEGORY_FIELDS)
            out='\n'.join((ID,row,'bad' if self.category_bad else ID))
        else:
            assert tail==['shell','getprop ro.serialno; content query --uri '+URI+'; getprop ro.serialno']
            self.seq+=1
            values=dict(version=1,source_kind='native_lab_prototype',instance_nonce=NONCE,sequence=self.seq,
                native_elapsed_ns=int(self.board.now*1e9),epoch=6,callbacks_registered=1,continuity_verified=0,
                awake=1,display_on=1,secure=0,unlocked=1,foreground=1,visible=1,mouse_moves=0,mouse_buttons=0,touch_pen=0,unclassified=0,positive_x=0,zero=1)
            if self.bad:self.bad(values,self.seq)
            if self.post and any(self.board.op(x)=='execute' for x in self.board.calls):values.update(self.post)
            row='Row: 0 '+', '.join(f'{k}={values[k]}' for k in FIELDS)
            out='\n'.join((ID,row,ID))
        return types.SimpleNamespace(stdout=(out+'\n').encode(),stderr=b'',returncode=0)
    def reader(self,diagnostic_candidate=False):return NativeVivoReader('fixture-adb.exe',23,ID,NONCE,runner=self.runner,clock=self.board.clock,diagnostic_candidate=diagnostic_candidate)
    def run(self,diagnostic_candidate=False,collect_sdk=False,exchange=None):
        r=self.reader(diagnostic_candidate)
        with patch('phoneflow.device.bench_native_vivo.hashlib.sha256') as digest:
            digest.return_value.hexdigest.return_value=DIAGNOSTIC_APK_SHA256 if diagnostic_candidate else APK_SHA256
            return run_native_vivo_once(exchange or self.board.exchange,reader=r,expected_board=BOARD,authorized=True,
                clock=self.board.clock,sleep=self.board.sleep,ready=self.board.ready.append,collect_sdk=collect_sdk)

class NativeLiveTests(unittest.TestCase):
    def test_sdk_accepted_observation_does_not_convert_unknown_or_missing_native(self):
        b=SessionFixture();f=ReaderFixture(b);b.lost_execute=True
        base=dict(v=2,diagnostic="hid",board=BOARD,boot=BOOT,generation=1,certified=False,
                  actions=0,neutrals=0,sdk_calls=0,sdk_accepted=0,stage=0,sdk_result=0,interface_known=False,notify_enabled=False)
        after={**base,"actions":1,"neutrals":1,"sdk_calls":1,"sdk_accepted":1,"stage":7,"interface_known":True,"notify_enabled":True}
        snapshots=iter([base,after])
        def exchange(message,timeout):
            if message==b"v2 hid\n":
                b.calls.append(message)
                return json.dumps(next(snapshots)).encode()
            return b.exchange(message,timeout)
        result=f.run(True,collect_sdk=True,exchange=exchange)
        self.assertEqual(result["board_sdk_evidence"]["observation"],"sdk_accepted_once")
        self.assertFalse(result["board_sdk_evidence"]["delivery_verified"])
        self.assertEqual(result["board_receipt"],"unavailable")
        self.assertEqual(result["native_receipt"],"not_verified")
        self.assertEqual(result["status"],"unknown")
        self.assertEqual([b.op(x) for x in b.calls].count("execute"),1)
        self.assertEqual([b.op(x) for x in b.calls].count("hid"),2)

    def test_diagnostic_candidate_requires_exact_opt_in_and_pins(self):
        for diagnostic,digest,allowed in ((False,DIAGNOSTIC_APK_SHA256,False),(True,APK_SHA256,False),
                (True,DIAGNOSTIC_APK_SHA256,True)):
            b=SessionFixture();f=ReaderFixture(b);r=f.reader(diagnostic)
            with patch('phoneflow.device.bench_native_vivo.hashlib.sha256') as h:
                h.return_value.hexdigest.return_value=digest
                if allowed:
                    result=preflight(r,clock=b.clock,samples=1)
                    self.assertEqual(result["observer_profile"],"diagnostic_0.3")
                    self.assertFalse(result["execution_authorized"])
                else:
                    with self.assertRaises(VisibilityError):r.verify_install()
            self.assertFalse(b.calls)
        with self.assertRaises(VisibilityError):
            NativeLabTarget(ID,"23",NONCE,apk_sha256=DIAGNOSTIC_APK_SHA256,cert_sha256=DIAGNOSTIC_CERT_SHA256)
        with self.assertRaises(VisibilityError):
            NativeLabTarget(ID,"23",NONCE,apk_sha256=DIAGNOSTIC_APK_SHA256,cert_sha256="f"*64,diagnostic_candidate=True)

    def test_diagnostic_category_is_separate_from_strict_receipt(self):
        b=SessionFixture();f=ReaderFixture(b);f.post=dict(epoch=8,mouse_moves=1,positive_x=1,unclassified=1,zero=0)
        result=f.run(True)
        self.assertEqual(result["observer_profile"],"diagnostic_0.3")
        self.assertEqual(result["native_receipt"],"not_verified")
        self.assertTrue(result["category_observation"]["candidate_observation"])
        self.assertFalse(result["category_observation"]["strict_receipt_eligible"])
        self.assertEqual([b.op(x) for x in b.calls].count("execute"),1)
        self.assertEqual(sum(CATEGORY_URI in " ".join(x) for x in f.calls),1)
        b=SessionFixture();f=ReaderFixture(b);f.category_bad=True
        f.post=dict(epoch=8,mouse_moves=1,positive_x=1,unclassified=1,zero=0)
        result=f.run(True)
        self.assertIsNone(result["category_observation"]); self.assertEqual(result["native_receipt"],"not_verified")
        self.assertEqual([b.op(x) for x in b.calls].count("execute"),1)

    def test_exact_read_only_commands_and_finite_actual_controller(self):
        b=SessionFixture();f=ReaderFixture(b);f.post=dict(epoch=7,mouse_moves=1,positive_x=1,zero=0)
        result=f.run();self.assertFalse(result['continuity_verified']);self.assertFalse(result['certified'])
        self.assertEqual(result['native_receipt'],'native_mouse_movement_observed');self.assertTrue(result['execute_attempted']);self.assertEqual(result['board_receipt'],'dispatched')
        self.assertEqual([b.op(x) for x in b.calls].count('execute'),1)
        self.assertEqual(b.ready,['observe','execute']);self.assertTrue(all(x[1:3]==('-t','23') for x in f.calls))
        self.assertFalse(any('input' in ' '.join(x) or 'install' in ' '.join(x) for x in f.calls))
    def test_visibility_loss_before_any_hardware(self):
        for patch_row in (dict(foreground=0),dict(awake=0),dict(secure=1),dict(instance_nonce='2'*32),dict(continuity_verified=1)):
            b=SessionFixture();f=ReaderFixture(b);f.bad=lambda v,s:v.update(patch_row)
            with self.subTest(patch_row=patch_row),self.assertRaises((VisibilityError,BenchError)):f.run()
            self.assertFalse(b.calls)
    def test_epoch_change_mid_trial_aborts_without_execute(self):
        b=SessionFixture();f=ReaderFixture(b);f.bad=lambda v,s:v.update(epoch=7) if s>=7 else None
        with self.assertRaises(BenchError):f.run()
        self.assertNotIn('execute',[b.op(x) for x in b.calls])
    def test_lost_ack_no_repeat_and_post_unknown(self):
        b=SessionFixture();f=ReaderFixture(b);b.lost_execute=True
        result=f.run();self.assertEqual(result['status'],'unknown');self.assertEqual(result['native_receipt'],'not_verified');self.assertEqual(result['board_receipt'],'unavailable')
        self.assertEqual([b.op(x) for x in b.calls].count('execute'),1)
    def test_wrong_post_epoch_or_counter_not_delivery(self):
        for p in (dict(epoch=8,mouse_moves=1,positive_x=1,zero=0),dict(epoch=7,mouse_moves=1,positive_x=0,zero=0),dict(epoch=8,mouse_moves=1,positive_x=1,mouse_buttons=1,zero=0),dict(epoch=7,mouse_moves=1,positive_x=1,foreground=0,zero=0)):
            b=SessionFixture();f=ReaderFixture(b);f.post=p
            with self.subTest(p=p):self.assertEqual(f.run()['native_receipt'],'not_verified')
            self.assertEqual([b.op(x) for x in b.calls].count('execute'),1)
    def test_read_binding_errors_and_prepare_deadline(self):
        b=SessionFixture();f=ReaderFixture(b);r=f.reader();r.path=PATH
        original=f.runner
        def changed(*args,**kwargs):
            result=original(*args,**kwargs);result.stdout=result.stdout.replace(ID.encode(),b"f"*16);return result
        r.runner=changed
        with self.assertRaises(VisibilityError):r.frame()
        b=SessionFixture();f=ReaderFixture(b)
        def slow(v,s):
            if b.calls and b.op(b.calls[-1])=="prepare":b.now+=.25;v["native_elapsed_ns"]=int(b.now*1e9)
        f.bad=slow;result=f.run();self.assertFalse(result["execute_attempted"]);self.assertEqual(result["status"],"not_dispatched");self.assertNotIn("execute",[b.op(x) for x in b.calls])
    def test_persistent_shell_failure_cannot_fallback(self):
        board=SessionFixture();fixture=ReaderFixture(board)
        def broken(*args,**kwargs):raise OSError("shell startup failed")
        reader=NativeVivoReader('fixture-adb.exe',23,ID,NONCE,runner=fixture.runner,clock=board.clock,persistent=True,shell_factory=broken)
        with patch("phoneflow.device.bench_native_vivo.hashlib.sha256") as digest:
            digest.return_value.hexdigest.return_value=APK_SHA256
            with self.assertRaises(OSError):reader.verify_install()
        count=len(fixture.calls)
        with self.assertRaises(VisibilityError):reader.frame()
        self.assertEqual(len(fixture.calls),count)
        self.assertFalse(board.calls)
    def test_invalid_install_stops_without_serial(self):
        b=SessionFixture();f=ReaderFixture(b)
        with self.assertRaises(VisibilityError):run_native_vivo_once(b.exchange,reader=f.reader(),expected_board=BOARD,authorized=True,clock=b.clock,sleep=b.sleep,ready=b.ready.append)
        self.assertFalse(b.calls)
    def test_read_only_preflight_reports_necessary_timing_not_permission(self):
        b=SessionFixture();f=ReaderFixture(b)
        with patch("phoneflow.device.bench_native_vivo.hashlib.sha256") as digest:
            digest.return_value.hexdigest.return_value=APK_SHA256
            result=preflight(f.reader(),clock=b.clock)
        self.assertEqual(result["samples"],12);self.assertTrue(result["all_below_500ms"]);self.assertFalse(result["execution_authorized"]);self.assertFalse(b.calls)
        b=SessionFixture();f=ReaderFixture(b);f.bad=lambda v,s:setattr(b,"now",b.now+.2)
        with patch("phoneflow.device.bench_native_vivo.hashlib.sha256") as digest:
            digest.return_value.hexdigest.return_value=APK_SHA256
            result=preflight(f.reader(),clock=b.clock)
        self.assertFalse(result["all_below_500ms"]);self.assertFalse(result["continuity_verified"]);self.assertFalse(b.calls)
        with self.assertRaisesRegex(BenchError,"too slow"):f.run()
        self.assertFalse(b.calls)
    def test_slow_freshness_and_no_reuse(self):
        b=SessionFixture();f=ReaderFixture(b);r=f.reader();r.path=PATH;w=NativeVivoFiniteWitness(r,clock=b.clock)
        f.bad=lambda v,s:setattr(b,'now',b.now+1)
        with self.assertRaises(VisibilityError):w('prepare')
        with self.assertRaises(VisibilityError):w('execute')

if __name__=='__main__':unittest.main()
