"""Read the power/keyguard state and use only Android's normal lock screen."""
import re
from dataclasses import dataclass

from .android import Android, configured_transport, verified_endpoint
from .input_port import mode_options
from .commands import CommandError, CommandTimeout, Control, DeviceOffline, Process
from .call_state import BLOCK_SHELL

# One read per check. Never dump applications, window titles or trust-agent history.
STATE = ("dumpsys power | grep -E '^[[:space:]]*mWakefulness='; "
         "dumpsys window policy | grep -E '^[[:space:]]*(showing|occluded|mKeyguardOccluded|"
         "mKeyguardShowing|mShowingLockscreen|secure|simSecure|mSimSecure)='")
FOCUS = ("dumpsys window </dev/null | grep -m1 'mCurrentFocus=' | "
         "grep -Eq ' (NotificationShade|StatusBar|Keyguard[^ ]*|com.android.systemui/[^ ]*)[ }]'")

# The host command line is constant. Read one key per line on stdin and stop on
# loss of the system lock window. Never put the PIN in a shell command or clipboard.
AWAKE_CHECK = "dumpsys power | grep -Eq '^[[:space:]]*mWakefulness=Awake[[:space:]]*$'"
KEYS = (AWAKE_CHECK + " || exit 1; while IFS= read -r key; do case \"$key\" in [0-9]) ;; *) exit 1;; esac; "
        + BLOCK_SHELL + FOCUS + " || exit 1; "
        "input keyevent KEYCODE_\"$key\" </dev/null || exit 1; done")


@dataclass(frozen=True)
class Screen:
    awake: bool
    locked: bool
    obstructed: bool
    sim_secure: bool=False
    secure: bool|None=None

    @property
    def status(self):
        if self.locked or self.obstructed:
            return "locked"
        return "ready" if self.awake else "sleeping"


def read_screen(phone):
    if getattr(phone,"cast_only",False) is True:return phone.power()
    data = phone._send(("shell", "-T", STATE)).decode("utf-8", "replace")
    fields = dict(re.findall(r"^\s*(\w+)=(\w+)", data, re.M))
    power = fields.get("mWakefulness")
    keys = [fields[k] for k in ("showing", "mKeyguardShowing", "mShowingLockscreen") if k in fields]
    if power not in ("Awake", "Asleep", "Dozing", "Dreaming") or not keys or set(keys) - {"true", "false"}:
        raise CommandError
    security=fields.get("secure")
    if security not in (None,"true","false"):
        raise CommandError
    sim_secure=any(fields.get(k)=="true" for k in ("simSecure","mSimSecure"))
    blocked = sim_secure or any(fields.get(k) == "true" for k in ("occluded", "mKeyguardOccluded"))
    return Screen(power == "Awake", "true" in keys, blocked, sim_secure,
                  None if security is None else security=="true")


def connected_phone(settings, serial, service, *, timeout=5, stop=None, allow_bound_usb=False):
    """Resolve only an already-authorized transport for this binding, never auto-pair."""
    path = settings["device"].get("adb_path", "adb")
    control = Control(run_timeout=timeout, call_timeout=min(timeout, 7), stop=stop)
    if settings["device"].get("driver")=="cast":
        from .cast import configured
        phone=configured(settings,control)
        phone.state()
        return phone
    host = Process(path)
    rows = host.run(("devices",), control).output
    online = {p[0] for line in rows.decode("utf-8", "replace").splitlines()
              if len(p := line.split()) >= 2 and p[1] == "device"}
    usb = settings["device"].get("usb_serial")
    from .hid_control import attach, bound_usb
    if ((bound_usb(settings) if "ble_navigation" in settings else allow_bound_usb)
            and serial not in online and not service and usb and usb in online
            and re.fullmatch(r"[\d.]+:\d+", serial)):
        # Opt in only for callers which also check the physical phone binding.
        # Do not change the stored endpoint, profile or device lock.
        serial = usb
    if serial not in online:
        if not service and bound_usb(settings) and (serial==usb or re.fullmatch(r"[\d.]+:\d+",serial)):
            from .android import SerialBoundTcp
            tr=SerialBoundTcp(path,serial,usb)
            tr.allow_bound_usb=True
            tr.run(("get-state",),control)
            return attach(Android(tr,control,**mode_options(settings)),settings)
        if not service:
            raise DeviceOffline
        serial = verified_endpoint(service, host.run(("mdns", "services"), control).output, rows,
                                   lambda name: Process(path,"-s",name).run(
                                       ("shell","getprop","ro.serialno"),control).output,
                                   usb_serial=settings["device"].get("usb_serial"))
    return attach(Android(configured_transport(path, serial, wireless_service=service,
                                               usb_serial=settings["device"].get("usb_serial")), control, **mode_options(settings)), settings)


