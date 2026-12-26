"""Strict finite native observer evidence. This module has NO live-I/O or execution authority."""
from dataclasses import dataclass
import math
import re
from .bench_visibility import VisibilityError, _valid_device_id, _valid_nonce

PACKAGE="org.phoneflow.benchneutral"
APK_SHA256="3f78258e37b3b439283a8fcd5aa47f30877227c31250367442014c8bd0f0f581"
CERT_SHA256="1a992c5fc8cc8b070e4f9695a076f15ed0eea44be19000b3edab9390c4277328"
DIAGNOSTIC_APK_SHA256="b8967433c015b2dc4f9c51dec67f2561759abea91d0d5dd4137265d739018be7"
DIAGNOSTIC_CERT_SHA256="c33887e8ca6d89f91b6dc05c8f1dc458442074ff56d6d58c6273b71fe6d23700"
FIELDS=("version","source_kind","instance_nonce","sequence","native_elapsed_ns","epoch",
        "callbacks_registered","continuity_verified","awake","display_on","secure","unlocked",
        "foreground","visible","mouse_moves","mouse_buttons","touch_pen","unclassified","positive_x","zero")
COUNTERS=("mouse_moves","mouse_buttons","touch_pen","unclassified","positive_x")
BOOL_FIELDS=("callbacks_registered","continuity_verified","awake","display_on","secure","unlocked","foreground","visible","zero")
MAX_LONG=(1<<63)-1
MAX_READ=1.0
MAX_GAP=2.0
# Bound host timing according to measured 281–437 ms without certifying the interval.
# All measurements are replay only; never convert them into browser VisibilitySample.

def reject(reason):raise VisibilityError(reason) from None

def parse_native_row(raw):
    if type(raw) is not str or not 0<len(raw)<=1024 or "\x00" in raw:reject("native row malformed")
    raw=raw.removesuffix("\r\n") if raw.endswith("\r\n") else raw.removesuffix("\n")
    if not raw.startswith("Row: 0 "):reject("native row absent")
    parts=raw[7:].split(", ")
    if len(parts)!=len(FIELDS):reject("native schema mismatch")
    values={}
    for key,part in zip(FIELDS,parts):
        if not part.startswith(key+"="):reject("native schema mismatch")
        value=part[len(key)+1:]
        if key in ("source_kind","instance_nonce"):values[key]=value
        else:
            if not re.fullmatch(r"0|[1-9][0-9]{0,18}",value):reject("native integer malformed")
            n=int(value)
            if n>MAX_LONG or (key in BOOL_FIELDS and n not in (0,1)):reject("native numeric range")
            values[key]=n
    if (values["version"]!=1 or values["source_kind"]!="native_lab_prototype"
            or not _valid_nonce(values["instance_nonce"]) or values["sequence"]<=0
            or values["native_elapsed_ns"]<=0 or values["continuity_verified"]!=0):reject("native prototype identity or continuity mismatch")
    if values["zero"]!=int(all(values[n]==0 for n in COUNTERS)):reject("native zero flag contradicted")
    return values

@dataclass(frozen=True,repr=False)
class NativeLabTarget:
    device_id:str
    transport_epoch:str
    instance_nonce:str
    package:str=PACKAGE
    apk_sha256:str=APK_SHA256
    cert_sha256:str=CERT_SHA256
    diagnostic_candidate:bool=False
    def __post_init__(self):
        expected=(DIAGNOSTIC_APK_SHA256,DIAGNOSTIC_CERT_SHA256) if self.diagnostic_candidate is True else (APK_SHA256,CERT_SHA256)
        if (type(self.diagnostic_candidate) is not bool or not _valid_device_id(self.device_id) or not _valid_device_id(self.transport_epoch)
                or not _valid_nonce(self.instance_nonce) or self.package!=PACKAGE
                or any(type(x) is not str for x in (self.package,self.apk_sha256,self.cert_sha256))
                or (self.apk_sha256,self.cert_sha256)!=expected):reject("native target invalid or unpinned")

@dataclass(frozen=True,repr=False)
class NativeReplayFrame:
    """Synthetic replay envelope, not authenticated proof of a current physical device."""
    device_before:str
    device_after:str
    transport_epoch:str
    package:str
    apk_sha256:str
    cert_sha256:str
    started_at:float
    finished_at:float
    row:str


def time_valid(v):
    try:return type(v) in (int,float) and math.isfinite(v) and v>=0
    except OverflowError:return False

@dataclass(frozen=True)
class FiniteObservation:
    sequence:int
    epoch:int
    host_interval_ms:int
    continuity_verified:bool=False
    execution_authorized:bool=False

class NativeReplayGate:
    """Single-attempt replay evaluator. Deliberately NOT a callable execution witness."""
    def __init__(self,target):
        if type(target) is not NativeLabTarget:reject("native target invalid")
        self._target=target;self._previous=None;self._blocked=False
    @property
    def blocked(self):return self._blocked
    def cancel(self):self._blocked=True
    def __call__(self,phase):
        self.cancel();reject("finite native evidence cannot admit physical execution")
    def inspect(self,frame,*,now):
        if self._blocked:reject("native replay attempt already invalidated")
        try:
            return self._inspect(frame,now)
        except BaseException:
            self.cancel();raise
    def _inspect(self,f,now):
        t=self._target
        if type(f) is not NativeReplayFrame:reject("native frame invalid")
        if (any(type(x) is not str for x in (f.device_before,f.device_after,f.transport_epoch,f.package,f.apk_sha256,f.cert_sha256))
                or f.device_before!=t.device_id or f.device_after!=t.device_id
                or f.transport_epoch!=t.transport_epoch or f.package!=t.package
                or f.apk_sha256!=t.apk_sha256 or f.cert_sha256!=t.cert_sha256):reject("native replay binding changed")
        if (not all(time_valid(v) for v in (f.started_at,f.finished_at,now)) or not f.started_at<=f.finished_at<=now
                or f.finished_at-f.started_at>MAX_READ or now-f.started_at>MAX_READ):reject("native read deadline or freshness lost")
        v=parse_native_row(f.row)
        if v["instance_nonce"]!=t.instance_nonce:reject("native activity instance changed")
        if (v["callbacks_registered"]!=1 or v["secure"]!=0 or not all(v[x]==1 for x in
                ("awake","display_on","unlocked","foreground","visible","zero"))):reject("native lab visibility or zero baseline lost")
        previous=self._previous
        if previous is not None:
            prior,prior_frame=previous
            if (not prior_frame.finished_at<=f.started_at or f.finished_at-prior_frame.finished_at>MAX_GAP
                    or v["sequence"]!=prior["sequence"]+1 or v["native_elapsed_ns"]<=prior["native_elapsed_ns"]
                    or v["native_elapsed_ns"]-prior["native_elapsed_ns"]>int(MAX_GAP*1e9)
                    or v["epoch"]!=prior["epoch"]):reject("native visibility gap, sequence or intervening event")
            elapsed=(v["native_elapsed_ns"]-prior["native_elapsed_ns"])/1e9
            # Native sample must have occurred somewhere inside its host request.
            # Small clock/rounding tolerance; this rejects impossible stale timing,
            # but does not manufacture proof of what happens between observations.
            if not max(0,f.started_at-prior_frame.finished_at-.05)<=elapsed<=f.finished_at-prior_frame.started_at+.05:
                reject("native sample interval inconsistent with host timing")
        self._previous=(v,f)
        return FiniteObservation(v["sequence"],v["epoch"],round((f.finished_at-f.started_at)*1000))
