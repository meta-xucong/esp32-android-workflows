"""An enrolled decoder can be selected only for the lifetime of physical text input."""
from contextlib import contextmanager
from hashlib import sha256
import shlex

from .commands import Control, CommandError, UserActionRequired, BudgetExpired
from .ble_navigation import LinkError
from .hid_control import IME, HidUnavailable, guard, require_binding
from .hid_profile import validate_binding
from .adb_observation import observer


def current(phone,control):
    return phone.transport.run(("shell","settings get secure default_input_method"),control).output.strip().decode("ascii")


def _select(phone,link,choice,control):
    if observer(phone):
        raise HidUnavailable("adb_observation_only")
    # ADB only manages the input-method service. No text, clipboard, intent
    # or editor operation is accepted here. Only two enrolled IMEs are legal.
    require_binding(phone,link)
    validate_binding(link)
    if link.get("keyboard")!="managed" or choice not in (IME,link["ime_previous"]):
        raise HidUnavailable("invalid_keyboard")
    serial=phone.transport.run(("shell","getprop ro.serialno"),control).output.strip()
    if sha256(serial).hexdigest()!=link["phone_sha256"]:
        raise HidUnavailable("wrong_phone")
    phone.transport.run(("shell",shlex.join(("ime","set",choice))),control)
    if current(phone,control)!=choice:
        raise HidUnavailable("ime_change_failed")


def restore(phone,link):
    # A stop can interrupt a frame. Only undo our own IME selection, using
    # the same bound transport and a bounded cleanup budget.
    cleanup=Control(run_timeout=6,call_timeout=3)
    if current(phone,cleanup)==IME:
        _select(phone,link,link["ime_previous"],cleanup)


@contextmanager
def selected_decoder(phone,link):
    guard(phone)
    phone.guard_call(force=True)
    if getattr(phone,"cast_only",False) is True:
        # Cast exposes decoder readiness, never an IME administration port.
        # Reuse the scoped STATE read from guard_call; no switch on exit.
        require_binding(phone,link)
        if phone.state().get("decoder") is not True:
            raise HidUnavailable("physical_ime_not_selected")
        yield False
        return
    before=current(phone,phone.control)
    if observer(phone):
        if before!=IME:raise HidUnavailable("physical_ime_not_selected")
        yield False
        return
    if before not in (link["ime_previous"],IME):
        raise HidUnavailable("keyboard_changed")
    try:
        if before!=IME:
            _select(phone,link,IME,phone.control)
            phone.pause(.32)
        yield before!=IME
    finally:
        try:
            restore(phone,link)
        except (OSError,ValueError,CommandError,UserActionRequired,BudgetExpired,LinkError):
            # Do not turn a successful or uncertain commit into a replay.
            phone.control.metrics["hid_ime_restore_pending"]+=1
