"""Bounded explicit HOME observation for a read-only goal, never replay a key."""
import re

from .commands import CommandError, PhoneCallActive, PhoneCallStateUnknown, PhoneOwnerActive, PhoneOwnerObserve

from .foreground_focus import _COMPONENT,normalize,current_focus,default_display_focus,observed_default_focus


def home_target(phone):
    """Resolve the user's currently selected normal HOME, not any launcher-like app."""
    try:
        if getattr(phone,"cast_only",False) is True:
            from .hid_launcher import canonical
            # The authenticated cast only identifies the primary user.
            state=phone.state()
            home=canonical(phone.home())
            if not home or not state["primary"] or home[0]=="android":return None
            if any(x in home[1].lower() for x in ("resolveractivity","chooseractivity")):return None
            return b"0",home[0].encode("ascii"),home[1].encode("ascii")
        user = phone.shell("am", "get-current-user").strip()
        if not re.fullmatch(rb"[0-9]+", user):
            return None
        raw = phone.shell("cmd", "package", "resolve-activity", "--brief", "--user", user.decode("ascii"),
                          "-a", "android.intent.action.MAIN", "-c", "android.intent.category.HOME")
    except (PhoneCallActive,PhoneCallStateUnknown,PhoneOwnerActive,PhoneOwnerObserve):
        raise
    except CommandError:
        return None
    choices = [re.fullmatch(_COMPONENT, x.strip()) for x in raw.splitlines()]
    exact = [m.groups() for m in choices if m]
    if len(exact) != 1:
        return None
    package, activity = normalize(*exact[0])
    if package == b"android" or any(x in activity.lower() for x in (b"resolveractivity", b"chooseractivity")):
        return None
    return user, package, activity


def send_home_once(phone, expected, original_package, *, confirm_empty):
    """Caller must confirm the authorized empty list immediately pre-dispatch.

    A successful command is not a successful exit. A bounded read-only
    follow-up can verify transition to the exact current user's default HOME.
    Never dispatch a second key or navigate a different foreground app.
    """
    original=original_package.encode("ascii")
    if expected is None or expected[1] == original or not callable(confirm_empty):
        return False
    def guard():
        phone.guard_call(force=True)
        if getattr(phone, "owner_state", None) is not None:
            phone.owner_state.guard(phone.owner_stamp)
    try:
        guard()
        before=observed_default_focus(phone)
        guard()
        # Do not issue HOME if the owner already left or an overlay appeared.
        if before is None or before[:2]!=(expected[0],original):return False
        if confirm_empty() is not True:return False
        guard()
        from .hid_control import controller
        from .human_priority import APPS
        platform=next((k for k,v in APPS.items() if v==original_package),None)
        if controller(phone) and platform in ("xhs","douyin"):
            # The same HID fallback is only possible after a pre-dispatch refusal.
            from ..adapters.hid_navigation import park_inbox
            park_inbox(phone,platform)
        else:
            phone.key("HOME")
        for index in range(3):
            guard()
            found = observed_default_focus(phone)
            guard()
            if found == expected:
                return True
            if found is not None and found[:2]!=(expected[0],original):
                return False
            if index < 2:
                phone.pause(.2)
    except (PhoneCallActive,PhoneCallStateUnknown,PhoneOwnerActive,PhoneOwnerObserve):
        raise
    except CommandError:
        return False
    return False
