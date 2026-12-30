"""Explicitly enabled, read-only USB evidence for an unresolved cast handoff."""
import os
import re
from hashlib import sha256
from shutil import which

from . import ble_observation as obs, human_priority
from .commands import Process
from .ble_navigation import LinkError


def enabled():
    return (os.environ.get("PHONEFLOW_CAST_ONLY")!="1" and
            os.environ.get("PHONEFLOW_USB_REQUEST_VIEW")=="1")


def comment_view():
    return (os.environ.get("PHONEFLOW_CAST_ONLY")!="1" and
            os.environ.get("PHONEFLOW_USB_COMMENT_VIEW")=="1")


def bind(p):
    if not (enabled() or comment_view()) or getattr(p,"cast_only",False) is not True:return
    usb=p._device.get("usb_serial") or p._device.get("serial")
    if (not usb or ":" in usb or sha256(usb.encode()).hexdigest()!=p._identity["phone_sha256"]):return
    path=which("adb")
    if not path:return
    rows=Process(path).run(("devices","-l"),p.control).output.decode("utf8","replace").splitlines()
    ids=[token.split(":")[1] for row in rows if row.split()[:2]==[usb,"device"]
         for token in row.split()[2:] if re.fullmatch(r"transport_id:[1-9][0-9]*",token)]
    if len(ids)!=1:return
    port=Process(path,"-t",ids[0])
    if port.run(("shell","getprop ro.serialno"),p.control).output.strip()!=usb.encode():return
    return port


def scope(p,app,port,*,window=False):
    """The casting session must still be healthy. USB never asserts ownership."""
    return _scope(p,app,port,False,window=window)


def sheet(p,app,port):
    """Observe only a dimmed, in-app panel. Not a permission or navigation proof."""
    return _scope(p,app,port,True)


def _scope(p,app,port,panel,*,window=False):
    if not (comment_view() if panel else enabled()) or app not in (human_priority.APPS["xhs"],human_priority.APPS["douyin"]):
        raise LinkError("observe")
    s=p.state(fresh=True)
    p.check_owner(s)
    p.allow(app)
    if (not s["awake"] or s["locked"] or s["ime_top"] or s["package"] or s["activity"]
            or p.owner_state is None or p.owner_state.was_human() or p.owner_package not in (None,app)
            or s.get("focus_gap")!="missing_source" or s.get("system_handoff") or s.get("permission_window")
            or s.get("app_layer") or s.get("viewer_layer") or s.get("rotation")!=0):
        raise LinkError("observe")
    raw=port.run(("shell","dumpsys window"),p.control).output
    focus=obs.main_focus(raw)
    if (not focus or focus[0]!=app or human_priority.classify(focus,app,during=True)!="target"
            or obs.modal_hint(raw)!=panel):raise LinkError("observe")
    if panel or window:
        w=obs.primary_window(raw)
        window=re.search(rb"mCurrentFocus=Window\{([0-9a-fA-F]+) u0 ",w or b"")
        if not window or not s["primary"] or s.get("request_return"):raise LinkError("observe")
        return (focus,s["touch"],p.owner_stamp,s["width"],s["height"],window[1])
    return (focus,s["touch"],p.owner_stamp,s["width"],s["height"])
