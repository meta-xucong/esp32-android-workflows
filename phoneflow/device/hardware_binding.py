"""M54 production binding and migration contract; not a pairing API.

No caller-supplied proof enables the bench firmware as production input.
The record describes a reviewed registration and rejects stale context.
"""
from dataclasses import dataclass
from .input_port import ADB_COMPAT, HARDWARE, execution_mode, mode_generation
from .hardware_capabilities import production_hardware_ready


@dataclass(frozen=True)
class Binding:
    device_id: str
    board_id: str
    paired_identity: str
    firmware: str
    generation: int

    def __post_init__(self):
        for value in (self.device_id, self.board_id, self.paired_identity, self.firmware):
            if type(value) is not str or not value or len(value) > 128:
                raise ValueError("invalid physical binding")
        if type(self.generation) is not int or self.generation < 1:
            raise ValueError("invalid binding generation")

    def matches(self, current):
        return type(current) is Binding and self == current


def propose_mode(*, current, desired, expected_mode, current_generation, expected_generation, stopped):
    """Validate an explicit per-device mode change before any config write.

    No file write occurs here. Production hardware cannot be advertised as
    ready until an actual certified executor exists; pending is safe.
    """
    current = execution_mode({"input_mode":current})
    desired = execution_mode({"input_mode":desired})
    if stopped is not True or current != expected_mode:
        raise ValueError("stop and refresh before changing input modes")
    if (type(current_generation) is not int or current_generation < 1
            or type(expected_generation) is not int
            or expected_generation != current_generation):
        raise ValueError("stale hardware binding generation")
    return {"mode":desired,"generation":current_generation+int(current!=desired),
            "ready":desired==ADB_COMPAT or production_hardware_ready(),
            "resume":False}



def plan_control_scope(settings):
    """Freeze mode/generation for new plans and keep unchanged legacy specs.

    Pending hardware cannot create or re-enable a production plan. Once a
    user changes mode and increments generation, even switching back cannot
    resurrect the prior frozen plan or reuse its authorization.
    """
    device=settings.get("device",{})
    mode=execution_mode(device)
    generation=mode_generation(device)
    if mode==HARDWARE:
        raise ValueError("硬件输入尚未认证，请暂停计划")
    if generation==1:
        return {}
    return {"input_control":{"mode":mode,"generation":generation}}