def prepare(phone, *, prompted=False):
    """Wake on explicit task launch only. A secure lock still requires the owner."""
    phone.guard_call(force=True)
    screen = read_screen(phone)
    if not screen.awake:
        prompted = False
        if isinstance(phone, Android) and phone.hid is not None:
            from . import hid_system
            hid_system.wake(phone)
        else:
            phone.key("WAKEUP")
        phone.pause(.45)
        screen = read_screen(phone)
        if not screen.awake and not screen.obstructed:
            phone.pause(.55)
            screen=read_screen(phone)
    if screen.obstructed and not screen.sim_secure:
        # A call or lock-screen transition can temporarily occlude keyguard.
        # Only one read-only settle; a protected/unknown screen is never dismissed.
        phone.pause(.7)
        phone.guard_call(force=True)
        screen=read_screen(phone)
    if not prompted and screen.awake and screen.locked and not screen.obstructed:
        if isinstance(phone, Android) and phone.hid is not None:
            from . import hid_system
            hid_system.reveal(phone)
        else:
            phone.shell("wm", "dismiss-keyguard")
        phone.pause(.55)
        screen = read_screen(phone)
        if screen.awake and screen.locked and not screen.obstructed and screen.secure is False:
            # A non-secure OEM keyguard can still be animating after the
            # standard dismissal. Wait once for state, never repeat input or
            # ask for a nonexistent PIN; calls and owner activity still win.
            phone.pause(.45)
            phone.guard_call(force=True)
            screen=read_screen(phone)
    return screen


class _PinScreenSleeping(Exception):
    """A verified lock screen went to sleep before any credential was sent."""


def lock_layout(phone,timeout=6):
    """Read SystemUI even when interrupted during a native social snapshot."""
    package=getattr(phone,"_social_snapshot_package",None)
    if not package or not isinstance(phone,Android) or phone.hid is None:
        return phone.layout(timeout=timeout)
    phone._social_snapshot_package=None
    try:
        return phone.layout(timeout=timeout)
    finally:
        phone._social_snapshot_package=package


def pin_screen(phone, *, require_empty=False, require_filled=False, tree=None, recover_sleep=False):
    """Never type into an app, notification, SIM prompt or unrecognized lock."""
    if tree is None:
        tree = lock_layout(phone)
    ids = {n.get("resource-id", "").split("/")[-1] for n in tree.iter("node")
           if n.get("package") == "com.android.systemui"}
    standard = {"pinEntry", "pin_entry", "keyguard_pin_view", "keyguard_pin_entry"}
    huawei = {"keyguard_fixed_length_pin_view", "keyguard_security_container", "fixedPinEntry"} <= ids
    if (not (ids.intersection(standard) or huawei)
            or any("sim" in name.lower() for name in ids if "pin" in name.lower() or "puk" in name.lower())):
        return False
    entries=[n for n in tree.iter("node") if n.get("package")=="com.android.systemui" and
             n.get("resource-id","").split("/")[-1] in ({"pinEntry","pin_entry","keyguard_pin_entry"} |
                                                       ({"fixedPinEntry"} if huawei else set()))]
    if huawei and not any(n.get("resource-id", "").endswith("/fixedPinEntry") and
                          n.get("class") == "android.widget.EditText" and n.get("focused") == "true"
                          for n in entries):
        return False
    if entries and any(n.get("enabled")=="false" or n.get("focused")=="false" for n in entries):return False
    if require_empty and (not entries or any(n.get("text","") for n in entries)):return False
    if require_filled and (not entries or not any(n.get("text","") for n in entries)):return False
    screen = read_screen(phone)
    if recover_sleep and not screen.awake and screen.locked and not screen.obstructed:
        raise _PinScreenSleeping
    if not screen.awake or not screen.locked or screen.obstructed:
        return False
    if isinstance(phone,Android) and phone.hid is not None:
        from . import hid_system
        return hid_system.focused_lock(phone)
    phone._send(("shell", "-T", FOCUS))
    return True


