"""M54-A: explicit input modes. No hardware action is implemented or certified."""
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


def mode_options(settings):
    # Preserve the signature for previously configured ADB profiles and test
    # doubles. Explicit hardware propagates at every real construction site.
    mode = execution_mode(settings["device"])
    return {"input_mode": mode} if mode != ADB_COMPAT else {}


def require_input_ready(settings):
    if execution_mode(settings["device"]) == HARDWARE:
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
    The older explicit compatibility mode retains existing behavior.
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
