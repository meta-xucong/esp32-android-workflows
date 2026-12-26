"""Explicit M54-B laboratory handshake. Never imported by production routing.

An Exchange implementation is provided by the isolated bench harness; this
module neither opens COM ports nor performs pairing. The only firmware action
is the fixed test report, not general input. Unknown delivery is never retried.
"""
from dataclasses import dataclass
import json
import re
import secrets

from .hardware_contract import permit_fits_host_deadline


class BenchError(ValueError):
    pass


def unique(items):
    result = {}
    for key, value in items:
        if key in result:
            raise BenchError("duplicate reply field")
        result[key] = value
    return result


def parse(raw, *, fields):
    if not isinstance(raw, bytes) or not 1 <= len(raw) <= 512:
        raise BenchError("invalid bench reply")
    try:
        value = json.loads(raw, object_pairs_hook=unique)
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise BenchError("invalid bench reply") from exc
    if type(value) is not dict or set(value) != fields:
        raise BenchError("unexpected bench fields")
    if type(value["v"]) is not int or value["v"] != 2 or value["certified"] is not False:
        raise BenchError("not an uncertified v2 bench")
    return value


BENCH_PROFILES = {"keyboard":"phoneflow-hid-bench", "pointer":"phoneflow-pointer-bench"}

INFO_FIELDS = {"v", "firmware", "board", "boot", "session", "generation", "paired", "state", "certified"}
RECEIPT_FIELDS = {"v", "board", "boot", "session", "generation", "state", "command", "certified"}


BOOT_FIELDS = {"v", "diagnostic", "stage", "certified"}
BOOT_STAGES = frozenset({
    "serial_ready", "ble_initialized", "ble_unavailable",
    "server_created", "server_unavailable", "hid_created", "input_unavailable",
    "service_start_returned", "advertising_unavailable", "ready", "watchdog_unavailable",
})


def boot_stage(raw):
    """Diagnostic only, never an identity, authorization or action receipt."""
    try:
        value = parse(raw, fields=BOOT_FIELDS)
    except BenchError:
        return None
    if value["diagnostic"] != "boot_stage" or type(value["stage"]) is not str or value["stage"] not in BOOT_STAGES:
        return None
    return value["stage"]


@dataclass(frozen=True)
class Identity:
    board: str
    boot: str
    session: str
    generation: int

    @classmethod
    def from_info(cls, value):
        board, boot, session, generation = (value[k] for k in ("board", "boot", "session", "generation"))
        for data, length in ((board, 12), (boot, 8), (session, 8)):
            if type(data) is not str or not re.fullmatch("[0-9a-f]{%s}" % length, data) or not int(data, 16):
                raise BenchError("invalid bench identity")
        if type(generation) is not int or generation != 1:
            raise BenchError("unknown bench generation")
        return cls(board, boot, session, generation)

    def frame(self, operation, command, window=None):
        fields = ["v2", operation, self.board, self.boot, self.session, str(self.generation), command]
        if window is not None:
            fields.append(str(window))
        return (" ".join(fields) + "\n").encode("ascii")


def require_visibility(guard, phase):
    """A supplied neutral-page witness must explicitly attest this instant."""
    if guard is None:
        return
    try:
        ok = guard(phase)
    except Exception:
        raise BenchError("neutral page visibility unavailable") from None
    if ok is not True:
        raise BenchError("neutral page visibility lost")


def probe(exchange, *, expected_board, authorized, clock, deadline, margin=0.1, window_ms=600, expected_identity=None, expected_firmware=BENCH_PROFILES['keyboard'], guard=None, trace=None):
    """One isolated, physically armed test. Return unknown after any execute.

    Caller explicitly approves this specific board and checks the isolated
    test-page pairing in person. The board additionally requires a physical
    button consent. No autonomous request or retry is authorized.
    """
    if expected_firmware not in BENCH_PROFILES.values() or authorized is not True or type(window_ms) is not int or not 1 <= window_ms <= 1500:
        raise BenchError("bench operation not explicitly authorized")
    if trace is not None and type(trace) is not list:raise BenchError("invalid anonymous timing trace")
    def record(stage, **values):
        if trace is not None:
            trace.append({"stage":stage,**{k:round(v*1000,1) for k,v in values.items()}})
    start=clock()
    require_visibility(guard, "probe-info-before")
    record("info_before",elapsed_ms=clock()-start)
    if clock() >= deadline:
        raise BenchError("host deadline elapsed")
    start=clock()
    info = parse(exchange(b"v2 info\n", max(0, deadline-clock())), fields=INFO_FIELDS)
    record("info_serial",elapsed_ms=clock()-start)
    start=clock()
    require_visibility(guard, "probe-info-after")
    record("info_after",elapsed_ms=clock()-start)
    identity = Identity.from_info(info)
    if expected_identity is not None and identity != expected_identity:
        raise BenchError("physical authorization changed")
    if (identity.board != expected_board or info["firmware"] != expected_firmware
            or info["paired"] is not True or info["state"] != "armed"):
        raise BenchError("bench identity or physical consent missing")
    token = secrets.token_hex(4)
    if token == "00000000":
        raise BenchError("retry only with new physical consent")
    window = window_ms / 1000

    def send(op, *, prepared=False):
        raw = exchange(identity.frame(op, token, window_ms if prepared else None), max(0, deadline-clock()))
        value = parse(raw, fields=RECEIPT_FIELDS)
        if Identity.from_info(value) != identity or value["command"] != token:
            raise BenchError("wrong receipt identity")
        return value["state"]

    start=clock()
    require_visibility(guard, "prepare")
    record("prepare_visibility",elapsed_ms=clock()-start)
    prepared_at = clock()
    if prepared_at + window + margin >= deadline:
        raise BenchError("insufficient host time")
    if send("prepare", prepared=True) != "prepared":
        raise BenchError("preparation not accepted")
    ack_received = clock()
    record("prepare_ack",elapsed_ms=ack_received-prepared_at,arm_remaining_ms=deadline-ack_received)
    if not permit_fits_host_deadline(ack_received=ack_received, receiver_window=window, host_deadline=deadline, margin=margin):
        record("not_dispatched_arm_budget",arm_remaining_ms=deadline-ack_received)
        # Do not submit; receiver independently expires this preparation.
        return "not_dispatched"
    start=clock()
    require_visibility(guard, "execute")
    record("execute_visibility",elapsed_ms=clock()-start,permit_elapsed_ms=clock()-prepared_at)
    # The receiver starts its short permit no earlier than the PREPARE
    # send. Guard latency must never make the host assume that permit is
    # still live; the board also expires it independently.
    if clock() + margin >= min(prepared_at + window, deadline):
        record("not_dispatched_prepared_window",permit_elapsed_ms=clock()-prepared_at,arm_remaining_ms=deadline-clock())
        return "not_dispatched"
    try:
        record("execute_attempt",permit_elapsed_ms=clock()-prepared_at)
        receipt=send("execute")
        record("execute_receipt_"+(receipt if type(receipt) is str and receipt in ("dispatched","unknown","rejected") else "unrecognized"))
    except Exception:
        record("execute_receipt_unavailable")
        # Never retry an execute, even if no receipt arrived or transport failed.
        return "unknown"
    return "unknown"
