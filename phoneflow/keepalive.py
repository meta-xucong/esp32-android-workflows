"""Opt-in, time-limited traffic for a paired ADB connection. No UI or settings changes."""

import time

from .device.input_port import mode_options
from .device.android import Android
from .device.commands import BudgetExpired, CommandError, Control, StopRequested
from .device.queue import Foreground
from .live import binding, recovery_seconds


def _pulse(phone, foreground, counts, wait=0):
    if not foreground.try_acquire():
        counts["busy"] += 1
        return
    try:
        try:
            phone.shell("true")
        except CommandError:
            phone.control.remaining()
            counts["retries"] += 1
            if wait and phone.disconnected:
                foreground.release()
                phone.reconnect_once(wait)
                if not foreground.try_acquire():
                    counts["busy"] += 1
                    return
            phone.shell("true")
        counts["pulses"] += 1
    finally:
        foreground.release()


def run(config, alias, *, seconds, interval, stop=None):
    if seconds <= 0 or interval <= 0:
        raise ValueError("Positive duration and interval required")
    settings, serial, service = binding(config, alias)
    if settings["device"].get("driver")=="cast":
        return {"status":"failed","error":"UseBleDeviceOnline"}
    limit = settings.get("execution", {}).get("call_timeout_s", 10)
    from .resident_keepalive import wireless_ready
    wait = recovery_seconds(settings, default=0) if wireless_ready(settings,serial,service) else 0
    control = Control(run_timeout=seconds, call_timeout=min(limit, 4), stop=stop)
    phone = Android.adb(settings["device"].get("adb_path", "adb"), serial, control,
                        wireless_service=service, usb_serial=settings["device"].get("usb_serial"), **mode_options(settings))
    key = settings["_lock_key"]
    owner, foreground = Foreground("keepalive/" + key), Foreground(key)
    if not owner.try_acquire():
        return {"status": "failed", "error": "AlreadyRunning"}
    started = time.monotonic()
    counts = {"pulses": 0, "busy": 0, "retries": 0}
    result = {"status": "completed"}
    try:
        while time.monotonic() < control.deadline:
            control.remaining()
            _pulse(phone, foreground, counts, wait)
            # Hold no device lock while waiting. Never catch up on missed intervals.
            until = min(control.deadline, time.monotonic() + interval)
            while (delay := until - time.monotonic()) > 0:
                if control.stop.wait(min(delay, .5)):
                    raise StopRequested
    except (StopRequested, KeyboardInterrupt):
        result = {"status": "interrupted", "reason": "stopped"}
    except (CommandError, BudgetExpired, OSError) as exc:
        result = {"status": "interrupted", "error": type(exc).__name__}
    finally:
        owner.release()
    return {**result, **counts, "elapsed_s": round(time.monotonic() - started, 1)}
