"""Bound Android operations. The workflow language does not expose a raw shell."""

import re
import shlex
from xml.etree import ElementTree

from .commands import CommandError, Control, DeviceOffline, Process, Transport


class LayoutUnavailable(CommandError):
    """A requested business screen did not return readable content."""


class Android:
    def __init__(self, transport: Transport, control: Control, reconnect=None):
        self.transport = transport
        self.control = control
        self.reconnect = reconnect
        self.disconnected = False

    @classmethod
    def adb(cls, path, serial, control):
        def reconnect():
            if re.fullmatch(r"[\d.]+:\d+", serial):
                Process(path).run(("connect", serial), control)
            else:
                Process(path, "-s", serial).run(("reconnect",), control)

        return cls(Process(path, "-s", serial), control, reconnect)

    def _send(self, args):
        if self.disconnected and self.reconnect:
            self.disconnected = False
            try:
                self.reconnect()
            except CommandError as exc:
                raise DeviceOffline from exc
        try:
            return self.transport.run(args, self.control).output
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

    def pause(self, seconds):
        self.control.pause(seconds)

    def layout(self):
        """Read one screen for content extraction. Never persist a raw view tree."""
        # /dev/tty needs an explicit pseudo-terminal even when adb has no stdin.
        data = self._send(("shell", "-tt", "uiautomator dump /dev/tty"))
        start = data.find(b"<hierarchy")
        end = data.rfind(b"</hierarchy>")
        if start < 0 or end < start:
            raise LayoutUnavailable
        try:
            return ElementTree.fromstring(data[start:end + len(b"</hierarchy>")])
        except ElementTree.ParseError as exc:
            raise LayoutUnavailable from exc
