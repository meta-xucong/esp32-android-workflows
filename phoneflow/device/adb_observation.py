"""The physical Android bridge is an observer. Phone input belongs to ESP32."""
from ipaddress import IPv4Address
import re

from .commands import CommandError


class ObservationOnly(CommandError):
    """Do not pass device commands or user data through errors or logs."""
    def __init__(self):
        super().__init__("adb_observation_only")


def observer(phone):
    return getattr(getattr(phone, "transport", None), "adb_observation_only", False) is True


def bound(prefix):
    return (len(prefix) == 3 and prefix[1] in ("-s", "-t") and
            type(prefix[2]) is str and bool(prefix[2]) and
            not prefix[2].startswith("-") and prefix[2].isprintable() and
            (prefix[1] == "-s" or bool(re.fullmatch("[1-9][0-9]*", prefix[2]))))


def allowed(prefix, args, stdin=None):
    """Closed set of host discovery, binding, screen and status queries."""
    if not prefix or stdin is not None or not args or any(type(a) is not str for a in args):
        return False
    if len(prefix)==1:
        if args in (("devices",),("devices","-l"),("mdns","services")):
            return True
        if len(args)==5 and args[:1]==("-s",) and args[2:]==("shell","getprop","ro.serialno"):
            return bound((*prefix,*args[:2]))
        if len(args)==2 and args[0]=="connect":
            host,_,port=args[1].rpartition(":")
            if not re.fullmatch("[1-9][0-9]{0,4}",port) or int(port)>65535:return False
            try:address=IPv4Address(host)
            except ValueError:return False
            return address.is_private and not (address.is_unspecified or address.is_loopback or address.is_multicast)
        return False
    if not bound(prefix):
        return False
    from . import call_state, hid_control
    if args in (("get-state",),("reconnect",),("shell","getprop","ro.serialno"),("shell","wm","size"),
                ("shell","-T",call_state.QUERY)):
        return True
    # No temporary executable uploads, media queries, arbitrary pipes, Android
    # intents or test-launch exceptions. Use the HID observation vocabulary.
    if args[0] not in ("shell","exec-out") or (len(args)==2 and args[1].startswith("content")):
        return False
    try:hid_control.auxiliary(args,None)
    except (hid_control.HidUnavailable,ValueError,IndexError):return False
    return True


def enforce(prefix,args,stdin=None):
    if not allowed(prefix,tuple(args),stdin):
        raise ObservationOnly
