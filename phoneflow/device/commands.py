"""Single-attempt device commands. Only the workflow owns retries."""

import os
import subprocess
import time
from collections import Counter, deque
from dataclasses import dataclass
from threading import Event, Thread
from typing import Protocol


class StopRequested(Exception):
    """Stop issuing work, including recovery attempts."""


class BudgetExpired(Exception):
    """The whole run has used its time budget."""


class UserActionRequired(Exception):
    """Pause at an app prompt and release the device until the owner resumes."""


class PhoneOwnerActive(UserActionRequired):
    """Human is using the phone; return the foreground device to the owner."""


class PhoneOwnerObserve(PhoneOwnerActive):
    """One transient interaction: wait briefly before attempting recovery."""


class PhoneCallActive(UserActionRequired):
    """Do not interact with the device while a call is ringing or in progress."""


class PhoneCallStateUnknown(UserActionRequired):
    """Call state could not be verified; do not issue a device operation."""


class CommandError(Exception):
    """A failed invocation. Do not expose command lines or private output."""


class HidUncertain(CommandError):
    """A physical operation may have occurred. Never restart it automatically."""


class DeviceOffline(CommandError):
    """Further commands to this device should be suspended."""


class CommandTimeout(CommandError):
    """One command ran out of time. Delivery may be uncertain."""


class Control:
    def __init__(self, *, run_timeout=180, call_timeout=10, stop=None):
        self.stop = stop if stop is not None else Event()
        self.deadline = time.monotonic() + run_timeout
        self.call_timeout = call_timeout
        self.metrics = Counter()

    def remaining(self):
        if self.stop.is_set():
            raise StopRequested
        left = self.deadline - time.monotonic()
        if left <= 0:
            raise BudgetExpired
        return left

    def pause(self, seconds):
        until = time.monotonic() + seconds
        while True:
            budget = self.remaining()
            left = until - time.monotonic()
            if left <= 0:
                return
            self.stop.wait(min(left, budget))


@dataclass(frozen=True)
class Result:
    output: bytes
    elapsed_s: float


class Transport(Protocol):
    def run(self, args: tuple[str, ...], control: Control, *, stdin: bytes | None = None) -> Result: ...


def _feed(stream, data):
    # On Windows communicate(input=...) can block writing before it checks the timeout.
    try:
        with stream:
            stream.write(data)
    except OSError:
        # An early exit or cancellation closes the pipe. The caller checks the command result.
        pass


class Process:
    """Execute a bound program in its own process, without a host shell."""
    supports_android_call_query=True
    adb_observation_only=True

    def __init__(self, *prefix: str):
        self.prefix = prefix

    def run(self, args, control, *, stdin=None):
        if os.environ.get("PHONEFLOW_CAST_ONLY")=="1":
            raise DeviceOffline
        # All phone processes in this project use a host, serial or transport
        # prefix. Generic non-device processes (e.g. python -c) stay separate.
        if (len(self.prefix)==1 or self.prefix[1:2] in (("-s",),("-t",))
                or self.prefix and os.path.basename(os.fspath(self.prefix[0])).lower() in ("adb","adb.exe")):
            from .adb_observation import enforce
            args=tuple(args)
            enforce(self.prefix,args,stdin)
        start = time.monotonic()
        deadline = start + min(control.call_timeout, control.remaining())
        process = subprocess.Popen(
            [*self.prefix, *args], stdin=subprocess.PIPE if stdin is not None else subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
        try:
            if stdin is not None:
                stream, process.stdin = process.stdin, None
                Thread(target=_feed, args=(stream, stdin), daemon=True).start()
            while True:
                left = min(control.remaining(), deadline - time.monotonic())
                if left <= 0:
                    raise CommandTimeout
                try:
                    output, error = process.communicate(timeout=min(left, 0.1))
                    break
                except subprocess.TimeoutExpired:
                    continue
        except BaseException:
            # Ctrl+C, stop and timeout all clean up only this specific child.
            process.kill()
            try:
                process.communicate(timeout=1)
            except subprocess.TimeoutExpired:
                process.wait(timeout=1)
            raise

        if process.returncode:
            message = error.lower()
            if any(s in message for s in (b"device offline", b"unauthorized",
                                          b"no devices/emulators", b"device not found")) or (
                    b"device '" in message and b"' not found" in message):
                raise DeviceOffline
            raise CommandError
        return Result(output, time.monotonic() - start)


class Scripted:
    """Synthetic transport with ordered responses and a trace for offline tests."""

    def __init__(self, *responses):
        self.responses = deque(responses)
        self.calls = []
        self.inputs = []

    def run(self, args, control, *, stdin=None):
        control.remaining()
        self.calls.append(tuple(args))
        self.inputs.append(stdin)
        response = self.responses.popleft() if self.responses else b""
        if isinstance(response, Exception):
            raise response
        return Result(response, 0)
