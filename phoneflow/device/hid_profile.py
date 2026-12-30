"""Per-phone BLE keyboard and pointer calibration. No global active phone."""
from dataclasses import dataclass, field
from hashlib import sha256
import math
import re

from .ble_navigation import LinkError

KEYS = frozenset("BACK HOME MEDIA_PAUSE UP DOWN LEFT RIGHT PAGE_UP PAGE_DOWN MOVE_HOME "
                 "MOVE_END TAB PREV_TAB SPACE ESCAPE DEL FORWARD_DEL SHIFT_LEFT ENTER".split())
MEDIA = {"HOME": "KEY_HOMEPAGE", "BACK": "KEY_BACK", "MEDIA_PAUSE": "KEY_PAUSECD"}
POINTER = {"tap", "double", "point", "hold", "drag"}
# Board mode -> (counts per report, milliseconds per report).
CORNER_RATES = {5:(5,8), 4:(4,8), 3:(3,10), 6:(2,14)}
RAPID_RATES = {11:(24,8), 10:(16,8), 9:(12,8), 8:(9,8)}
GUIDED = 98
# Firmware Gestures.h splits the final adjustment into five-count reports.
TRIM_LIMIT = 112
TRIM_STEP = 5


def _distance(axis):
    return -1-axis if axis<0 else axis


def _axis_ok(axis,delta,edge):
    start=_distance(axis)
    end=start+(-delta if axis<0 else delta)
    return start<=min(2400,edge) and 0<=end<=edge
IME_NAME = re.compile(r"[A-Za-z][\w.]+/[.\w$]+",re.ASCII)


def _int(value, low, high):
    if type(value) is not int or not low <= value <= high:
        raise LinkError("invalid_hid_range")
    return value


def _coord(value, extent):
    if type(value) not in (int, float) or not 0 <= value < extent:
        raise LinkError("outside_display")
    return int(value)


def validate_binding(link):
    if not isinstance(link, dict):
        raise LinkError("no_board_binding")
    for key in ("board_sha256", "phone_sha256"):
        if not isinstance(link.get(key), str) or not re.fullmatch("[a-f0-9]{64}", link[key]):
            raise LinkError("invalid_binding")
    if not isinstance(link.get("port"), str) or not re.fullmatch("COM[1-9][0-9]{0,3}", link["port"]):
        raise LinkError("invalid_port")
    if "peer" in link and (not isinstance(link["peer"],str) or not re.fullmatch("[0-9a-f]{24}",link["peer"])):
        raise LinkError("invalid_peer")
    if link.get("keyboard", "us") not in ("us", "phoneflow", "managed"):
        raise LinkError("invalid_keyboard")
    if link.get("keyboard")=="managed" and (
            not isinstance(link.get("ime_previous"),str) or not IME_NAME.fullmatch(link["ime_previous"])
            or link["ime_previous"].startswith("org.phoneflow.hid/")):
        raise LinkError("invalid_keyboard")
    pointer = link.get("pointer", {})
    if not isinstance(pointer, dict) or set(pointer) - {"width", "height", "travel_x", "travel_y", "step","error_x","error_y","up_slow","up_fast","coarse_x","coarse_y"}:
        raise LinkError("invalid_pointer")
    if pointer:
        Display.from_profile(pointer, pointer.get("width"), pointer.get("height"))
        if "error_x" in pointer or "error_y" in pointer:
            _int(pointer.get("error_x"),0,int(.06*pointer["width"]))
            _int(pointer.get("error_y"),0,int(.06*pointer["height"]))
    return link


def binding_scope(settings):
    if "ble_navigation" not in settings:
        return {}
    import json
    link = validate_binding(settings["ble_navigation"])
    # Freeze the hardware, calibration and keyboard alongside the account.
    return {"hid_profile": sha256(json.dumps(link, sort_keys=True).encode()).hexdigest()}


