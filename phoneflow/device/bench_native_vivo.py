"""Bounded, read-only native evidence for one explicit Vivo neutral hardware lab.

No app launching, input injection, install, discovery or pairing. The APK/UID
protection has been physically verified. Finite observations are NOT continuous
proof and the receipt never certifies physical provenance of a handset event.
"""
import hashlib
import os
from pathlib import Path
import re
import subprocess
import time
from .bench_native_replay import (APK_SHA256,CERT_SHA256,DIAGNOSTIC_APK_SHA256,DIAGNOSTIC_CERT_SHA256,PACKAGE,COUNTERS,NativeLabTarget,
    NativeReplayFrame,NativeReplayGate,parse_native_row,MAX_GAP,MAX_READ)
from .bench_visibility import VisibilityError
from .bench_native_shell import FixedNativeShell

URI="content://org.phoneflow.benchneutral.state/state"
CATEGORY_URI="content://org.phoneflow.benchneutral.state/categories"
MODEL="V1962A"
_PATH=re.compile(r"/data/app/org\.phoneflow\.benchneutral-[A-Za-z0-9_=+-]+/base\.apk")


def fail(reason):raise VisibilityError(reason) from None


class NativeVivoReader:
    """Only fixed ADB read operations, pinned transport + expected physical serial.

    Caller supplies already-authorized device identity, native page nonce and
    transport ID; no scanning, reconnecting, installing or arbitrary commands.
    The installed APK is byte-compared to the previously verified signed build;
    the same installed package is reverified at terminal observation. Repeated
    sampling uses one ADB call with device identity before/after and the fixed
    Provider row, avoiding image/file reads inside the short physical permit.
    """
    def __init__(self,adb,transport_id,expected_device,nonce,*,runner=subprocess.run,clock=time.monotonic,persistent=False,shell_factory=subprocess.Popen,diagnostic_candidate=False):
        if (type(diagnostic_candidate) is not bool or type(persistent) is not bool or not isinstance(adb,(str,Path)) or type(transport_id) is not int or not 1<=transport_id<=0x7fffffff
                or type(expected_device) is not str or not re.fullmatch(r"[0-9a-f]{16}",expected_device)):
            fail("explicit authorized Vivo identity and transport required")
        self.adb=str(Path(adb).resolve());self.tid=transport_id;self.device=expected_device;self.runner=runner;self.clock=clock
        self.target=NativeLabTarget(expected_device,str(transport_id),nonce,
            apk_sha256=DIAGNOSTIC_APK_SHA256 if diagnostic_candidate else APK_SHA256,
            cert_sha256=DIAGNOSTIC_CERT_SHA256 if diagnostic_candidate else CERT_SHA256,
            diagnostic_candidate=diagnostic_candidate)
        self._verified_path=None
        self.path=None;self._closed=False;self.persistent=persistent;self.shell_factory=shell_factory;self.shell=None
    def cancel(self):
        self._closed=True
        if self.shell is not None:self.shell.close()
    def _call(self,*args,timeout=MAX_READ,binary=False):
        if self._closed or os.environ.get("PHONEFLOW_CAST_ONLY")=="1":fail("native reader closed")
        # Every query is fixed. The only variable path must come from the
        # verified package manager result, not a caller-supplied file.
        reads={("shell","getprop",k) for k in ("ro.serialno","ro.product.model","ro.build.version.sdk")}
        reads.add(("shell","pm","path",PACKAGE))
        reads.update(("shell","getprop ro.serialno; content query --uri "+uri+"; getprop ro.serialno")
                     for uri in (URI,CATEGORY_URI))
        if args not in reads and not (len(args)==3 and args[:2]==("exec-out","cat") and binary
                                     and _PATH.fullmatch(args[2]) and args[2]==self._verified_path):
            fail("read-only observer command required")
        try:
            r=self.runner([self.adb,"-t",str(self.tid),*args],capture_output=True,timeout=timeout,check=False)
            if r.returncode!=0 or r.stderr or type(r.stdout) is not bytes or not 0<len(r.stdout)<=32768:fail("native ADB read failed")
            return r.stdout if binary else r.stdout.decode("ascii","strict").replace("\r\n","\n").removesuffix("\n")
        except Exception: self.cancel();fail("native ADB read failed")
    def verify_install(self):
        if self.path is not None or self._closed:fail("native identity already initialized")
        if self._call("shell","getprop","ro.serialno")!=self.device or self._call("shell","getprop","ro.product.model")!=MODEL or self._call("shell","getprop","ro.build.version.sdk")!="29":fail("not selected authorized Vivo S6")
        path=self._call("shell","pm","path",PACKAGE)
        if not path.startswith("package:") or not _PATH.fullmatch(path[8:]):fail("unexpected observer installed package path")
        actual=path[8:]
        self._verified_path=actual
        binary=self._call("exec-out","cat",actual,binary=True)
        if hashlib.sha256(binary).hexdigest()!=self.target.apk_sha256:fail("observer APK identity mismatched")
        if self._call("shell","getprop","ro.serialno")!=self.device:fail("Vivo identity changed")
        self.path=actual
        if self.persistent:
            try:self.shell=FixedNativeShell(self.adb,self.tid,factory=self.shell_factory,clock=self.clock)
            except BaseException:self.cancel();raise
    def verify_bound_install(self):
        if self.path is None or self._closed:fail("observer APK identity unavailable")
        if (self._call("shell","getprop","ro.serialno")!=self.device or
                self._call("shell","pm","path",PACKAGE)!="package:"+self.path or
                hashlib.sha256(self._call("exec-out","cat",self.path,binary=True)).hexdigest()!=self.target.apk_sha256 or
                self._call("shell","getprop","ro.serialno")!=self.device):
            self.cancel();fail("installed observer identity changed")
    def categories(self):
        # Separate fixed, read-only diagnostic outside the action deadline.
        if self.path is None or self._closed or not self.target.diagnostic_candidate:
            fail("diagnostic observer unavailable")
        start=self.clock()
        raw=self._call("shell","getprop ro.serialno; content query --uri "+CATEGORY_URI+"; getprop ro.serialno")
        end=self.clock()
        if not 0<=end-start<=MAX_READ:self.cancel();fail("native category deadline lost")
        lines=raw.split("\n")
        if len(lines)!=3 or lines[0]!=self.device or lines[2]!=self.device:
            self.cancel();fail("native category device identity changed")
        return lines[1]
    def frame(self):
        if self.path is None or self._closed:fail("observer APK identity unavailable")
        if self.persistent and self.shell is None:self.cancel();fail("persistent native shell unavailable")
        start=self.clock()
        # One fixed read operation; the verified install is a session binding.
        # An app replacement/relaunch cannot retain the instance's random nonce.
        command="getprop ro.serialno; content query --uri "+URI+"; getprop ro.serialno"
        try:
            raw=self.shell.read(MAX_READ) if self.shell is not None else self._call("shell",command)
        except BaseException:
            self.cancel();raise
        end=self.clock();lines=raw.split("\n")
        if len(lines)!=3 or lines[0]!=self.device or lines[2]!=self.device:
            self.cancel();fail("native device identity changed")
        try:parse_native_row(lines[1])
        except BaseException:self.cancel();raise
        return NativeReplayFrame(self.device,self.device,str(self.tid),PACKAGE,self.target.apk_sha256,self.target.cert_sha256,start,end,lines[1])


