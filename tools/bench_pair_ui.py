"""Bounded *neutral scanner* visual proof, never a pair or input command.

The already-installed exact Android test scanner renders on every LE event, so
uiautomator's wait-for-idle can time out during a healthy advertising window.
Use a fresh local portrait screenshot of that verified foreground app only.
The app itself still checks the exact device address/name/HID/service,
connectability, live scan freshness and a one-shot explicit button.
"""
import re
import struct


_STATE = re.compile(r"^[A-Z][A-Z0-9_ ]{2,63}$")
_COUNTERS = re.compile(r"packets[=-](\d+) named[=-](\d+) hid[=-](\d+) legacy[=-](\d+) connectable[=-](\d+)")


def parse_scan_screen(english, chinese, *, width, height):
    # No generic text query or arbitrary app control: one exact lab screen.
    if type(width) is not int or type(height) is not int or not 0<width<height<=3600:
        return None
    if not isinstance(english,list) or not isinstance(chinese,list):
        return None
    try:
        header, status=english[:2]
        if header[0]!="PF-BLE-SCAN" or not _STATE.fullmatch(status[0]):
            return None
        state=status[0].replace(" ","_")
        match=_COUNTERS.fullmatch(" ".join(line[0] for line in english[2:4]))
        if match is None:
            # A terminal status cannot authorize a new click. It is useful
            # even when OCR confuses display-only counters (e.g. 11 as II).
            # The caller separately verifies actual Android bond and board.
            if state in {"BOND_REQUESTED","BONDING","BONDED_SYSTEM","BOND_NOT_CONFIRMED","BOND_RESULT_UNKNOWN_TIMEOUT","BOND_START_REJECTED","BOND_REQUEST_ERROR","EXISTING_OR_IN_PROGRESS"}:
                return {"state":state,"packets":None,"named":None,"hid":None,"legacy":None,"connectable":None,"point":None}
            return None
        total,named,hid,legacy,connectable=map(int,match.groups())
        if not 0<=min(named,hid,legacy,connectable)<=max(named,hid,legacy,connectable)<=total<=100000:
            return None
        buttons=[point for label,point in chinese if label=="配对本实验设备"]
        point=None
        if state=="TARGET_SEEN" and min(total,named,hid,legacy,connectable)>0 and len(buttons)==1:
            x,y=buttons[0]
            if type(x) is int and type(y) is int and .15*width<=x<=.85*width and .25*height<=y<=.42*height:
                point=(x,y)
        return {"state":state,"packets":total,"named":named,"hid":hid,"legacy":legacy,
                "connectable":connectable,"point":point}
    except (TypeError,ValueError,IndexError):
        return None


def read_scan_screen(png, locations):
    """Read only the exact bounded test page, in memory, with local OCR."""
    if not isinstance(png,bytes) or len(png)<24 or png[:8]!=b"\x89PNG\r\n\x1a\n" or png[12:16]!=b"IHDR":
        return None
    width,height=struct.unpack(">II",png[16:24])
    if not 0<width<height<=3600:return None
    english=locations(png,(.01,.05,.98,.32),1.5,language="en-US")
    chinese=locations(png,(.02,.29,.96,.07),1.5,language="zh-Hans-CN")
    return parse_scan_screen(english,chinese,width=width,height=height)
