"""Bounded serial trigger v1. Device I/O never runs on the reader thread."""

import json
import re
import time
import tomllib
from collections import Counter, deque
from copy import deepcopy
from contextlib import closing, suppress
from threading import Event, Thread
from uuid import uuid4

from . import entry
from .catalog import presets_for
from .storage import open_store
from .templates import RequestError

BUTTON_PRESETS = frozenset(presets_for("esp32"))

MAX_FRAME = 512
DEBOUNCE_S = .055

# Keep the decision in the same write transaction as the existing event claim.
# Stop frames can arrive out of order and are matched to an exact worker below.
_CLAIM = """
    INSERT OR IGNORE INTO button_events(source,boot,seq)
    SELECT :source, :boot, :seq
    WHERE :stop OR (
        NOT EXISTS (SELECT 1 FROM button_events
                    WHERE source=:source AND boot=:boot AND seq>:seq)
        AND NOT EXISTS (SELECT 1 FROM button_boots
                        WHERE source=:source AND boot=:boot AND position <
                        (SELECT max(position) FROM button_boots WHERE source=:source))
    )
"""


class TriggerDisabled(Exception):
    pass


class BoardUnavailable(Exception):
    pass


class Frames:
    """Read fragmented UTF-8 lines. Drop an oversize line through its next delimiter."""

    def __init__(self):
        self.buf = bytearray()
        self.overflow = False

    def feed(self, chunk):
        for byte in chunk:
            if byte == 10:
                if self.buf and not self.overflow:
                    try:
                        yield json.loads(self.buf.decode("utf-8"))
                    except (UnicodeError, ValueError, RecursionError):
                        yield None
                elif self.overflow:
                    yield None
                self.buf.clear()
                self.overflow = False
            elif len(self.buf) >= MAX_FRAME:
                self.overflow = True
            elif not self.overflow:
                self.buf.append(byte)


