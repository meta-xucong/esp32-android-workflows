"""USB control for an enrolled S3 BLE peripheral. Only named navigation reports."""
from contextlib import contextmanager, ExitStack
from hashlib import sha256
import json
import re
import secrets
import time

MOTIONS = ("move", "scroll", "tab", "down", "page", "f8")
V2_FIELDS = "resume held bonds conn auth mode err dc restore cached".split()

# These failures precede submission. Uncertain, refusals, physical stops,
# identity mismatches and out-of-order receipts never belong to this set.
RECOVERABLE = frozenset(("no_board","no_reply","connection_timeout","disconnected",
    "connection_changed","resume_failed","input_identity_missing","bond_unavailable",
    "not_subscribed","no_restored_hid","serial_unavailable"))


class LinkError(RuntimeError):
    """The board cannot accept this action. Nothing may fall back to ADB."""


class Uncertain(LinkError):
    """The action may be in flight. Never repeat the report."""


@contextmanager
def serial_link(port):
    import serial
    from serial.tools import list_ports
    if not any(p.device == port and (p.vid, p.pid) == (0x303a, 0x1001)
               for p in list_ports.comports()):
        raise LinkError("no_board")
    wire = serial.Serial(port=None, baudrate=115200, timeout=.04, write_timeout=.4)
    wire.dtr = wire.rts = False
    wire.port = port
    try:
        wire.open()
        yield wire
    finally:
        wire.close()


def relocated_port(ports,expected):
    """S3 native USB exposes the MAC in network order. Never probe neighbours."""
    eligible=[]
    for item in ports:
        if (item.vid,item.pid)!=(0x303a,0x1001) or not re.fullmatch(r"COM[1-9]\d{0,3}",item.device):
            continue
        address=re.sub("[:-]","",item.serial_number or "")
        if re.fullmatch("[0-9a-fA-F]{12}",address):
            board=bytes.fromhex(address)[::-1].hex()
            if fingerprint({"board":board})==expected:
                eligible.append(item.device)
    return eligible[0] if len(eligible)==1 else None


@contextmanager
def bound_link(link):
    if "peer" in link:
        from .fleet_wire import routed
        with routed(link) as wire:yield wire
        return
    with physical_link(link) as wire:yield wire


@contextmanager
def physical_link(link):
    """Relocate only before opening. Never re-enter a caller after a write."""
    if "peer" in link:
        # COM numbers can swap when several S3 boards are replugged.
        from serial.tools import list_ports
        port=relocated_port(list_ports.comports(),link["board_sha256"])
        if not port:raise LinkError("no_board")
        with serial_link(port) as wire:yield wire
        return
    with ExitStack() as stack:
        try:
            wire=stack.enter_context(serial_link(link["port"]))
        except (LinkError,OSError) as exc:
            if isinstance(exc,LinkError) and str(exc)!="no_board":raise
            from serial.tools import list_ports
            port=relocated_port(list_ports.comports(),link["board_sha256"])
            if not port or port==link["port"]:
                raise LinkError("no_board" if isinstance(exc,LinkError) else "serial_unavailable") from None
            wire=stack.enter_context(serial_link(port))
        yield wire


def _unique(fields):
    parsed = dict(fields)
    if len(parsed) != len(fields):
        raise ValueError("duplicate field")
    return parsed


