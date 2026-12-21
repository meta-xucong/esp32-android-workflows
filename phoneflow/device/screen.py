"""Read the power/keyguard state and use only Android's normal lock screen."""
import re
from dataclasses import dataclass

from .android import Android, authorized_endpoint
from .commands import CommandError, Control, DeviceOffline, Process

# One read per check. Never dump applications, window titles or trust-agent history.
STATE = ("dumpsys power | grep -E '^[[:space:]]*mWakefulness='; "
         "dumpsys window policy | grep -E '^[[:space:]]*(showing|occluded|mKeyguardOccluded|"
         "mKeyguardShowing|mShowingLockscreen|simSecure)='")
FOCUS = ("dumpsys window </dev/null | grep -m1 'mCurrentFocus=' | "
         "grep -Eq ' (NotificationShade|StatusBar|Keyguard[^ ]*|com.android.systemui/[^ ]*)[ }]'")

# The host command line is constant. Read one key per line on stdin and stop on
# loss of the system lock window. Never put the PIN in a shell command or clipboard.
KEYS = ("while IFS= read -r key; do case \"$key\" in [0-9]) ;; *) exit 1;; esac; "
        + FOCUS + " || exit 1; "
        "input keyevent KEYCODE_\"$key\" </dev/null || exit 1; done")


@dataclass(frozen=True)
class Screen:
    awake: bool
    locked: bool
    obstructed: bool

    @property
    def status(self):
        if self.locked or self.obstructed:
            return "locked"
        return "ready" if self.awake else "sleeping"


def read_screen(phone):
    data = phone._send(("shell", "-T", STATE)).decode("utf-8", "replace")
    fields = dict(re.findall(r"^\s*(\w+)=(\w+)", data, re.M))
    power = fields.get("mWakefulness")
    keys = [fields[k] for k in ("showing", "mKeyguardShowing", "mShowingLockscreen") if k in fields]
    if power not in ("Awake", "Asleep", "Dozing", "Dreaming") or not keys or set(keys) - {"true", "false"}:
        raise CommandError
    blocked = any(fields.get(k) == "true" for k in ("occluded", "mKeyguardOccluded", "simSecure"))
    return Screen(power == "Awake", "true" in keys, blocked)


def connected_phone(settings, serial, service, *, timeout=5):
    """Resolve only an already-authorized transport for this binding, never auto-pair."""
    path = settings["device"].get("adb_path", "adb")
    control = Control(run_timeout=timeout, call_timeout=min(timeout, 7))
    host = Process(path)
    rows = host.run(("devices",), control).output
    online = {p[0] for line in rows.decode("utf-8", "replace").splitlines()
              if len(p := line.split()) >= 2 and p[1] == "device"}
    if serial not in online:
        if not online or not service:
            raise DeviceOffline
        serial = authorized_endpoint(service, host.run(("mdns", "services"), control).output, rows)
    return Android(Process(path, "-s", serial), control)


def prepare(phone, *, prompted=False):
    """Wake on explicit task launch only. A secure lock still requires the owner."""
    screen = read_screen(phone)
    if not screen.awake:
        prompted = False
        phone.key("WAKEUP")
        phone.pause(.45)
        screen = read_screen(phone)
    if not prompted and screen.awake and screen.locked and not screen.obstructed:
        phone.shell("wm", "dismiss-keyguard")
        phone.pause(.55)
        screen = read_screen(phone)
    return screen


def pin_screen(phone):
    """Never type into an app, notification, SIM prompt or unrecognized lock."""
    tree = phone.layout(timeout=4)
    ids = {n.get("resource-id", "").split("/")[-1] for n in tree.iter("node")
           if n.get("package") == "com.android.systemui"}
    if (not ids.intersection({"pinEntry", "pin_entry", "keyguard_pin_view", "keyguard_pin_entry"})
            or any("sim" in name.lower() for name in ids if "pin" in name.lower() or "puk" in name.lower())):
        return False
    screen = read_screen(phone)
    if not screen.awake or not screen.locked or screen.obstructed:
        return False
    phone._send(("shell", "-T", FOCUS))
    return True


def enter_pin(phone, pin):
    """Try just once, then require a positive unlocked, awake state."""
    if not re.fullmatch(r"[0-9]{4,16}", pin) or not pin_screen(phone):
        return False
    phone._send(("shell", "-T", KEYS), stdin=("\n".join(pin) + "\n").encode("ascii"))
    phone.pause(.55)
    screen = read_screen(phone)
    if screen.status == "ready":
        return True  # Some phones auto-confirm. Don't press Enter in the next app.
    if not screen.locked or not pin_screen(phone):
        return False
    phone._send(("shell", "-T", FOCUS + " && input keyevent KEYCODE_ENTER"))
    phone.pause(.65)
    return read_screen(phone).status == "ready"
