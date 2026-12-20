"""Bound Android operations. The workflow language does not expose a raw shell."""

import re
import shlex
import time
from copy import copy
from xml.etree import ElementTree

from .commands import CommandError, Control, DeviceOffline, Process, Transport


class LayoutUnavailable(CommandError):
    """A requested business screen did not return readable content."""


def bound_service(serial):
    """Infer only the exact TLS connection instance stored in a wireless serial."""
    match = re.fullmatch(r"(\S+)\._adb-tls-connect\._tcp\.?", serial)
    return match[1] if match else None


def authorized_endpoint(service, services, devices):
    """Use one exact configured wireless instance already online in the local ADB server."""
    endpoints = set()
    for line in services.decode("utf-8", "replace").splitlines():
        fields = line.split()
        if len(fields) == 3 and fields[0] == service and fields[1].rstrip(".") == "_adb-tls-connect._tcp":
            endpoints.add(fields[2])
    if len(endpoints) > 1:
        raise DeviceOffline
    # The discovery cache can expire while ADB still owns the authenticated
    # transport. Without an advertisement only the exact TLS name can match.
    names = endpoints | {service + "._adb-tls-connect._tcp", service + "._adb-tls-connect._tcp."}
    matches = {parts[0] for line in devices.decode("utf-8", "replace").splitlines()
               if len(parts := line.split()) >= 2 and parts[0] in names and parts[1] == "device"}
    if len(matches) != 1:
        raise DeviceOffline
    return matches.pop()


class Android:
    def __init__(self, transport: Transport, control: Control, reconnect=None):
        self.transport = transport
        self.control = control
        self.reconnect = reconnect
        self.disconnected = False

    @classmethod
    def adb(cls, path, serial, control, *, wireless_service=None):
        def host(*args, until=None):
            budget = control
            if until is not None:
                control.remaining()
                left = until - time.monotonic()
                if left <= 0:
                    raise DeviceOffline
                budget = copy(control)
                budget.call_timeout = min(left, control.call_timeout)
            control.metrics["host_calls"] += 1
            return Process(path).run(args, budget).output

        def reconnect(seconds=0):
            if wireless_service:
                # Wait for the local ADB server to see the original authorized TLS instance.
                # Discovery never sends gestures or connects to an unrecognized endpoint.
                until = time.monotonic() + seconds if seconds else None
                delay = .35
                while True:
                    try:
                        target = authorized_endpoint(wireless_service,
                                                     host("mdns", "services", until=until),
                                                     host("devices", until=until))
                    except CommandError:
                        if until is None or time.monotonic() >= until:
                            raise DeviceOffline from None
                        control.pause(min(delay, max(0, until - time.monotonic())))
                        delay = min(2, delay * 2)
                        continue
                    phone.transport = Process(path, "-s", target)
                    control.metrics["wireless_rebindings"] += 1
                    return
            elif re.fullmatch(r"[\d.]+:\d+", serial):
                host("connect", serial)
            else:
                control.metrics["host_calls"] += 1
                Process(path, "-s", serial).run(("reconnect",), control)

        phone = cls(Process(path, "-s", serial), control, reconnect)
        return phone

    def reconnect_once(self, seconds=0):
        if self.disconnected and self.reconnect:
            self.disconnected = False
            self.control.metrics["reconnects"] += 1
            try:
                if seconds:
                    self.reconnect(seconds)
                else:
                    self.reconnect()
            except CommandError as exc:
                raise DeviceOffline from exc

    def _send(self, args, *, timeout=None, stdin=None):
        self.reconnect_once()
        try:
            control = self.control
            if timeout is not None:
                control = copy(control)
                control.call_timeout = min(timeout, control.call_timeout)
            control.metrics["device_calls"] += 1
            if stdin is None:
                return self.transport.run(args, control).output
            return self.transport.run(args, control, stdin=stdin).output
        except DeviceOffline:
            # Only reconnect if the runner grants a recovery attempt.
            self.disconnected = True
            raise

    def shell(self, *words):
        return self._send(("shell", shlex.join(str(word) for word in words)))

    def start(self, *args):
        response = self.shell("am", "start", *args)
        if b"Error:" in response or b"Error type" in response:
            raise CommandError

    def launch(self, package):
        self.start("-a", "android.intent.action.MAIN", "-c",
                   "android.intent.category.LAUNCHER", "-p", package)

    def key(self, name):
        self.shell("input", "keyevent", "KEYCODE_" + name)

    def tap(self, x, y):
        self.shell("input", "tap", int(x), int(y))

    def swipe(self, x1, y1, x2, y2, duration_ms=350):
        self.shell("input", "swipe", int(x1), int(y1), int(x2), int(y2), int(duration_ms))

    def text(self, value):
        self.shell("input", "text", value.replace(" ", "%s"))

    def write_editor(self, payload, *, local_test=False):
        from .text_input import WRITE_COMMAND, EditorUnavailable
        command = WRITE_COMMAND + (" -e local true" if local_test else "")
        response = self._send(("shell", "-T", command), stdin=payload)
        # UI Automator can exit with code 0 even when the JUnit action failed.
        if b"OK (1 test)" not in response.splitlines():
            raise EditorUnavailable

    def exercise_draft(self, payload):
        from .text_input import DRAFT_COMMAND, DraftInUse, DraftUncertain
        response = self._send(("shell", "-T", DRAFT_COMMAND), stdin=payload)
        if b"OK (1 test)" in response.splitlines():
            return
        if (b"IllegalStateException: draft-in-use" in response
                or b"AssertionFailedError: editor" in response):
            raise DraftInUse
        raise DraftUncertain

    def pause(self, seconds):
        self.control.pause(seconds)

    def layout(self, *, timeout=None):
        """Read one screen for content extraction. Never persist a raw view tree."""
        # /dev/tty needs an explicit pseudo-terminal even when adb has no stdin.
        self.control.metrics["layout_reads"] += 1
        data = self._send(("shell", "-tt", "uiautomator dump /dev/tty"), timeout=timeout)
        start = data.find(b"<hierarchy")
        end = data.rfind(b"</hierarchy>")
        if start < 0 or end < start:
            raise LayoutUnavailable
        try:
            return ElementTree.fromstring(data[start:end + len(b"</hierarchy>")])
        except ElementTree.ParseError as exc:
            raise LayoutUnavailable from exc

    def require_focus(self, package, *, activity=None):
        windows = self.shell("dumpsys", "window")
        focus = next((line for line in windows.splitlines() if b"mCurrentFocus=" in line), b"")
        if package.encode() + b"/" not in focus:
            raise LayoutUnavailable
        if activity and activity.encode() not in focus:
            raise LayoutUnavailable

    def capture(self, package, *, activity=None):
        """Capture only the requested foreground UI, without writing any file."""
        self.require_focus(package, activity=activity)
        self.control.metrics["screenshots"] += 1
        return self._send(("exec-out", "screencap", "-p"))

    def recover_text(self, package, region):
        """One local fallback after an unreadable tree. Keep pixels in memory only."""
        try:
            from .windows_ocr import recognize
        except ImportError:
            return []
        png = self.capture(package)
        return recognize(png, region, min(4, self.control.remaining()))