def _exchange(wire, line, accepts, timeout=1.3, *, receipt=None, guard=None, grace=.65):
    from .fleet_wire import FleetWire
    if isinstance(wire,FleetWire):
        return wire.exchange(line,accepts,timeout,receipt,guard)
    deadline = time.monotonic() + timeout
    data = (line + "\n").encode("ascii")
    if wire.write(data) != len(data):
        raise LinkError("short_write")
    pending = bytearray()
    # With HWCDC a short result may remain in the TX FIFO until another
    # transfer. After a read timeout, wake USB once with a read-only query.
    # Never infer acceptance from that query, resend a motion or throw away a
    # partial frame. Only the correlated result below can satisfy the request.
    wake = deadline - timeout + grace if receipt or line.startswith("nav do ") else None
    while time.monotonic() < deadline:
        if guard:
            try:
                guard()
            except Exception as exc:
                # Abort a long gesture. A partial press remains uncertain.
                try:
                    wire.write(b"!\n")
                except OSError:
                    pass
                raise Uncertain("interrupted_after_write") from exc
        chunk = wire.read(max(1, min(512, wire.in_waiting)))
        if not chunk:
            if wake is not None and time.monotonic() >= wake:
                wake = None
                if receipt:
                    probe = f"nav receipt {receipt[0]} {receipt[1]} {receipt[2]}\n".encode("ascii")
                else:
                    probe = f"nav status {secrets.randbelow(0xffffffff) + 1}\n".encode("ascii")
                if wire.write(probe) != len(probe):
                    raise LinkError("short_write")
            continue
        pending.extend(chunk)
        if len(pending) > 2048:
            raise LinkError("bad_frame")
        while b"\n" in pending:
            record, _, pending = pending.partition(b"\n")
            try:
                obj = json.loads(record, object_pairs_hook=_unique)
            except (UnicodeError, ValueError, RecursionError):
                continue
            if isinstance(obj, dict) and accepts(obj):
                return obj
    raise LinkError("no_reply")


def status(wire,*,discovery=False):
    # ESP32-S3 HWCDC can hold a reply ending exactly on a 64-byte packet
    # boundary (320 bytes on the multi-phone firmware). For the one allowed
    # read-only retry, shift the JSON length and ignore any late first reply.
    # These are query correlations, never the board's operation tickets.
    for attempt in range(2):
        query = (1_000_000_000 + secrets.randbelow(3_294_967_296) if attempt
                 else 100_000 + secrets.randbelow(900_000))
        try:
            state = _exchange(wire, f"nav status {query}", lambda r:
                              (r.get("type") == "nav" or discovery and r.get("type")=="fleet") and type(r.get("query")) is int
                              and r["query"] == query,timeout=1.3 if attempt else .20)
            break
        except LinkError as exc:
            if attempt or str(exc) != "no_reply":
                raise
    if discovery and state.get("type")=="fleet":
        if (state.get("v")!=4 or state.get("slots")!=2 or type(state.get("bonds"))!=int
                or not re.fullmatch("[0-9a-f]{12}",str(state.get("board","")))):
            raise LinkError("invalid_state")
        return state
    fields = "v boot window ttl link paired adv mouse keys mw kw count ticket".split()
    if state.get("v") in (2, 3):
        fields += V2_FIELDS
    if state.get("v") == 3:
        fields.append("consumer")
        if state.get("ext")==1:fields.append("ext")
        if state.get("ext")==1 and state.get("corners")==1:fields.append("corners")
        if "corners" in fields and state.get("rapid")==1:fields.append("rapid")
        if "rapid" in fields and state.get("guided")==1:fields.append("guided")
        if "guided" in fields and "aim" in state:fields.append("aim")
    routed = state.get("v")==3 and state.get("ext")==1 and type(state.get("bonds")) is int and 1<=state["bonds"]<=8
    if (set(state) != {*fields, "type", "query", "board"}
            or not all(type(state.get(k)) is int and 0 <= state[k] <= 0xffffffff for k in fields)
            or state["v"] not in (1, 2, 3) or not state["boot"]
            or state.get("consumer", 0) > 2
            or (state.get("aim") and (state["ticket"] or not state["count"] or not state["window"]
                or not state["paired"] or not state["link"] or state["held"] or state["adv"]))
            or (state["v"] == 1 and state["count"] > 24)
            or any(state.get(k, 0) > 1 for k in ("adv", "paired", "mouse", "keys", "held", "cached"))
            or (state.get("resume") and (state["window"] or state["held"] or (state["bonds"] != 1 and not routed)
                                       or state["adv"] or state["ticket"] or state["paired"]))
            or ((state.get("restore") or state.get("cached")) and
                (not state["paired"] or not state["window"] or not state["link"] or state["adv"]
                 or state["held"] or (state["bonds"] != 1 and not routed) or state["keys"] or state["mouse"]
                 or state["restore"] and (state["cached"] or state["ticket"])))
            or state["ttl"] > 600000
            or not isinstance(state.get("board"), str)
            or not re.fullmatch("[0-9a-f]{12}", state["board"])
            or state["board"] in {"000000000000", "ffffffffffff"}):
        raise LinkError("invalid_state")
    return state


