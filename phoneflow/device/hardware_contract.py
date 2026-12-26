"""M54-A offline protocol contract; no IO, no HID execution or certification."""
from dataclasses import dataclass
from enum import Enum
import math


PROTOCOL_VERSION = 2


class ContractError(ValueError):
    pass


class ReceiptState(str, Enum):
    PREPARED = "prepared"
    DISPATCHED = "dispatched"
    RELEASED = "released"
    UNKNOWN = "unknown"
    REJECTED = "rejected"


@dataclass(frozen=True)
class Context:
    board_id: str
    device_id: str
    boot_id: str
    session_id: str
    generation: int
    protocol: int = PROTOCOL_VERSION

    def __post_init__(self):
        if type(self.protocol) is not int or self.protocol != PROTOCOL_VERSION:
            raise ContractError("unsupported protocol")
        for name in ("board_id", "device_id", "boot_id", "session_id"):
            value = getattr(self, name)
            if type(value) is not str or not value or len(value) > 128:
                raise ContractError("invalid identity")
        if type(self.generation) is not int or self.generation < 1:
            raise ContractError("invalid binding generation")


@dataclass(frozen=True)
class Prepared:
    context: Context
    command_id: str
    board_deadline: float


class ContractSession:
    """Receiver-side simulation tracks one outstanding command.

    The expiry is generated at PREPARE by the receiver monotonic clock, not
    relative to when an EXECUTE frame receives delayed transport. A session
    is finite; exhausted IDs require a new authorized context, never replay.
    """

    def __init__(self, context, clock, *, max_window=2.0, max_commands=64):
        if (type(max_commands) is not int or max_commands < 1
                or not math.isfinite(max_window) or not 0 < max_window <= 10):
            raise ContractError("invalid session bounds")
        self.context = context
        self.clock = clock
        self.window = max_window
        self.limit = max_commands
        self.active = None
        self.states = {}
        self.closed = False

    def prepare(self, context, command_id, *, requested_window=None):
        self._context(context)
        if (type(command_id) is not str or not command_id or len(command_id) > 128
                or self.active is not None or command_id in self.states
                or len(self.states) >= self.limit):
            raise ContractError("command cannot be prepared")
        window = self.window if requested_window is None else requested_window
        if type(window) not in (int, float) or not math.isfinite(window) or not 0 < window <= self.window:
            raise ContractError("invalid preparation window")
        permit = Prepared(context, command_id, self.clock() + window)
        self.active = permit
        self.states[command_id] = ReceiptState.PREPARED
        return permit

    def _context(self, context):
        if self.closed or context != self.context:
            raise ContractError("stale or unauthorized context")

    def execute(self, permit):
        if not isinstance(permit, Prepared):
            raise ContractError("invalid preparation")
        self._context(permit.context)
        if (permit != self.active or
                self.states.get(permit.command_id) != ReceiptState.PREPARED):
            raise ContractError("no current preparation")
        if self.clock() >= permit.board_deadline:
            self.states[permit.command_id] = ReceiptState.REJECTED
            self.active = None
            raise ContractError("preparation expired")
        # A simulated receiver admits once. This is NOT a real HID receipt.
        self.states[permit.command_id] = ReceiptState.DISPATCHED
        return ReceiptState.DISPATCHED

    def release(self, permit, *, confirmed):
        self._context(permit.context)
        if permit != self.active or type(confirmed) is not bool:
            raise ContractError("release is not current")
        state = self.states[permit.command_id]
        if state == ReceiptState.PREPARED:
            result = ReceiptState.REJECTED
        elif state == ReceiptState.DISPATCHED:
            result = ReceiptState.RELEASED if confirmed else ReceiptState.UNKNOWN
        else:
            raise ContractError("invalid release state")
        self.states[permit.command_id] = result
        self.active = None
        if result == ReceiptState.UNKNOWN:
            self.closed = True
        return result

    def cancel(self, context):
        self._context(context)
        result = None
        if self.active is not None:
            result = self.release(self.active, confirmed=False)
        self.closed = True
        return result

    def status(self, command_id):
        return self.states.get(command_id)


def permit_fits_host_deadline(*, ack_received, receiver_window, host_deadline, margin):
    """Conservative upper bound: receiver prepared before host received ACK.

    All values are on the host time axis except the agreed duration. Margin
    covers measured clock-rate uncertainty. Do not send EXECUTE unless the
    latest possible board expiry is earlier than the host action deadline.
    """
    values = (ack_received, receiver_window, host_deadline, margin)
    if any(type(value) not in (int, float) or not math.isfinite(value) for value in values):
        return False
    return receiver_window > 0 and margin > 0 and ack_received + receiver_window + margin < host_deadline