def _recognize_pin_once(phone, *, require_empty=False):
    """Check only the known Android/Huawei system lock UI."""
    tree = lock_layout(phone)
    found = pin_screen(phone, require_empty=require_empty, tree=tree, recover_sleep=require_empty)
    if found or not require_empty:
        return found
    # Huawei can show a wallpaper panel before its system PIN entry.
    panels = [n for n in tree.iter("node") if n.get("package") == "com.android.systemui" and
              n.get("resource-id", "").endswith("/keyguard_lock_screen_panel")]
    ids = {n.get("resource-id", "").split("/")[-1] for n in tree.iter("node")
           if n.get("package") == "com.android.systemui"}
    if len(panels) != 1 or "hw_keyguard_bottom_area" not in ids:
        # ZTE can return to its system wallpaper between challenge and input.
        # Only a known lock container qualifies; never navigate an arbitrary UI.
        if "keyguard_root_view" in ids and not any("pin" in n.lower() or "puk" in n.lower() or "password" in n.lower() for n in ids):
            state=read_screen(phone)
            if state.locked and not state.obstructed:
                raise _PinScreenSleeping
        return False
    bounds = re.fullmatch(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", panels[0].get("bounds", ""))
    state = read_screen(phone)
    if bounds and not state.awake and state.locked and not state.obstructed:
        raise _PinScreenSleeping
    if not bounds or not state.awake or not state.locked or state.obstructed:
        return False
    x1, y1, x2, y2 = map(int, bounds.groups())
    if x2 <= x1 or y2 <= y1:
        return False
    phone.guard_call(force=True)
    x = (x1 + x2) // 2
    start, end = y1 + int((y2-y1)*.96), y1 + int((y2-y1)*.30)
    if isinstance(phone, Android) and phone.hid is not None:
        from . import hid_system
        hid_system.reveal(phone,(x,start,end))
    else:
        phone.swipe(x, start, x, end, 550)
    phone.pause(.4)
    return pin_screen(phone, require_empty=True, recover_sleep=True)


def recognize_pin_screen(phone, *, require_empty=False):
    """At most one normal wake/reveal retry, strictly before entering credentials."""
    try:
        return _recognize_pin_once(phone, require_empty=require_empty)
    except (_PinScreenSleeping, CommandTimeout):
        state=prepare(phone)
        if not state.awake or not state.locked or state.obstructed:
            return False
        # Fresh tree, not the original coordinates or stale PIN field.
        try:return _recognize_pin_once(phone, require_empty=require_empty)
        except _PinScreenSleeping:return False


def _confirm_ready(phone, initial=None):
    """Give Android an opportunity to finish animating after credential entry.
    Never wake, dismiss, type or resend after a possibly submitted password.
    """
    state=initial if initial is not None else read_screen(phone)
    for _ in range(2):
        if state.status=="ready":return True
        if not state.awake or state.obstructed:return False
        phone.pause(.45)
        state=read_screen(phone)
    return state.status=="ready"

def enter_pin(phone, pin, *, on_attempt=None, on_stage=None):
    """Try just once, then require a positive unlocked, awake state."""
    import time
    stage=on_stage or (lambda _:None)
    stage("recognize_pin")
    started=time.monotonic()
    if not re.fullmatch(r"[0-9]{4,16}", pin) or not recognize_pin_screen(phone, require_empty=True):
        return False
    physical=isinstance(phone, Android) and phone.hid is not None
    if physical and time.monotonic()-started>=2:
        # A slow UIAutomator capture can consume most of the OEM challenge
        # timeout. Refresh with a nonprinting modifier only while still on
        # SystemUI. The final empty-field check before first input is mandatory.
        from . import hid_system
        if not hid_system.sustain_challenge(phone):return False
    phone.guard_call(force=True)
    stage("credential_input")
    try:
        if physical:
            from . import hid_system
            if not hid_system.enter(phone,pin,on_attempt):return False
        else:
            if on_attempt is not None:on_attempt()
            phone._send(("shell", "-T", KEYS), stdin=("\n".join(pin) + "\n").encode("ascii"))
    except CommandError:
        # If a call interrupted credential input, preserve the uncertainty;
        # never submit or retry the remaining digits.
        phone.guard_call(force=True)
        raise
    stage("verify_unlock")
    phone.pause(.55)
    screen = read_screen(phone)
    if screen.status == "ready":
        return True  # Some phones auto-confirm. Don't press Enter in the next app.
    if not screen.awake or screen.obstructed: return False
    # An empty PIN field after auto-confirm can be a rejected password or a
    # transitioning screen. Never issue an additional Enter in either case.
    if not screen.locked or not pin_screen(phone, require_filled=True):
        return _confirm_ready(phone, screen)
    phone.guard_call(force=True)
    stage("confirm_pin")
    if physical:
        if not hid_system.confirm(phone):return _confirm_ready(phone)
    else:
        phone._send(("shell", "-T", BLOCK_SHELL + AWAKE_CHECK + " && " + FOCUS + " && input keyevent KEYCODE_ENTER"))
    phone.pause(.65)
    stage("verify_unlock")
    return _confirm_ready(phone)
