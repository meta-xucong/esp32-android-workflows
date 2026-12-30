"""Read-only mouse position for the second half of a physical BLE gesture."""
from concurrent.futures import ThreadPoolExecutor, TimeoutError
from dataclasses import dataclass
import re
import subprocess
import time

from . import ble_observation as obs, human_priority
from .ble_navigation import LinkError
from .commands import DeviceOffline

# Only the mouse's reader ID and cursor coordinates from the recent dispatch
# queue are needed. Exclude keyboard events, touch events and pointer history.
CURSOR_QUERY = (
    r"dumpsys input | grep -E 'Device [0-9]+: PhoneFlow Bench Pointer|RecentQueue:|TouchStates:|MotionEvent.*source=MOUSE,' | sed -n -E "
    r"'/TouchStates:/p; /^[[:space:]]+Device [0-9]+: PhoneFlow Bench Pointer( Mouse)?[[:space:]]*$/p; "
    r"/RecentQueue:/,$ { /MotionEvent\(.*source=MOUSE,/ { "
    r"s/, pointerCount=.*//; s/, actionButton=.*buttonState=/, buttonState=/; "
    r"s/, classification=.*xCursorPosition=/, xCursorPosition=/; s/(yCursorPosition=[-0-9.]+).*/\1/; p; } }'")
# Nested shell commands are constants. The connection accepts a single
# observation token, never a command line, pointer location or user text.
QUERY = ("while IFS= read -r pf; do [ \"$pf\" = r ] || exit 1; "
         "(v=$("+CURSOR_QUERY+"); printf '\\nPF_MOUSE_BEGIN\\n%s\\nPF_MOUSE_END\\n' \"$v\") & "
         +obs.CALL_FOCUS_QUERY+"; printf '\\nPF_OVER\\n'; done")

@dataclass(frozen=True)
class Sample:
    device: int
    stamp: int
    x: float = 0.
    y: float = 0.

    def trim(self,prior,op):
        if self.device!=prior.device:
            raise LinkError("pointer_changed")
        if self.stamp<=prior.stamp:
            raise LinkError("pointer_stale")
        return op.correction(self.x,self.y)


def feedback(phone,locate,prior,op,move,*,inside=None):
    """Repair a delayed report OR a small excess miss before any button goes down."""
    def trim(sample,reference):
        delta=sample.trim(reference,op)
        if inside is None:return delta
        l,t,r,b=inside
        # Do not apply a blind last correction near another system choice.
        # Only press in place, after measuring the centre half of the target.
        if not (l+(r-l)/4<=sample.x<r-(r-l)/4 and t+(b-t)/4<=sample.y<b-(b-t)/4):
            raise LinkError("pointer_too_far")
        return (0,0)
    try:
        sample=locate(True)
        if sample.device!=prior.device:raise LinkError("pointer_changed")
        return trim(sample,prior)
    except LinkError as exc:
        if str(exc)=="pointer_stale" and getattr(phone,"_hid_reader",None) is not None:
            phone.pause(.065)
            return trim(locate(True),prior)
        if str(exc)!="pointer_too_far":raise
        # One more pure move, on the same display, only when near the
        # original destination. No replay of the original click or drag.
        from .hid_profile import Operation, TRIM_LIMIT, TRIM_STEP
        x,y,_,_,_,step,edge=map(int,op.payload.split(","))
        px,py,w,h,tx,ty=op.aim
        def shift(axis,actual,target,extent,travel):
            if abs(actual-target)*travel/(extent-1)>180:raise LinkError("pointer_too_far")
            distance=axis if axis>=0 else -1-axis
            reached=actual if axis>=0 else extent-1-actual
            wanted=target if axis>=0 else extent-1-target
            if reached<1 or distance<1:
                if abs(reached-wanted)>10:raise LinkError("pointer_too_far")
                return axis
            if inside is None and getattr(phone,"cast_only",False) is True:
                # The second point starts from a corner again. The previous
                # speed gain may disappear. Correct only the excess over the
                # fine range, leaving one report of rounding margin. An axis
                # already within range keeps its calibrated distance.
                margin=(TRIM_LIMIT-TRIM_STEP)*(extent-1)/travel
                wanted=max(wanted-margin,min(reached,wanted+margin))
            adjusted=round(distance*wanted/reached)
            if abs(adjusted-distance)>96:raise LinkError("pointer_too_far")
            return adjusted if axis>=0 else -1-adjusted
        x=shift(x,sample.x,px,w,tx)
        y=shift(y,sample.y,py,h,ty)
        move(Operation("point",f"{x},{y},0,0,0,{step},{edge}"))
        return trim(locate(True),sample)