@dataclass(frozen=True)
class Operation:
    name: str
    payload: str = field(repr=False)
    # Retain the exact pixel destination locally, even at sub-count distances.
    aim: tuple = field(default=(),repr=False)

    def __post_init__(self):
        op, p = self.name, self.payload
        if type(op) is not str or type(p) is not str:
            raise LinkError("invalid_gesture")
        if self.aim and (op not in POINTER or op=="point" or not self.guided):
            raise LinkError("invalid_gesture")
        if op == "key" and p in KEYS:
            return
        if op == "type" and re.fullmatch(r"(?:[0-9a-f]{2}){1,16}", p) and all(
                32 <= c < 127 for c in bytes.fromhex(p)):
            return
        if op == "frame" and re.fullmatch(r"[0-3](?:[0-9a-f]{2}){1,16}", p):
            return
        if not re.fullmatch(r"-?[0-9]{1,4}(?:,-?[0-9]{1,4}){0,6}", p):
            raise LinkError("invalid_gesture")
        values = tuple(map(int, p.split(",")))
        if p != ",".join(map(str, values)):
            raise LinkError("invalid_gesture")
        if op == "wheel" and len(values) == 1 and 1 <= abs(values[0]) <= 12:
            return
        if op == "relative" and len(values) == 2 and 1 <= max(map(abs, values)) <= 2048:
            return
        if op in POINTER and len(values) == 7:
            x, y, dx, dy, ms, step, edge = values
            if step==GUIDED:
                valid=(_axis_ok(x,0,edge) and _axis_ok(y,0,edge) and max(abs(dx),abs(dy))<=edge)
                if op!="point":
                    if not isinstance(self.aim,tuple) or len(self.aim)!=6:raise LinkError("invalid_gesture")
                    px,py,w,h,tx,ty=self.aim
                    _int(w,240,8192);_int(h,240,8192)
                    _int(px,0,w-1);_int(py,0,h-1)
                    _int(tx,100,4800);_int(ty,100,4800)
            elif step in CORNER_RATES or step in RAPID_RATES:
                valid=_axis_ok(x,dx,edge) and _axis_ok(y,dy,edge)
            else:
                valid=((step==2 or 12<=step<=96) and max(x,y)<=(2400 if step==2 else step*240)
                       and all(0<=i<=edge for i in (x,y,x+dx,y+dy)))
            if 320<=edge<=8192 and valid:
                if op == "drag" and (dx or dy) and 80 <= ms <= 1800:
                    return
                if not dx and not dy and op != "drag" and (350 <= ms <= 1800 if op == "hold" else ms == 0):
                    return
        raise LinkError("invalid_gesture")

    @property
    def corners(self):
        return self.name in POINTER and int(self.payload.split(",")[5]) in CORNER_RATES

    @property
    def rapid(self):
        return self.name in POINTER and int(self.payload.split(",")[5]) in RAPID_RATES

    @property
    def guided(self):
        return self.name in POINTER and self.payload.split(",")[5:6]==[str(GUIDED)]

    def correction(self,x,y):
        px,py,w,h,tx,ty=self.aim
        if not (0<=x<w and 0<=y<h):raise LinkError("pointer_outside_display")
        delta=round((px-x)*tx/(w-1)),round((py-y)*ty/(h-1))
        if max(map(abs,delta))>TRIM_LIMIT:raise LinkError("pointer_too_far")
        return delta

    @property
    def fine(self):
        return self.name in POINTER and (self.corners or self.guided or self.payload.split(",")[5]=="2")

    def approach(self):
        if not self.fine or self.name=="point":return None
        x,y,_,_,_,step,edge=self.payload.split(",")
        return Operation("point",f"{x},{y},0,0,0,{step},{edge}")

    def after_point(self,point):
        if (not self.guided or not self.aim or type(point) is not Operation or point.name!="point"
                or point.payload.split(",")[5:]!=self.payload.split(",")[5:]):
            raise LinkError("invalid_correction")
        return Operation(self.name,",".join(point.payload.split(",")[:2]+self.payload.split(",")[2:]),self.aim)

    @property
    def consumer(self):
        return self.name == "key" and self.payload in MEDIA

    @property
    def grace(self):
        if self.name in POINTER:
            x, y, _, _, ms, step, edge = map(int, self.payload.split(","))
            if self.rapid or self.guided:
                count,period=RAPID_RATES[11 if self.guided else step]
                reports=math.ceil(math.hypot(_distance(x),_distance(y))/count)
                return .32+ms/1000+.007*math.ceil(edge/120)+(period+2)*reports/1000
            if self.corners:
                count,period=CORNER_RATES[step]
                length=max(_distance(x),_distance(y))
                return 1.5+ms/1000+((period+4)*math.ceil(length/count)/1000 if self.name=="point" else 0)
            if self.fine:
                return 1.5+ms/1000+(.018*math.ceil(max(x,y)/step) if self.name=="point" else 0)
            return .75 + ms/1000 + .009 * (math.ceil(edge/120) + math.ceil(max(x,y)/step))
        return {"frame": 2.5, "type": 1.0, "relative": 1.0}.get(self.name, .65)