def valid(message):
    if not isinstance(message, dict) or message.get("origin") != "button":
        return False
    if type(message.get("v")) is not int or message["v"] != 1:
        return False
    boot, seq = message.get("boot"), message.get("seq")
    if not isinstance(boot, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", boot):
        return False
    if type(seq) is not int or not 0 <= seq <= 0xFFFFFFFF:
        return False
    keys = {"v", "event", "origin", "boot", "seq"}
    if message.get("event") == "start":
        return message.keys() == keys | {"workflow"} and isinstance(message["workflow"], str)
    start = message.get("start_seq")
    return (message.get("event") == "stop" and message.keys() == keys | {"start_seq"}
            and type(start) is int and 0 <= start < seq)


class Buttons:
    def __init__(self, store, source, preset, launch, *, profile=None, pulse=None,profile_loader=None):
        if preset not in BUTTON_PRESETS:
            raise ValueError("Unknown preset")
        self.db, self.source = store.db, source
        self.preset, self.launch = preset, launch
        self.profile_record=profile
        self.profile_loader=profile_loader
        self.routing=(profile or {}).get("routing")
        self.active_routing=None
        self.batch=None
        self.profile = profile if profile and profile["enabled"] else None
        self.slots = tuple(self.profile["slots"]) if self.profile else (preset,)
        self.position = 0
        self.pending = None
        self.last_press = self.stop_alias = self.busy_window = None
        self.active = None
        self.pulse, self.link, self.run_id = pulse, "idle", None
        self.blocked = False
        self.worker = self.key = self.cancel = None
        self.counts = Counter()
        self.recent = deque(maxlen=8)
        self.last = None

    def refresh_profile(self):
        """Reload only between physical gestures and batches, never during one."""
        if not self.profile_loader or self.pending or (self.worker and self.worker.is_alive()):
            return True
        try:new=self.profile_loader()
        except (OSError,ValueError,TypeError,KeyError,RequestError):
            self.counts["profile_unavailable"]+=1;return False
        if new==self.profile_record:return True
        old=self.selected
        self.profile_record=new
        self.routing=(new or {}).get("routing")
        self.profile=new if new and new["enabled"] else None
        self.slots=tuple(self.profile["slots"]) if self.profile else (self.preset,)
        self.position=self.slots.index(old) if old in self.slots else 0
        self.last_press=self.stop_alias=self.busy_window=None
        return True

    @property
    def selected(self):
        return self.slots[self.position]

    def report(self, link=None):
        if link is not None:
            self.link = link
        if not self.pulse:
            return
        busy = self.worker and self.worker.is_alive()
        state = (self.last or {}).get("status", "idle")
        if self.pending:
            state = "waiting"
        if busy:
            state = "stop_requested" if self.cancel.is_set() or (self.batch and self.batch.stopping()) else "busy" if self.blocked else "running"
        route={"routing_mode":self.routing["mode"],"targets":[t["alias"] for t in self.routing["targets"]]} if self.routing else {}
        if self.batch is not None:route.update(batch_id=self.batch.batch_id,children=self.batch.state())
        self.pulse(dict(link=self.link, state=state, enabled=bool(self.profile), workflow=self.preset,
                        slots=list(self.slots), selected=self.selected, active=self.active,
                        run_id=self.run_id if busy else (self.last or {}).get("run_id"),
                        events=dict(self.counts),**route))

    def _work(self, choice, cancel):
        try:
            self.last = self.launch(choice, cancel)
        except Exception as exc:
            self.last = {"status": "failed", "error": type(exc).__name__}
        self.recent.append({key: self.last[key] for key in ("run_id", "status", "error")
                            if key in self.last})

    def _start(self, key):
        self.key, self.active = key, self.selected
        self.run_id, self.blocked = uuid4().hex, False
        self.active_routing=deepcopy(self.routing)
        self.batch=None
        self.cancel = Event()
        self.worker = Thread(target=self._work, args=(self.active, self.cancel), daemon=True)
        self.worker.start()
        self.counts["started"] += 1

    def discard_pending(self):
        if self.pending:
            self.counts["cancelled_press"] += 1
        self.pending = self.last_press = self.busy_window = None

    def tick(self, now=None):
        """Resolve a single press on the serial reader thread, never on a delayed timer."""
        if self.pending and (time.monotonic() if now is None else now) >= self.pending[1]:
            key, self.pending = self.pending[0], None
            self._start(key)
        self.report()

    def accept(self, message, *, allow_start=True, now=None, bundled=False):
        try:
            return self._accept(message, allow_start=allow_start, now=now, bundled=bundled)
        finally:
            self.report()

    def _accept(self, message, *, allow_start, now, bundled):
        if not valid(message):
            self.counts["invalid"] += 1
            return
        if message["event"] == "start" and message["workflow"] != self.preset:
            self.counts["unmapped"] += 1
            return
        boot, seq = message["boot"], message["seq"]
        stop = message["event"] == "stop"
        with self.db:
            added = self.db.execute(_CLAIM, {"source": self.source, "boot": boot,
                                             "seq": seq, "stop": stop}).rowcount
            if added and not stop:
                self.db.execute("INSERT OR IGNORE INTO button_boots(source,boot) VALUES (?,?)",
                                (self.source, boot))
        if not added:
            self.counts["duplicates"] += 1
            return
        if not stop and not self.refresh_profile():return
        if self.profile:
            now = time.monotonic() if now is None else now
            if self.pending and not stop and self.pending[0][0] != boot:
                self.discard_pending()
            if stop and self.pending and (boot, message["start_seq"]) in (self.pending[0], self.stop_alias):
                self.discard_pending()
                self.stop_alias = None
                return
            self.tick(now)
        busy = self.worker and self.worker.is_alive()
        if stop:
            if busy and (boot, message["start_seq"]) in (self.key, self.stop_alias):
                self.cancel.set()
                self.stop_alias = None
                self.counts["stop_requested"] += 1
            else:
                self.counts["unmatched"] += 1
        elif busy:
            self.blocked = True
            self.counts["busy"] += 1
            if self.profile or self.active_routing:
                # Lost busy acknowledgement is accepted only for this worker.
                self.stop_alias = (boot, seq)
                if self.profile:self.busy_window = (boot, now + self.profile["double_ms"] / 1000)
            if self.key[0] == boot and self.key[1] < seq:
                # The board remembers the latest press. Restore the accepted sequence
                # only when another start from that same boot was rejected.
                return f"busy {boot} {seq} {self.key[1]}\n".encode("ascii")
        elif not allow_start:
            self.counts["over_limit"] += 1
        elif self.profile:
            if self.busy_window and self.busy_window[0] == boot and now < self.busy_window[1]:
                self.counts["busy"] += 1
                return
            # Two distinct M6 presses in one buffered USB read have no usable
            # inter-arrival time. The firmware already debounced both edges.
            if (not bundled and self.last_press and self.last_press[0] == boot
                    and now - self.last_press[1] < DEBOUNCE_S):
                self.counts["debounced"] += 1
                if self.pending:
                    self.stop_alias = (boot, seq)
                return
            self.last_press, self.stop_alias = (boot, now), None
            if self.pending:
                self.pending = None
                self.position = (self.position + 1) % len(self.slots)
                self.counts["switched"] += 1
            else:
                self.pending = ((boot, seq), now + self.profile["double_ms"] / 1000)
        else:
            self._start((boot, seq))

    def finish(self, reason, timeout):
        self.discard_pending()
        if self.worker:
            remaining = timeout
            while self.worker.is_alive() and remaining > 0:
                delay = min(remaining, 2)
                self.worker.join(delay)
                remaining -= delay
                self.report()
            if self.worker.is_alive():
                self.cancel.set()
                self.worker.join(2)
                reason = "timeout"
        status = (self.last or {}).get("status", "completed")
        if reason in {"timeout", "cancelled"}:
            status = "interrupted"
        elif reason == "disconnected" and status == "completed":
            status = "partial"
        self.report("disconnected" if reason == "disconnected" else "idle")
        return {"status": status, "reason": reason, "events": dict(self.counts), "last": self.last,
                **({"selected": self.selected, "position": self.position} if self.profile else {}),
                **({"finishing": True} if self.worker and self.worker.is_alive() else {}),
                **({"recent": list(self.recent)} if len(self.recent) > 1 else {})}


def open_port(port):
    import serial  # Optional. Normal tasks never open a port or import pySerial.
    connection = serial.Serial(port=None, baudrate=115200, timeout=.12, write_timeout=.2)
    connection.dtr = connection.rts = False
    connection.port = port
    connection.open()
    return connection


def board_info(config, *, timeout=3):
    """Explicit diagnostic only. Never dispatch a workflow or accept arbitrary text."""
    trigger = tomllib.loads(config.read_text(encoding="utf-8")).get("trigger", {})
    if trigger.get("enabled") is not True or not trigger.get("port"):
        raise TriggerDisabled
    deadline = time.monotonic() + timeout
    stream = Frames()
    with closing(open_port(trigger["port"])) as port:
        port.write(b"info\n")
        while time.monotonic() < deadline:
            chunk = port.read(min(2048, max(1, port.in_waiting)))
            for msg in stream.feed(chunk):
                if (isinstance(msg, dict) and msg.get("v") == 1 and msg.get("event") == "info"
                        and msg.get("firmware") == "phoneflow-m6"
                        and isinstance(msg.get("workflow"), str) and msg["workflow"] in BUTTON_PRESETS
                        and all(type(msg.get(k)) is int for k in ("gpio", "flash_mb", "psram_mb"))):
                    # Arduino reports allocator space, rounded down in the wire format.
                    fields = ("firmware", "workflow", "gpio", "flash_mb")
                    match = msg["workflow"] == trigger.get("workflow")
                    return {"status": "completed" if match else "partial", "mapped": match,
                            "psram_heap_mib_floor": msg["psram_mb"],
                            **{k: msg[k] for k in fields}}
    raise BoardUnavailable


def usb_ports():
    from serial.tools import list_ports
    return list_ports.comports()


def usb_key(info):
    if info.vid is None or info.pid is None or not info.serial_number:
        return None
    return (info.vid, info.pid, info.serial_number)


def board_binding(port, ports):
    keys = [usb_key(p) for p in ports if p.device.casefold() == port.casefold()]
    if len(keys) != 1 or not keys[0] or sum(usb_key(p) == keys[0] for p in ports) != 1:
        return None
    return keys[0]


def _finished(buttons, jobs):
    return jobs and buttons.counts["started"] >= jobs and not buttons.worker.is_alive()


def _read_port(buttons, connection, deadline, jobs):
    # A re-enumerated board starts a fresh stream. Never splice two partial frames.
    stream = Frames()
    try:
        buttons.report("connected")
        while time.monotonic() < deadline:
            buttons.tick()
            if _finished(buttons, jobs):
                return "jobs_finished"
            try:
                # Do not wait for a fixed-size block when a short stop frame is ready.
                chunk = connection.read(min(2048, max(1, connection.in_waiting)))
            except OSError:
                return "disconnected"
            now = time.monotonic()
            if now >= deadline:
                break
            bundled = False
            for frame in stream.feed(chunk):
                buttons.tick(now)
                prior = buttons.last_press
                correction = buttons.accept(frame, allow_start=not jobs or buttons.counts["started"] < jobs,
                                            now=now, bundled=bundled)
                if buttons.last_press is not None and buttons.last_press is not prior:
                    bundled = True
                if correction:
                    try:
                        connection.write(correction)
                    except OSError:
                        return "disconnected"
    finally:
        # A half gesture is valid only for the lifetime of this particular handle.
        buttons.discard_pending()
        # Windows may invalidate the handle before pySerial closes it.
        with suppress(OSError):
            connection.close()
    return "elapsed"


def monitor(buttons, port, seconds, *, opener=None, jobs=0, reconnect_s=0, enumerate_ports=None):
    deadline = time.monotonic() + seconds
    open_serial = opener or open_port
    ports = enumerate_ports or usb_ports
    # Only hot-plug mode needs a durable identity, captured before the USB path disappears.
    original = board_binding(port, list(ports())) if reconnect_s else None
    connection = open_serial(port)
    until = None
    while True:
        opened = time.monotonic()
        reason = _read_port(buttons, connection, deadline, jobs)
        buttons.report("disconnected" if reason == "disconnected" else "idle")
        if reason != "disconnected" or not reconnect_s:
            return reason
        buttons.counts["disconnects"] += 1
        buttons.report("reconnecting")
        if not original:
            buttons.counts["identity_missing"] += 1
            return reason
        # A transient handle that immediately fails its first read is still
        # the same outage. Do not restart the grace period on each failed open.
        if until is None or time.monotonic() - opened >= 1:
            until = min(deadline, time.monotonic() + reconnect_s)
        while True:
            if _finished(buttons, jobs):
                return "jobs_finished"
            remaining = until - time.monotonic()
            if remaining <= 0:
                return "disconnected"
            time.sleep(min(.4, remaining))
            buttons.report()
            if time.monotonic() >= until:
                return "disconnected"
            try:
                matches = [p.device for p in ports() if usb_key(p) == original]
                if len(matches) != 1 or time.monotonic() >= until:
                    continue
                connection = open_serial(matches[0])
            except OSError:
                # Windows can enumerate the correct device before its driver accepts opens.
                continue
            if matches[0] != port:
                buttons.counts["port_changes"] += 1
            port = matches[0]
            buttons.counts["reopened"] += 1
            break


def event_source(trigger, device):
    from .ownership import digest
    target = "adb/" + device if device else "mock"
    board = trigger.get("board_id")
    return "serial/" + target + ("/" + digest(board) if board else "")


def _timeline(messages, seconds):
    """Timestamps belong to the offline envelope, never to the serial protocol."""
    clock = 0
    for event in messages:
        if isinstance(event, dict):
            event = dict(event)
            at = event.pop("at_ms", clock)
            if type(at) is not int or not clock <= at <= seconds * 1000:
                raise ValueError("Expected nondecreasing replay timestamps inside the listening window")
            clock = at
        yield clock / 1000, event


def listen(work_dir, config, device, seconds, replay=None, jobs=0, reconnect_s=None):
    from .board_profiles import Profiles, board_id, launch_settings, normalize, trigger_id
    from .board_status import Pulse
    if not 1 <= seconds <= 86400:
        raise ValueError("Invalid listening window")
    if jobs < 0 or (replay and (jobs or reconnect_s)):
        raise ValueError("Job limits apply to serial listening only")
    expected = profile = None
    if replay:
        if device:
            raise PermissionError("Replay is offline only")
        preset, source, timeout, uid = "cross_platform_review", "replay", 15, "legacy"
        messages = json.loads(replay.read_text(encoding="utf-8"))
        if isinstance(messages, dict):
            uid = board_id(messages["board_id"])
            profile = normalize(messages["profile"]) if "profile" in messages else Profiles(work_dir).get(uid)
            if profile and profile["id"] != uid:
                raise ValueError("Board ID does not match the replay profile")
            preset, source = messages["workflow"], "replay/" + uid
            messages = messages["events"]
        if not isinstance(messages, list):
            raise ValueError("Expected an array of events")
        timeline = list(_timeline(messages, seconds))
    else:
        settings = tomllib.loads(config.read_text(encoding="utf-8"))
        trigger = settings.get("trigger", {})
        if trigger.get("enabled") is not True or not trigger.get("port"):
            raise TriggerDisabled
        preset = trigger["workflow"]
        uid = trigger_id(trigger)
        profile = Profiles(work_dir).get(uid)
        if reconnect_s is None:
            reconnect_s = trigger.get("reconnect_s", 0)
        if type(reconnect_s) is not int or not 0 <= reconnect_s <= 180:
            raise ValueError("Expected reconnect_s from 0 to 180")
        if device:
            from .live import binding
            expected = binding(config, device)[0]["_binding"]
        source = event_source(trigger, device)
        timeout = settings.get("execution", {}).get("run_timeout_s", 180) + 4

    def launch(choice, stop):
        if not replay and device and buttons.active_routing:
            from .board_routing import Dispatch
            batch=Dispatch(work_dir,buttons.active_routing,buttons.run_id)
            buttons.batch=batch
            return batch.run(choice,stop)
        return entry.launch(work_dir, **launch_settings(work_dir, choice), config=config, reserved_id=buttons.run_id,
                            device=device, stop=stop, expected_binding=expected)

    from .tasks import ownership
    channel = "replay" if replay else "serial"
    with ownership(work_dir, "button-" + channel + "/" + uid), open_store(work_dir) as store:
        pulse = Pulse(work_dir, uid, channel, "adb" if device else "mock")
        buttons = Buttons(store, source, preset, launch, profile=profile, pulse=pulse,
                          profile_loader=(lambda:Profiles(work_dir).get(uid)) if not replay and device else None)
        try:
            if replay:
                for now, message in timeline:
                    buttons.tick(now)
                    buttons.accept(message, now=now)
                buttons.tick(seconds)
                reason = "replayed"
            else:
                buttons.report("opening")
                reason = monitor(buttons, trigger["port"], seconds, jobs=jobs, reconnect_s=reconnect_s)
            result = buttons.finish(reason, timeout)
            missing = jobs - buttons.counts["started"]
            if missing > 0:
                result["missing_starts"] = missing
                if result["status"] == "completed":
                    result["status"] = "partial"
            return result
        except KeyboardInterrupt:
            if buttons.cancel:
                buttons.cancel.set()
            return buttons.finish("cancelled", 2)
        except Exception:
            buttons.discard_pending()
            buttons.report("error")
            raise
