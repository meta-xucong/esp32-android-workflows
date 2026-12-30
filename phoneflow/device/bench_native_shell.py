"""One standard ADB shell for fixed, correlated neutral-lab read-only samples."""
import os
import queue
import re
import secrets
import subprocess
import threading
import time
from .bench_visibility import VisibilityError

MAX_LINE=2048
FIXED="getprop ro.serialno && content query --uri content://org.phoneflow.benchneutral.state/state && getprop ro.serialno"

class FixedNativeShell:
    def __init__(self,adb,transport_id,*,factory=subprocess.Popen,clock=time.monotonic,token=lambda:secrets.token_hex(8)):
        if os.environ.get("PHONEFLOW_CAST_ONLY")=="1":raise VisibilityError("cast only")
        if type(transport_id) is not int or transport_id<1:raise VisibilityError("invalid shell identity")
        self.clock=clock;self.token=token;self.closed=False;self.used=set();self.lines=queue.Queue(maxsize=8);self.failed=threading.Event()
        self.proc=factory([adb,"-t",str(transport_id),"shell","-T"],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,bufsize=0)
        self.thread=threading.Thread(target=self._pump,daemon=True);self.thread.start()
    def _pump(self):
        try:
            while not self.closed:
                row=self.proc.stdout.readline(MAX_LINE)
                if not row or not row.endswith(b"\n") or len(row)>=MAX_LINE:break
                try:self.lines.put_nowait(row)
                except queue.Full:break
        except Exception:pass
        finally:self.failed.set()
    def read(self,timeout):
        if self.closed or self.failed.is_set() or not self.lines.empty() or self.proc.poll() is not None:
            self.close();raise VisibilityError("persistent native shell not clean")
        try:
            marker=self.token()
            if type(marker) is not str or not re.fullmatch("[0-9a-f]{16}",marker) or marker in self.used or len(self.used)>=2048:
                raise VisibilityError("invalid persistent read correlation")
            self.used.add(marker)
            marker="PF_NATIVE_END_"+marker
            request=(FIXED+" && printf '%s\\n' "+marker+"\n").encode("ascii")
            deadline=self.clock()+timeout
            if self.proc.stdin.write(request)!=len(request):raise VisibilityError("partial native shell request")
            self.proc.stdin.flush()
            rows=[]
            for _ in range(4):
                remaining=deadline-self.clock()
                if remaining<=0 or self.failed.is_set():raise VisibilityError("persistent native read timed out")
                line=self.lines.get(timeout=remaining)
                rows.append(line.decode("ascii","strict").removesuffix("\n").removesuffix("\r"))
            if rows[-1]!=marker or self.failed.is_set() or not self.lines.empty() or self.clock()>deadline:
                raise VisibilityError("persistent native framing mismatch")
            return "\n".join(rows[:3])
        except BaseException:
            self.close();raise
    def close(self):
        if self.closed:return
        self.closed=True
        try:self.proc.stdin.close()
        except Exception:pass
        try:
            self.proc.terminate();self.proc.wait(timeout=1)
        except Exception:
            try:self.proc.kill();self.proc.wait(timeout=1)
            except Exception:pass
        try:self.proc.stdout.close()
        except Exception:pass