def parse(raw,*,moved):
    ids=re.findall(rb"(?m)^\s*Device (\d+): PhoneFlow Bench Pointer(?: Mouse)?\s*$",raw)
    if len(ids)!=1:raise LinkError("pointer_unavailable")
    device=int(ids[0])
    rows=[line for line in raw.splitlines() if b"MotionEvent(" in line]
    if not rows:
        if moved:raise LinkError("pointer_stale")
        return Sample(device,0)
    row=rows[-1]
    def get(key):
        found=re.findall(rb"\b"+key+rb"=([^, )]+)",row)
        if len(found)!=1:raise LinkError("pointer_unavailable")
        return found[0]
    try:
        stamp=int(get(b"eventTime"))
        if not moved:return Sample(device,stamp)
        if (int(get(b"deviceId"))!=device or get(b"displayId")!=b"0" or get(b"source")!=b"MOUSE"
                or get(b"action")!=b"HOVER_MOVE" or int(get(b"buttonState"),0)!=0):
            raise LinkError("pointer_changed")
        return Sample(device,stamp,float(get(b"xCursorPosition")),float(get(b"yCursorPosition")))
    except ValueError:
        raise LinkError("pointer_unavailable") from None


def native(phone):
    prefix=human_priority.transport_prefix(phone)
    if (prefix and len(prefix)==3 and prefix[1]=="-t" and str(prefix[2]).isdigit()
            and phone.owner_state is not None):
        return tuple(prefix)


class Reader:
    """One bounded, read-only process per owner lease and ADB transport ID."""
    def __init__(self,prefix,owner):
        self.prefix=prefix
        self.owner=owner
        self.proc=subprocess.Popen([*prefix,"shell","-T",QUERY],stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
        self.pool=ThreadPoolExecutor(max_workers=1)

    def close(self):
        if self.proc.poll() is None:
            try:
                self.proc.kill()
                self.proc.wait(timeout=.5)
            except (OSError,subprocess.TimeoutExpired):
                pass
        self.pool.shutdown(wait=False,cancel_futures=True)
        for stream in (self.proc.stdin,self.proc.stdout):
            try:stream.close()
            except OSError:pass

    def _read(self):
        data=bytearray()
        while len(data)<131072:
            row=self.proc.stdout.readline(16384)
            if not row:raise DeviceOffline
            if row.rstrip(b"\r\n")==b"PF_OVER":
                return bytes(data).replace(b"\r\n",b"\n")
            data.extend(row)
        raise LinkError("observation_too_large")

    def read(self,phone):
        until=time.monotonic()+min(4.,phone.control.remaining())
        self.proc.stdin.write(b"r\n")
        self.proc.stdin.flush()
        future=self.pool.submit(self._read)
        while True:
            phone.control.remaining()
            phone.owner_state.guard(phone.owner_stamp)
            left=until-time.monotonic()
            if left<=0:raise DeviceOffline
            try:return future.result(timeout=min(.075,left))
            except TimeoutError:continue


def prepare(phone):
    """Start only the inert read endpoint at connection time, without sampling."""
    prefix=native(phone)
    if prefix and getattr(phone,"_hid_reader",None) is None:
        phone._hid_reader=Reader(prefix,phone.owner_state)


def observe(phone,*,moved=False):
    prefix=native(phone)
    reader=getattr(phone,"_hid_reader",None)
    if reader and (prefix!=reader.prefix or reader.owner is not phone.owner_state or reader.proc.poll() is not None):
        reader.close()
        reader=phone._hid_reader=None
    if not prefix or (moved and not reader):raise LinkError("pointer_unavailable")
    if not reader:
        reader=phone._hid_reader=Reader(prefix,phone.owner_state)
    try:raw=reader.read(phone)
    except BaseException:
        phone._hid_reader=None
        reader.close()
        raise
    focus=obs.parse_call_focus(phone,raw)
    before,begin,rest=focus.partition(b"\nPF_MOUSE_BEGIN\n")
    data,end,after=rest.partition(b"\nPF_MOUSE_END\n")
    if not begin or not end or b"PF_MOUSE_" in before+data+after:
        raise LinkError("pointer_unavailable")
    if not moved and phone.owner_first:
        touch=next((line for line in data.splitlines() if b"TouchStates:" in line),b"")
        human_priority.initial_touch_guard(phone,phone.owner_state,native=touch)
        phone.owner_first=False
    return before+b"\n"+after,parse(data,moved=moved)
