"""Bound Android operations. The workflow language does not expose a raw shell."""

import re
import shlex
import time
from copy import copy
from xml.etree import ElementTree

from .input_port import ADB_COMPAT, HARDWARE, InputPort, ObservationPort
from .commands import CommandError, CommandTimeout, Control, DeviceOffline, Process, Transport, PhoneCallActive, PhoneCallStateUnknown
from . import adb_observation


class LayoutUnavailable(CommandError):
    """A requested business screen did not return readable content."""


def bound_service(serial):
    """Infer only the exact TLS connection instance stored in a wireless serial."""
    match = re.fullmatch(r"(\S+)\._adb-tls-connect\._tcp\.?", serial)
    return match[1] if match else None


def service_serial(service, usb_serial=None):
    """Known physical identity only; an arbitrary legacy service is not a serial."""
    standard = re.fullmatch(r"adb-([A-Za-z0-9]+)-[A-Za-z0-9]+", service or "")
    inferred = standard[1] if standard else None
    if usb_serial and inferred and usb_serial != inferred:
        raise DeviceOffline
    return usb_serial or inferred


def same_physical_serial(raw, expected):
    if not isinstance(raw, bytes):
        return False
    try:
        return raw.decode("utf-8").strip() == expected
    except UnicodeError:
        return False


class SerialBoundTcp:
    """Pin an ADB endpoint or TLS instance to the original physical phone."""
    adb_observation_only=True
    supports_android_call_query = True

    def __init__(self, path, endpoint, usb_serial):
        self.path, self.endpoint, self.usb_serial = path, endpoint, usb_serial
        self.transport = None
        self.allow_bound_usb = False

    def run(self, args, control, *, stdin=None):
        args=tuple(args)
        adb_observation.enforce((self.path,"-s",self.endpoint),args,stdin)
        if self.transport is None:
            rows = Process(self.path).run(("devices", "-l"), control).output
            matches = []
            local = []
            wireless_online = False
            for line in rows.decode("utf-8", "replace").splitlines():
                # Match the entire service, including a collision suffix containing spaces.
                tail = line.removeprefix(self.endpoint)
                if tail != line and tail and tail[0].isspace():
                    wireless_online = True
                    fields = tail.split()
                    dest = matches
                elif self.allow_bound_usb and line.split()[:1] == [self.usb_serial]:
                    fields = line.split()[1:]
                    dest = local
                else:
                    continue
                ids = [f.split(":", 1)[1] for f in fields[1:]
                       if re.fullmatch(r"transport_id:[0-9]+", f)]
                dest.append(ids[0] if fields[:1] == ["device"] and len(ids) == 1 else None)
            if not wireless_online:
                matches = local
            if not matches and self.allow_bound_usb and not wireless_online:
                from .hid_discovery import recover
                self.transport=recover(self.path,rows,self.usb_serial,control,endpoint=self.endpoint)
            elif len(matches) != 1 or not matches[0]:
                raise DeviceOffline
            else:
                transport = Process(self.path, "-t", matches[0])
                actual = transport.run(("shell", "getprop", "ro.serialno"), control).output
                if not same_physical_serial(actual, self.usb_serial):
                    raise DeviceOffline
                self.transport = transport
        try:
            return self.transport.run(args, control, stdin=stdin)
        except DeviceOffline:
            self.transport = None
            raise

    def reset(self):
        self.transport = None


def configured_transport(path, serial, *, wireless_service=None, usb_serial=None):
    wireless_service = wireless_service or bound_service(serial)
    expected = service_serial(wireless_service, usb_serial)
    # Pin the verified physical serial even if a fresh mDNS lookup returned
    # an IP or a collision-suffixed name. -s alone can follow a later remap.
    if expected and (wireless_service or re.search(r":\d+$", serial)):
        return SerialBoundTcp(path, serial, expected)
    return Process(path, "-s", serial)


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