def fingerprint(state):
    return sha256(state["board"].encode("ascii")).hexdigest()


def address(state):
    # Public BLE address on this S3 configuration. The efuse value is little endian.
    base = int.from_bytes(bytes.fromhex(state["board"]), "little")
    return ":".join(f"{b:02X}" for b in (base + 1).to_bytes(6, "big"))


def check_board(state, expected):
    if fingerprint(state) != expected:
        raise LinkError("wrong_board")
    if state.get("held"):
        raise LinkError("physical_stop")


def session(state, expected):
    check_board(state, expected)
    if not state["window"] or not state["ttl"]:
        raise LinkError("boot_required" if state["v"] == 1 else "disconnected")
    fresh = state["mw"] and state["kw"] and state["mouse"] and state["keys"]
    if (not state["link"] or state["adv"] or not state["paired"]
            or not (fresh or state.get("cached"))):
        raise LinkError("not_subscribed")
    return tuple(state[k] for k in ("v", "boot", "window", "link", "mw", "kw")) + (state.get("cached", 0),)


def connect(wire, state, expected, *, bonded, guard, pause, restored=None, peer_tag=None):
    """Open one existing bond on demand. No motion is queued or retried here."""
    check_board(state, expected)
    if state["v"] == 1 or state.get("cached") or state["paired"] and state["mouse"] and state["keys"]:
        return state, session(state, expected)
    version, boot = state["v"], state["boot"]
    if not state["window"]:
        # The stack can discard a stale bond after a failed authentication.
        # The remaining record need not be the phone that requested this retry.
        targeted=version==3 and state.get("ext")==1
        if targeted and (not 1<=state["bonds"]<=8 or not callable(peer_tag)):
            raise LinkError("bond_unavailable")
        if not targeted and state["bonds"]!=1:
            raise LinkError("single_bond_required")
        if not state["resume"] or not bonded(address(state)):
            raise LinkError("bond_unavailable")
        if targeted:
            tag=peer_tag()
            if not isinstance(tag,str) or not re.fullmatch("[a-f0-9]{24}",tag):
                raise LinkError("bond_unavailable")
            request=f"nav target {boot} {state['resume']} {tag}\n".encode("ascii")
        else:
            request = f"nav resume {boot} {state['resume']}\n".encode("ascii")
        guard()
        if wire.write(request) != len(request):
            raise LinkError("short_write")
    # Opening a radio link is asynchronous. Only status requests during this wait.
    until = time.monotonic() + 15
    window = state["window"]
    requested = False
    while time.monotonic() < until:
        pause(.35)
        guard()
        state = status(wire)
        check_board(state, expected)
        if (state["v"] != version or state["boot"] != boot
                or window and state["window"] != window):
            raise LinkError("connection_changed")
        window = state["window"]
        if not window:
            raise LinkError("resume_failed")
        if state.get("cached") or state["paired"] and state["mouse"] and state["keys"]:
            return state, session(state, expected)
        if state["restore"] and not requested:
            if restored is None or not restored(address(state)):
                raise LinkError("no_restored_hid")
            request = f"nav restore {boot} {window} {state['restore']}\n".encode("ascii")
            guard()
            if wire.write(request) != len(request):
                raise LinkError("short_write")
            requested = True
    raise LinkError("connection_timeout")