class NativeVivoFiniteWitness:
    """Finite fresh lab checks on an actual read-only reader; never continuous proof.

    This class is intentionally separate from the generic browser guard and the
    non-authorizing replay preview. Its only call sites are the explicit single
    C1 lab controller; caller cannot substitute a raw simulation object in CLI.
    """
    def __init__(self,reader,*,clock=time.monotonic):
        if type(reader) is not NativeVivoReader:fail("native vivo reader required")
        self.reader=reader;self.clock=clock;self.gate=NativeReplayGate(reader.target);self.previous=None;self.closed=False;self.category_observation=None
    def cancel(self):
        self.closed=True;self.gate.cancel();self.reader.cancel()
    def __call__(self,phase):
        if self.closed:fail("native lab witness closed")
        try:
            f=self.reader.frame();self.gate.inspect(f,now=self.clock());self.previous=f
        except BaseException:self.cancel();raise
        return True
    def receive_once(self):
        """One independent post-action receipt; no issue/retry, no certainty of source."""
        if self.closed or self.previous is None:fail("no fresh pre-action read")
        before=self.previous
        try:
            f=self.reader.frame();now=self.clock();a=parse_native_row(before.row);b=parse_native_row(f.row)
            if (f.started_at<before.finished_at or now-f.started_at>MAX_READ or f.finished_at-before.finished_at>MAX_GAP
                    or not f.started_at<=f.finished_at<=now or f.device_before!=before.device_before
                    or f.transport_epoch!=before.transport_epoch or f.apk_sha256!=before.apk_sha256
                    or b["instance_nonce"]!=a["instance_nonce"] or b["sequence"]!=a["sequence"]+1
                    or not 0<b["native_elapsed_ns"]-a["native_elapsed_ns"]<=int(MAX_GAP*1e9)
                    or not max(0,f.started_at-before.finished_at-.05)<=(b["native_elapsed_ns"]-a["native_elapsed_ns"])/1e9<=f.finished_at-before.started_at+.05
                    or b["secure"]!=0 or not all(b[k]==1 for k in ("awake","display_on","unlocked","foreground","visible","callbacks_registered"))):
                return "not_verified"
            if self.reader.target.diagnostic_candidate:
                from .bench_native_hover_receipt import assess_pointer_hover
                category=self.reader.categories()
                # Category evidence is independent and diagnostic only. In
                # particular it cannot turn unclassified into strict receipt.
                candidate=assess_pointer_hover(before.row,f.row,category)
                self.reader.verify_bound_install()
                self.category_observation=candidate
            # Only mouse events, no unrelated lifecycle/visibility changes. The
            # positive direction is a separate counter and cannot exceed moves.
            if (b["mouse_moves"]>0 and 0<b["positive_x"]<=b["mouse_moves"] and
                    all(b[k]==0 for k in ("mouse_buttons","touch_pen","unclassified"))
                    and b["epoch"]-a["epoch"]==b["mouse_moves"]):
                if not self.reader.target.diagnostic_candidate:
                    self.reader.verify_bound_install() # outside timed action; no resend
                return "native_mouse_movement_observed"
            return "not_verified"
        except Exception:return "not_verified"
        finally:self.cancel()
