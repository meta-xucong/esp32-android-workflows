"""Only normal Android keyguard actions on a leased, bound BLE keyboard."""
import re
from . import ble_observation, hid_progress, screen
from .android import LayoutUnavailable
from .hid_control import HidUnavailable, controller
from .hid_profile import Operation


def _send(phone, op, required, mark=None):
    hid = controller(phone)
    if not hid:
        raise HidUnavailable("missing_binding")
    # System recovery cannot advance a user's in-progress navigation list.
    token = hid_progress.ACTIVE.set(None)
    try:
        return bool(hid._send_batch((op,), required, on_start=mark))
    finally:
        hid_progress.ACTIVE.reset(token)


def wake(phone):
    # A modifier press/release has no printable character or selection effect.
    def asleep():
        state = screen.read_screen(phone)
        return not state.awake and not state.obstructed
    return _send(phone, Operation("key","SHIFT_LEFT"), asleep)


def focused_lock(phone):
    if getattr(phone,"cast_only",False) is True:
        try:return phone.lock_layout().find("node") is not None
        except LayoutUnavailable:return False
    # Some phones list a null mirror before the main display. Selecting
    # the first row would miss keyguard, accepting just any row is unsafe.
    raw=phone.shell("sh","-c",ble_observation.LOCK_QUERY)
    line=ble_observation.primary_window(raw)
    return bool(line and re.fullmatch(
        rb"mCurrentFocus=Window\{[0-9a-fA-F]+ u\d+ (?:NotificationShade|StatusBar|Keyguard[\w.$]*|com\.android\.systemui/[\w.$]+)\}",
        line))


def sustain_challenge(phone):
    """Only between two PIN checks on slow keyguards, before any digit."""
    def lock_only():
        state=screen.read_screen(phone)
        return state.awake and state.locked and not state.obstructed and focused_lock(phone)
    return _send(phone,Operation("key","SHIFT_LEFT"),lock_only)


def reveal(phone, swipe=None):
    """Expose the lock challenge. Never dismiss a SIM prompt or touch an app."""
    if swipe is None:
        try:
            tree=screen.lock_layout(phone,4)
        except LayoutUnavailable:
            return False
        ids=set()
        for n in tree.iter("node"):
            name=n.get("resource-id","").split("/")[-1]
            if (n.get("password")=="true" or n.get("class","").endswith("EditText")
                    or re.search(r"pinEntry|pin_entry|keyguard_pin|lockPattern|passwordEntry|sim_puk",name,re.I)
                    or re.fullmatch("key[0-9]",name)):
                return False
            if n.get("package")=="com.android.systemui":ids.add(name)
        # Some OEM lock surfaces consume Space without revealing the challenge.
        # Use the calibrated display only on a recognized SystemUI wallpaper.
        ctl=controller(phone)
        if ctl and ctl.link.get("pointer") and {"keyguard_root_view","keyguard_status_view","keyguard_bottom_area"}<=ids:
            d=ctl.display()
            swipe=(d.width//2,round(d.height*.82),round(d.height*.275))
    def lock_only():
        state = screen.read_screen(phone)
        if not state.awake or not state.locked or state.obstructed:
            return False
        return focused_lock(phone)
    if swipe is None:
        op = Operation("key","SPACE")
    else:
        x,y,end = swipe
        op = controller(phone).display().precision().gesture("drag",x,y,end=(x,end),ms=550)
    return _send(phone,op,lock_only)


def enter(phone, pin, on_attempt):
    if not re.fullmatch("[0-9]{4,16}",pin):
        return False
    # Keep the only credential frame in memory. Do not pass it through IME,
    # CLI arguments, progress, error strings or diagnostic event monitoring.
    def empty():
        return screen.pin_screen(phone, require_empty=True)
    return _send(phone,Operation("type",pin.encode("ascii").hex()),empty,on_attempt)


def confirm(phone):
    return _send(phone,Operation("key","ENTER"),lambda:screen.pin_screen(phone, require_filled=True))