def verified_endpoint(service, services, devices, read_serial, *, usb_serial=None):
    """Resolve the configured TLS instance and check any known physical serial."""
    expected = service_serial(service, usb_serial)
    try:
        name = authorized_endpoint(service, services, devices)
    except DeviceOffline:
        if not re.fullmatch(r"adb-[A-Za-z0-9]+-[A-Za-z0-9]+",service):
            raise
        advertisements={p[2] for line in services.decode("utf-8","replace").splitlines()
                        if len(p:=line.split())==3 and p[0]==service and
                        p[1].rstrip(".")=="_adb-tls-connect._tcp"}
        if len(advertisements)>1:
            raise
        pattern=re.compile(re.escape(service)+r" \([1-9][0-9]*\)\._adb-tls-connect\._tcp\.?")
        names={name for line in devices.decode("utf-8","replace").splitlines()
               if (parts:=line.rsplit(None,1)) and len(parts)==2 and parts[1]=="device"
               and pattern.fullmatch(name:=parts[0])}
        if len(names)!=1:
            raise
        name=names.pop()
    # Check both normal and collision paths. Do not fall back after identity
    # verification fails; the selected endpoint may now be another phone.
    # A nonstandard legacy service without an explicit serial retains its old
    # exact authenticated-service binding; never infer a serial from its name.
    if expected is not None and not same_physical_serial(read_serial(name), expected):
        raise DeviceOffline
    return name