def send(wire, state, action, expected_board, expected_session, guard):
    if (action not in MOTIONS or session(state, expected_board) != expected_session
            or not state["ticket"] or state["count"] >= (24 if state["v"] == 1 else 0xffffffff)):
        raise LinkError("no_permit")
    seq = state["count"] + 1
    boot, window = state["boot"], state["window"]
    request = f"nav do {boot} {window} {state['ticket']} {seq} {action}"
    return _dispatch(wire, state, request, action, guard)


def gesture(wire, state, operation, expected_board, expected_session, guard, *, trim=None):
    from .hid_profile import Operation, TRIM_LIMIT
    if (type(operation) is Operation and operation.guided and operation.name=="point"
            and not state["ticket"] and state.get("aim")):
        state=dict(state,ticket=state["aim"])
    if (type(operation) is not Operation or state["v"] != 3
            or session(state, expected_board) != expected_session
            or not state["ticket"] or state["count"] == 0xffffffff):
        raise LinkError("no_hid_permit")
    if operation.fine and state.get("ext")!=1:
        raise LinkError("precision_firmware_required")
    if operation.corners and state.get("corners")!=1:
        raise LinkError("corner_firmware_required")
    if operation.rapid and state.get("rapid")!=1:
        raise LinkError("rapid_firmware_required")
    if operation.guided and state.get("guided")!=1:
        raise LinkError("guided_firmware_required")
    suffix=""
    if operation.guided and operation.name!="point":
        if (type(trim) is not tuple or len(trim)!=2 or
                not all(type(v) is int and abs(v)<=TRIM_LIMIT for v in trim)):
            raise LinkError("invalid_correction")
        suffix=f",{trim[0]},{trim[1]}"
    elif trim is not None:
        raise LinkError("invalid_correction")
    if operation.consumer and not state["consumer"]:
        raise LinkError("consumer_unavailable")
    request = (f"nav act {state['boot']} {state['window']} {state['ticket']} "
               f"{state['count'] + 1} {operation.name} {operation.payload}{suffix}")
    return _dispatch(wire, state, request, operation.name, guard, grace=operation.grace)


def _dispatch(wire, state, request, action, guard, *, grace=.65):
    from .hid_progress import ACTIVE
    import sqlite3
    seq = state["count"] + 1
    boot, window = state["boot"], state["window"]
    guard()
    cursor = ACTIVE.get()
    if cursor is not None:
        cursor.reserve(action)
    options = ({"receipt": (boot, window, seq), "guard": guard, "grace": grace}
               if state["v"] == 3 else {})
    refusal = {"type": "refused"}
    if state["v"] == 3:
        refusal.update(boot=boot, window=window, seq=seq)

    def matches(row):
        if row.get("type") not in ("result", "refused"):
            return False
        if state["v"] < 3:
            return True
        return all(type(row.get(k)) is int and row[k] == refusal[k] for k in ("boot", "window", "seq"))

    try:
        # A report can arrive on the phone before the Windows USB read completes.
        # Allow a longer read of this one reply. The command is never reissued.
        answer = _exchange(wire, request, matches, timeout=max(3.0, grace + 1.8), **options)
    except (LinkError, OSError) as exc:
        raise Uncertain(str(exc) if isinstance(exc, LinkError) else "serial_error") from exc
    if answer == refusal:
        if cursor is not None:
            cursor.finish(refused=True)
        raise LinkError("refused")
    if (any(type(answer.get(k)) is not int for k in ("boot", "window", "seq", "accepted"))
            or answer != dict(type="result", boot=boot, window=window, seq=seq, op=action, accepted=1)):
        raise Uncertain("inconsistent_reply")
    if cursor is not None:
        try:
            cursor.finish()
        except sqlite3.Error as exc:
            raise Uncertain("progress_unavailable") from exc
    return {"action": action, "sequence": seq, "board_accepted": True}