@dataclass(frozen=True)
class Display:
    width: int
    height: int
    travel_x: int
    travel_y: int
    step: int = 40
    # Calibrated full-height travels while pressed. The two reference
    # velocities correspond to 40% of the panel in 520 and 300 ms.
    up_slow: int = 0
    up_fast: int = 0
    coarse_x: int = 0
    coarse_y: int = 0

    def __post_init__(self):
        for value in (self.width, self.height):
            _int(value, 240, 8192)
        _int(self.step,2,GUIDED)
        if self.step not in (2,GUIDED) and self.step not in CORNER_RATES and self.step not in RAPID_RATES:_int(self.step, 12, 96)
        for value in (self.coarse_x,self.coarse_y):
            if self.step==GUIDED:_int(value,100,4800)
            else:_int(value,0,0)
        _int(self.up_slow,0,4800)
        _int(self.up_fast,0,4800)
        if self.up_slow or self.up_fast:
            if self.step not in RAPID_RATES and self.step!=GUIDED:raise LinkError("invalid_pointer")
            _int(self.up_slow,100,4800)
            _int(self.up_fast,100,4800)
        for value in (self.travel_x, self.travel_y):
            _int(value,100,4800 if self.step in CORNER_RATES or self.step in RAPID_RATES or self.step==GUIDED else
                 2400 if self.step==2 else min(8192,self.step*240))

    @classmethod
    def from_profile(cls, pointer, width, height):
        _int(width, 240, 8192)
        _int(height, 240, 8192)
        if pointer and (width, height) != (pointer.get("width"), pointer.get("height")):
            raise LinkError("display_changed")
        return cls(width, height, pointer.get("travel_x", width-1),
                   pointer.get("travel_y", height-1), pointer.get("step", 40),
                   pointer.get("up_slow",0),pointer.get("up_fast",0),
                   pointer.get("coarse_x",0),pointer.get("coarse_y",0))

    def travel(self, x, y):
        return (round(_coord(x, self.width) * self.travel_x / (self.width - 1)),
                round(_coord(y, self.height) * self.travel_y / (self.height - 1)))

    def gesture(self, op, x, y, *, end=None, ms=0):
        start=(x,y)
        x, y = self.travel(x, y)
        ex, ey = self.travel(*end) if end is not None else (x, y)
        _int(ms, 0, 1800)
        edge = min(8192, max(320, max(self.travel_x, self.travel_y) * 2))
        dx,dy=ex-x,ey-y
        if self.step in RAPID_RATES or self.step==GUIDED:
            edge=min(8192,max(320,math.ceil(max(self.travel_x,self.travel_y)*1.55)))
            if (self.up_slow and op=="drag" and end is not None and ms
                    and start[0]==end[0] and start[1]>end[1]):
                fraction=(start[1]-end[1])/(self.height-1)
                mix=max(0.,min(1.,(fraction/ms-.4/520)/(.4/300-.4/520)))
                gain=self.up_slow+mix*(self.up_fast-self.up_slow)
                dy=-max(1,round(fraction*gain))
                edge=max(edge,y-dy,self.travel_y-y-dy)
                if edge>8192:raise LinkError("invalid_gesture")
        if self.step==GUIDED:
            if op=="point":
                return self.precision().gesture(op,*start,end=end,ms=ms)
            px,py=map(int,start)
            x=round(px*self.coarse_x/(self.width-1))
            y=round(py*self.coarse_y/(self.height-1))
            if 2*x>self.coarse_x:x-=self.coarse_x+1
            if 2*y>self.coarse_y:y-=self.coarse_y+1
            edge=min(8192,max(320,math.ceil(max(self.coarse_x,self.coarse_y)*1.55),abs(dx),abs(dy)))
            return Operation(op,f"{x},{y},{dx},{dy},{ms},{GUIDED},{edge}",
                             (px,py,self.width,self.height,self.travel_x,self.travel_y))
        if self.step in CORNER_RATES or self.step in RAPID_RATES:
            if 2*x>self.travel_x:x=x-self.travel_x-1
            if 2*y>self.travel_y or (self.rapid_drag(dy) and y+dy<0):y=y-self.travel_y-1
        return Operation(op, f"{x},{y},{dx},{dy},{ms},{self.step},{edge}")

    def rapid_drag(self,dy):
        return self.step in RAPID_RATES and self.up_slow and dy<0

    def precision(self):
        # System keyguard may deliberately hide the mouse event history.
        return Display(self.width,self.height,self.travel_x,self.travel_y,5) if self.step==GUIDED else self


def encode_text(value, keyboard):
    if type(value) is not str or not value or not value.replace("\u3000", " ").isprintable():
        raise LinkError("invalid_hid_text")
    raw = value.encode("utf8")
    if len(raw) > 4096:
        raise LinkError("hid_text_too_long")
    if keyboard == "us":
        if not value.isascii():
            raise LinkError("unicode_keyboard_required")
        return tuple(Operation("type", raw[i:i+16].hex()) for i in range(0, len(raw), 16))
    if keyboard != "phoneflow":
        raise LinkError("invalid_keyboard")
    # A whole UTF-8 message is committed by the optional physical-key decoder
    # only on a complete frame. No partial text is posted to the editor.
    raw = len(raw).to_bytes(2, "big") + raw
    return tuple(Operation("frame", str(int(i == 0) + 2*int(i+16 >= len(raw))) + raw[i:i+16].hex())
                 for i in range(0, len(raw), 16))