class Android:
    def __init__(self, transport: Transport, control: Control, reconnect=None, *, guard_calls=None, input_mode=ADB_COMPAT):
        self.input_port = InputPort(input_mode)
        self.observation_port = ObservationPort()
        self.transport = transport
        self.control = control
        self.reconnect = reconnect
        self.disconnected = False
        self.guard_calls=guard_calls
        self._call_checked=0.0
        self._call_state=None
        self.owner_state=None
        self.owner_package=None
        self.owner_first=False
        self.owner_stamp=None
        self.hid=None

    @classmethod
    def adb(cls, path, serial, control, *, wireless_service=None, usb_serial=None, input_mode=ADB_COMPAT):
        import os
        if os.environ.get("PHONEFLOW_CAST_ONLY")=="1":
            raise DeviceOffline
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
            if isinstance(phone.transport,SerialBoundTcp) and phone.transport.allow_bound_usb:
                # The same authorized handset may have a new TLS port or USB
                # transport. Re-resolve it before sending any further action.
                phone.transport.reset()
                budget=copy(control)
                if seconds:budget.deadline=min(budget.deadline,time.monotonic()+seconds)
                try:
                    phone.transport.run(("get-state",),budget)
                    return
                except CommandError:
                    if serial==phone.transport.usb_serial:raise DeviceOffline from None
            if wireless_service:
                # Wait for the local ADB server to see the original authorized TLS instance.
                # Discovery never sends gestures or connects to an unrecognized endpoint.
                until = time.monotonic() + seconds if seconds else None
                delay = .35
                while True:
                    try:
                        target = verified_endpoint(wireless_service,
                                                   host("mdns", "services", until=until),
                                                   host("devices", until=until),
                                                   lambda name: host("-s",name,"shell","getprop","ro.serialno",until=until),
                                                   usb_serial=usb_serial)
                    except CommandError:
                        if until is None or time.monotonic() >= until:
                            raise DeviceOffline from None
                        control.pause(min(delay, max(0, until - time.monotonic())))
                        delay = min(2, delay * 2)
                        continue
                    phone.transport = configured_transport(path, target, wireless_service=wireless_service, usb_serial=usb_serial)
                    control.metrics["wireless_rebindings"] += 1
                    return
            elif re.fullmatch(r"[\d.]+:\d+", serial):
                until = time.monotonic() + seconds if seconds else None
                delay = .35
                while True:
                    try:
                        host("connect", serial, until=until)
                        if isinstance(phone.transport, SerialBoundTcp):
                            phone.transport.reset()
                            if until is not None:
                                budget = copy(control)
                                budget.call_timeout = min(control.call_timeout, max(.01, until - time.monotonic()))
                                phone.transport.run(("get-state",), budget)
                        return
                    except CommandError:
                        if until is None or time.monotonic() >= until:
                            raise DeviceOffline from None
                        control.pause(min(delay, max(0, until - time.monotonic())))
                        delay = min(2, delay * 2)
            else:
                control.metrics["host_calls"] += 1
                Process(path, "-s", serial).run(("reconnect",), control)

        phone = cls(configured_transport(path, serial, wireless_service=wireless_service,
                                         usb_serial=usb_serial), control, reconnect, input_mode=input_mode)
        return phone

    def reconnect_once(self, seconds=0):
        if self.disconnected and self.reconnect:
            self.disconnected = False
            self._call_state=None
            self.control.metrics["reconnects"] += 1
            try:
                if seconds:
                    self.reconnect(seconds)
                else:
                    self.reconnect()
            except CommandError as exc:
                raise DeviceOffline from exc

    def guard_call(self, *, force=False):
        # Real transport supports the device query; injected/offline transports
        # retain their existing bounded sequences unless explicitly simulating call guard.
        if self.guard_calls is False or (self.guard_calls is None and getattr(self.transport,"supports_android_call_query",False) is not True):return
        from . import call_state
        now=time.monotonic()
        if force or self._call_state is None or now-self._call_checked>=.8:
            control=copy(self.control)
            control.call_timeout=min(control.call_timeout,5)
            self.control.metrics["call_checks"]+=1
            try:self._call_state=call_state.parse(self.transport.run(("shell","-T",call_state.QUERY),control).output)
            except DeviceOffline:raise
            except CommandError:self._call_state="unknown"
            self._call_checked=time.monotonic()
        if self._call_state=="active":raise PhoneCallActive
        if self._call_state!="idle":raise PhoneCallStateUnknown

    @staticmethod
    def _interactive(args,stdin):
        if stdin is not None:return True
        if not args:return False
        if args[0]=="exec-out":return True
        if args[0]!="shell":return False
        cmd=args[-1]
        return (cmd.startswith(("input ","am start","am force-stop","wm dismiss-keyguard","uiautomator "))
                or "input tap " in cmd or "input keyevent " in cmd or "input swipe " in cmd)

    def _send(self, args, *, timeout=None, stdin=None, _system=False, _test_launch=False):
        if adb_observation.observer(self):
            # Reject an action before reconnection or any other device work.
            adb_observation.enforce(("adb","-s","bound"),args,stdin)
        if self.hid is not None:
            from .hid_control import auxiliary
            auxiliary(args, stdin, system=_system, test_launch=_test_launch)
        if self.input_port.mode == HARDWARE:
            self.observation_port.validate(args, stdin)
        self.reconnect_once()
        try:
            interactive=self._interactive(args,stdin)
            read_only=False
            if interactive:
                # Never reuse a cached idle result for a blind tap or credential entry.
                read_only=args[0]=="exec-out" or args[-1].startswith("uiautomator dump")
                self.guard_call(force=stdin is not None or not read_only)
                if self.owner_state is not None:
                    self.owner_state.guard(self.owner_stamp)
                    if self.owner_first:
                        from .human_priority import initial_touch_guard
                        initial_touch_guard(self,self.owner_state)
                        self.owner_first=False
                    if self.owner_package and not read_only:
                        from .human_priority import foreground_guard
                        foreground_guard(self,self.owner_state,self.owner_package)
                    self.owner_state.guard(self.owner_stamp)
            control = self.control
            if timeout is not None or interactive and self.owner_state is not None:
                control = copy(control)
                if timeout is not None:control.call_timeout=min(timeout,control.call_timeout)
            if interactive and self.owner_state is not None:
                # Process polls remaining() while its child runs. Revoke a
                # pending action promptly when a new physical contact arrives;
                # killing ADB is not evidence that an already dispatched action
                # did not happen, so native send ledgers stay authoritative.
                remaining=control.remaining
                owner=self.owner_state
                def guarded_remaining():
                    owner.guard(self.owner_stamp)
                    return remaining()
                control.remaining=guarded_remaining
            control.metrics["device_calls"] += 1
            result=(self.transport.run(args,control) if stdin is None else self.transport.run(args,control,stdin=stdin)).output
            if interactive and self.owner_state is not None:self.owner_state.guard(self.owner_stamp)
            return result
        except DeviceOffline:
            # Only reconnect if the runner grants a recovery attempt.
            self.disconnected = True
            raise

    def shell(self, *words):
        return self._send(("shell", shlex.join(str(word) for word in words)))

    def start(self, *args, _test_launch=False):
        if self.hid is not None:
            from .hid_control import launcher_package
            package = launcher_package(args)
            if package:
                self.hid.target(package)
                if not _test_launch or adb_observation.observer(self):
                    return self.hid.open_app(package)
        if self.hid is not None and _test_launch:
            response = self._send(("shell", shlex.join(("am", "start", *args))), _test_launch=True)
        else:
            response = self.input_port.execute(self._send, ("shell", shlex.join(("am", "start", *args))))
        if b"Error:" in response or b"Error type" in response:
            raise CommandError

    def launch(self, package):
        self.start("-a", "android.intent.action.MAIN", "-c",
                   "android.intent.category.LAUNCHER", "-p", package)

    def key(self, name):
        if self.hid is not None:
            from .hid_control import controller
            return self.hid.app_key(name) if controller(self) else self.hid.key(name)
        self.input_port.execute(self._send, ("shell", shlex.join(("input", "keyevent", "KEYCODE_" + name))))

    def tap(self, x, y):
        if self.hid is not None:
            return self.hid.pointer("tap", x, y)
        self.input_port.execute(self._send, ("shell", shlex.join(("input", "tap", str(int(x)), str(int(y))))))

    def swipe(self, x1, y1, x2, y2, duration_ms=350):
        if self.hid is not None:
            return self.hid.pointer("drag", x1, y1, end=(x2, y2), ms=duration_ms)
        self.input_port.execute(self._send, ("shell", shlex.join(("input", "swipe", *map(str, map(int, (x1, y1, x2, y2, duration_ms)))))))

    def text(self, value):
        if self.hid is not None:
            return self.hid.prepare_text(value)()
        self.input_port.execute(self._send, ("shell", shlex.join(("input", "text", value.replace(" ", "%s")))))

    def write_editor(self, payload, *, local_test=False):
        from .text_input import WRITE_COMMAND, EditorUnavailable
        command = WRITE_COMMAND + (" -e local true" if local_test else "")
        response = self.input_port.execute(self._send, ("shell", "-T", command), stdin=payload)
        # UI Automator can exit with code 0 even when the JUnit action failed.
        if b"OK (1 test)" not in response.splitlines():
            raise EditorUnavailable

    def exercise_draft(self, payload):
        from .text_input import DRAFT_COMMAND, DraftInUse, DraftUncertain
        response = self.input_port.execute(self._send, ("shell", "-T", DRAFT_COMMAND), stdin=payload)
        if b"OK (1 test)" in response.splitlines():
            return
        if (b"IllegalStateException: draft-in-use" in response
                or b"AssertionFailedError: editor" in response):
            raise DraftInUse
        raise DraftUncertain

    def pause(self, seconds):
        self.control.pause(seconds)

    @staticmethod
    def _layout_tree(data):
        start = data.find(b"<hierarchy")
        end = data.rfind(b"</hierarchy>")
        if start < 0 or end < start:
            raise LayoutUnavailable
        try:
            return ElementTree.fromstring(data[start:end + len(b"</hierarchy>")])
        except ElementTree.ParseError as exc:
            raise LayoutUnavailable from exc

    def social_layout(self, package):
        """Read the current native app tree without waiting for animated UI idle."""
        from . import screen
        from .text_input import SNAPSHOT_COMMAND, helper_input
        if package not in {"com.ss.android.ugc.aweme", "com.xingin.xhs"}:
            raise LayoutUnavailable
        self.guard_call(force=True)
        if screen.read_screen(self).status != "ready":
            raise LayoutUnavailable
        before = self.focused_component(package)
        try:
            native=adb_observation.observer(self)
            if native:
                data=self._send(("shell","-tt","uiautomator dump /dev/tty"))
            else:
                data = self._send(("shell", "-T", SNAPSHOT_COMMAND),
                                  stdin=helper_input(package))
        except DeviceOffline:
            raise
        except CommandError as exc:
            raise LayoutUnavailable from exc
        if not native and b'OK (1 test)' not in data.splitlines():
            raise LayoutUnavailable
        t = self._layout_tree(data)
        root=t.find("node")
        if root is None or root.get("package") != package or len(t.findall(".//node")) < 2:
            raise LayoutUnavailable
        if self.focused_component(package) != before or screen.read_screen(self).status != "ready":
            raise LayoutUnavailable
        return t

    def layout(self, *, timeout=None):
        """Read one screen; use a native read-only snapshot for animated social UI."""
        self.control.metrics["layout_reads"] += 1
        package=getattr(self, "_social_snapshot_package", None)
        if package and getattr(self, "_social_snapshot_fast", False):
            return self.social_layout(package)
        try:
            return self._layout_tree(self._send(("shell", "-tt", "uiautomator dump /dev/tty"), timeout=timeout))
        except (CommandTimeout, LayoutUnavailable):
            if not package:
                raise
            tree=self.social_layout(package)
            self._social_snapshot_fast=True
            return tree

    def require_focus(self, package, *, activity=None):
        windows = self.shell("dumpsys", "window")
        from .hid_control import controller
        if controller(self) is not None:
            from .ble_observation import main_focus
            from .human_priority import APPS, classify
            if package in APPS.values():
                component = main_focus(windows)
                if (classify(component, package, during=True) != "target"
                        or activity and activity not in component[1]):
                    raise LayoutUnavailable
                if self.owner_state is not None:
                    self.owner_state.guard(self.owner_stamp)
                self.hid.target(package)
                return
        rows = [line for line in windows.splitlines() if b"mCurrentFocus=" in line]
        focus = rows[0] if len(rows)==1 else b""
        verified=None
        if len(rows)>1:
            from .foreground_focus import ambiguous_virtual_focus
            verified=ambiguous_virtual_focus(self,windows)
            if verified is not None:
                focus=b"u"+verified[0]+b" "+verified[1]+b"/"+verified[2]+b" }"
        if self.owner_state is not None and self.owner_package:
            # Reuse the existing foreground read instead of a second ADB dump.
            from .human_priority import classify,focus as parse_focus
            from .commands import PhoneOwnerActive
            self.owner_state.guard(self.owner_stamp)
            component=tuple(x.decode("ascii") for x in verified[1:]) if verified is not None else parse_focus(windows)
            state=classify(component,self.owner_package,during=True)
            if state=="unknown":
                self.owner_state.observe_foreground();self.owner_state.guard(self.owner_stamp)
            if state=="human":
                self.owner_state.pause_foreground();raise PhoneOwnerActive
            if not component or component[0]!=package:
                raise LayoutUnavailable
        elif self.owner_state is not None:
            from .human_priority import APPS,classify,focus as parse_focus
            if package in APPS.values():
                self.owner_state.guard(self.owner_stamp)
                component=tuple(x.decode("ascii") for x in verified[1:]) if verified is not None else parse_focus(windows)
                if component and component[0]==package and classify(component,package,during=True)=="human":
                    self.owner_state.pause_foreground()
                    from .commands import PhoneOwnerActive
                    raise PhoneOwnerActive
            if package.encode()+b"/" not in focus:raise LayoutUnavailable
        elif package.encode() + b"/" not in focus:
            raise LayoutUnavailable
        if activity and activity.encode() not in focus:
            raise LayoutUnavailable

    def focused_component(self, package):
        """Exact foreground activity for exception-only keyboard recovery."""
        windows=self.shell("dumpsys","window")
        lines=[line for line in windows.splitlines() if b"mCurrentFocus=" in line]
        from .hid_control import controller
        if controller(self) is not None:
            from .ble_observation import main_focus
            component = main_focus(windows)
            if not component or component[0] != package:
                raise LayoutUnavailable
            lines=[line for line in lines if b"mCurrentFocus=null" not in line]
        if len(lines)!=1:
            from .foreground_focus import ambiguous_virtual_focus
            verified=ambiguous_virtual_focus(self,windows)
            if verified is None or verified[1]!=package.encode():raise LayoutUnavailable
            return verified[0],verified[2]
        match=re.search(rb"\bu(\d+)\s+"+re.escape(package.encode())+rb"/([A-Za-z0-9_.$]+)(?:\s|\})",lines[0])
        if not match:raise LayoutUnavailable
        return match.group(1),match.group(2)

    def keyboard_visible(self):
        """Read only the Android IME visibility bit. Unknown is never false."""
        data=self.shell("dumpsys","input_method")
        states=re.findall(rb"\bmInputShown=(true|false)\b",data)
        return states[0]==b"true" if states and len(set(states))==1 else None

    def ime_top(self):
        """Native window inset, not a guessed keyboard height."""
        data=self.shell("dumpsys","window")
        matches=re.findall(rb"type=ime frame=\[(\d+),(\d+)\]\[(\d+),(\d+)\][^\r\n]*?visible=true",data)
        tops={int(t) for l,t,r,b in matches if int(r)>int(l) and int(b)>int(t)>0}
        return next(iter(tops)) if len(tops)==1 else None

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
