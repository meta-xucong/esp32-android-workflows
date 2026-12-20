"""Bounded serial trigger v1. Device I/O never runs on the reader thread."""

import json
import re
import time
import tomllib
from collections import Counter
from contextlib import closing
from threading import Event, Thread

from . import entry
from .storage import open_store

MAX_FRAME = 512


class TriggerDisabled(Exception):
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
        self.last = None

    def _work(self, cancel):
        try:
            self.last = self.launch(self.preset, cancel)
        except Exception as exc:
            self.last = {"status": "failed", "error": type(exc).__name__}

    def accept(self, message):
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
        return {"status": status, "reason": reason, "events": dict(self.counts), "last": self.last}


def open_port(port):
    import serial  # Optional. Normal tasks never open a port or import pySerial.
    connection = serial.Serial(port=None, baudrate=115200, timeout=.12, write_timeout=.2)
    connection.dtr = connection.rts = False
    connection.port = port
    connection.open()
    return connection


def monitor(buttons, port, seconds, *, opener=None):
    stream = Frames()
    deadline = time.monotonic() + seconds
    with closing((opener or open_port)(port)) as connection:
        while time.monotonic() < deadline:
            try:
                # Do not wait for a fixed-size block when a short stop frame is ready.
                chunk = connection.read(min(2048, max(1, connection.in_waiting)))
            except OSError:
                return "disconnected"
            for frame in stream.feed(chunk):
                correction = buttons.accept(frame)
                if correction:
                    try:
                        connection.write(correction)
                    except OSError:
                        return "disconnected"
    return "elapsed"


def listen(work_dir, config, device, seconds, replay=None):
    if not 1 <= seconds <= 86400:
        raise ValueError("Invalid listening window")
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
                reason = monitor(buttons, trigger["port"], seconds)
            return buttons.finish(reason, timeout)
        except KeyboardInterrupt:
            if buttons.cancel:
                buttons.cancel.set()
            return buttons.finish("cancelled", 2)
