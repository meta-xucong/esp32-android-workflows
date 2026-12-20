"""Bounded serial trigger v1. Device I/O never runs on the reader thread."""

import json
import re
import time
import tomllib
from collections import Counter, deque
from contextlib import closing, suppress
from threading import Event, Thread

from . import entry
from .storage import open_store

MAX_FRAME = 512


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
    def __init__(self, store, source, preset, launch):
        if preset not in entry.PRESETS:
            raise ValueError("Unknown preset")
        self.db, self.source = store.db, source
        self.preset, self.launch = preset, launch
        self.worker = self.key = self.cancel = None
        self.counts = Counter()
        self.recent = deque(maxlen=8)
        self.last = None

    def _work(self, cancel):
        try:
            self.last = self.launch(self.preset, cancel)
        except Exception as exc:
            self.last = {"status": "failed", "error": type(exc).__name__}
        self.recent.append({key: self.last[key] for key in ("run_id", "status", "error")
                            if key in self.last})

    def accept(self, message, *, allow_start=True):
        if not valid(message):
            self.counts["invalid"] += 1
            return
        if message["event"] == "start" and message["workflow"] != self.preset:
            self.counts["unmapped"] += 1
            return
        boot, seq = message["boot"], message["seq"]
        with self.db:
            added = self.db.execute("INSERT OR IGNORE INTO button_events VALUES (?,?,?)",
                                    (self.source, boot, seq)).rowcount
        if not added:
            self.counts["duplicates"] += 1
            return
        busy = self.worker and self.worker.is_alive()
        if message["event"] == "stop":
            if busy and self.key == (boot, message["start_seq"]):
                self.cancel.set()
                self.counts["stop_requested"] += 1
            else:
                self.counts["unmatched"] += 1
        elif busy:
            self.counts["busy"] += 1
            if self.key[0] == boot and self.key[1] < seq:
                # The board remembers the latest press. Restore the accepted sequence
                # only when another start from that same boot was rejected.
                return f"busy {boot} {seq} {self.key[1]}\n".encode("ascii")
        elif not allow_start:
            self.counts["over_limit"] += 1
        else:
            self.key = (boot, seq)
            self.cancel = Event()
            self.worker = Thread(target=self._work, args=(self.cancel,), daemon=True)
            self.worker.start()
            self.counts["started"] += 1

    def finish(self, reason, timeout):
        if self.worker:
            self.worker.join(timeout)
            if self.worker.is_alive():
                self.cancel.set()
                self.worker.join(2)
                reason = "timeout"
        status = (self.last or {}).get("status", "completed")
        if reason in {"timeout", "cancelled"}:
            status = "interrupted"
        elif reason == "disconnected" and status == "completed":
            status = "partial"
        return {"status": status, "reason": reason, "events": dict(self.counts), "last": self.last,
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
                        and isinstance(msg.get("workflow"), str) and msg["workflow"] in entry.PRESETS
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
        while time.monotonic() < deadline:
            if _finished(buttons, jobs):
                return "jobs_finished"
            try:
                # Do not wait for a fixed-size block when a short stop frame is ready.
                chunk = connection.read(min(2048, max(1, connection.in_waiting)))
            except OSError:
                return "disconnected"
            for frame in stream.feed(chunk):
                correction = buttons.accept(frame, allow_start=not jobs or buttons.counts["started"] < jobs)
                if correction:
                    try:
                        connection.write(correction)
                    except OSError:
                        return "disconnected"
    finally:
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
        if reason != "disconnected" or not reconnect_s:
            return reason
        buttons.counts["disconnects"] += 1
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


def listen(work_dir, config, device, seconds, replay=None, jobs=0, reconnect_s=None):
    if not 1 <= seconds <= 86400:
        raise ValueError("Invalid listening window")
    if jobs < 0 or (replay and (jobs or reconnect_s)):
        raise ValueError("Job limits apply to serial listening only")
    if replay:
        if device:
            raise PermissionError("Replay is offline only")
        preset, source, timeout = "cross_platform_review", "replay", 15
        messages = json.loads(replay.read_text(encoding="utf-8"))
        if not isinstance(messages, list):
            raise ValueError("Expected an array of events")
    else:
        settings = tomllib.loads(config.read_text(encoding="utf-8"))
        trigger = settings.get("trigger", {})
        if trigger.get("enabled") is not True or not trigger.get("port"):
            raise TriggerDisabled
        preset = trigger["workflow"]
        if reconnect_s is None:
            reconnect_s = trigger.get("reconnect_s", 0)
        if type(reconnect_s) is not int or not 0 <= reconnect_s <= 180:
            raise ValueError("Expected reconnect_s from 0 to 180")
        source = "serial/" + ("adb/" + device if device else "mock")
        timeout = settings.get("execution", {}).get("run_timeout_s", 180) + 4

    def launch(preset, stop):
        return entry.launch(work_dir, preset=preset, config=config, device=device, stop=stop)

    with open_store(work_dir) as store:
        buttons = Buttons(store, source, preset, launch)
        try:
            if replay:
                for message in messages:
                    buttons.accept(message)
                reason = "replayed"
            else:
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
