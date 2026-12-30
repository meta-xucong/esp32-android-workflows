"""Legacy configuration and neutral lab modes. Real input is always via ESP32.

ADB_COMPAT is a persisted format identifier, never authorization to write
through an ADB transport. Offline scripted transports use the old vocabulary.
"""
from dataclasses import dataclass

from .commands import CommandError

ADB_COMPAT = "adb_compat"
HARDWARE = "hardware"


class CapabilityUnavailable(CommandError):
    """The selected physical execution capability is not certified."""


def execution_mode(device):
    value = device.get("input_mode", ADB_COMPAT)
    if type(value) is not str or value not in (ADB_COMPAT, HARDWARE):
        raise ValueError("无效的手机控制模式")
    return value


def mode_generation(device):
    value = device.get("input_generation", 1)
    if type(value) is not int or value < 1:
        raise ValueError("无效的手机控制代际")
    return value


def input_scope(settings):
    """Freeze the actual controller, not just the legacy configuration selector."""
    device=settings["device"]
    mode=execution_mode(device)
    generation=mode_generation(device)
    if "ble_navigation" in settings and mode!=HARDWARE:
        from .hid_profile import binding_scope
        from .ble_navigation import LinkError
        try:
            hardware=binding_scope(settings)
        except LinkError as exc:
            raise ValueError("invalid ESP32 binding") from exc
        return {"mode":"esp32","generation":generation,**hardware}
    return {"mode":mode,"generation":generation}


def valid_scope(scope):
    if (type(scope) is not dict or type(scope.get("generation")) is not int
            or scope["generation"]<1 or type(scope.get("mode")) is not str):
        return False
    if scope["mode"]=="esp32":
        import re
        return (set(scope)=={"mode","generation","hid_profile"} and type(scope["hid_profile"]) is str
                and re.fullmatch("[0-9a-f]{64}",scope["hid_profile"]) is not None)
    return set(scope)=={"mode","generation"} and scope["mode"] in (ADB_COMPAT,HARDWARE)


def mode_options(settings):
    # Preserve the legacy configuration signature for existing profiles.
    mode = execution_mode(settings["device"])
    return {"input_mode": mode} if mode != ADB_COMPAT else {}


def require_input_ready(settings):
    if execution_mode(settings.get("device",{})) == HARDWARE:
        raise CapabilityUnavailable("硬件输入尚未认证")


@dataclass(frozen=True)
class InputPort:
    mode: str

    def __post_init__(self):
        execution_mode({"input_mode": self.mode})

    @property
    def ready(self):
        return self.mode == ADB_COMPAT

    def execute(self, send, args, *, stdin=None):
        if not self.ready:
            raise CapabilityUnavailable("硬件输入尚未认证")
        return send(args, stdin=stdin)


@dataclass(frozen=True)
class ObservationPort:
    """Exact observed commands in the pending hardware mode only.

    Do not add arbitrary shell, caller-selected helpers, or stdin.
    The physical observer applies its closed read-only policy in every mode.
    """

    def validate(self, args, stdin):
        from . import screen, human_priority, call_state
        import shlex

        fixed = {
            ("get-state",),
            ("shell", "dumpsys window"),
            ("shell", "dumpsys input_method"),
            ("shell", "true"),
            ("shell", "-T", screen.STATE),
            ("shell", "-T", screen.FOCUS),
            ("shell", "-T", call_state.QUERY),
            ("shell", "-tt", "uiautomator dump /dev/tty"),
            ("exec-out", "screencap", "-p"),
            ("shell", shlex.join(("sh", "-c", human_priority.FOCUS_QUERY))),
            ("shell", shlex.join(("sh", "-c", human_priority.TOUCH_QUERY))),
            ("shell", shlex.join(("sh", "-c", "dumpsys input | grep -m1 'TouchStates:'"))),
        }
        if stdin is not None or tuple(args) not in fixed:
            raise CapabilityUnavailable("硬件模式不允许未经分类的 ADB 操作")
