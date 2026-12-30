"""Standalone Settings exercise. No user-supplied text, app, or publish step."""

from .device.input_port import mode_options
from .device.android import Android
from .device.commands import BudgetExpired, CommandError, Control, StopRequested
from .device.queue import Foreground
from .device.text_input import prepare_text
from .live import binding

SEARCH = "android.settings.APP_SEARCH_SETTINGS"
PACKAGES = ("com.android.settings.intelligence", "com.android.settings")
SAMPLES = ("青山微风", "你好，世界！", "城市骑行 ESP32 42", "空　格 “引号” & %s", "夜空🌙")


def run(config, alias, *, stop=None):
    settings, serial, service = binding(config, alias)
    if "ble_navigation" in settings:
        return {"status": "failed", "error": "LegacyAdbEditorDisabled"}
    control = Control(run_timeout=55, call_timeout=settings.get("execution", {}).get("call_timeout_s", 10),
                      stop=stop)
    phone = Android.adb(settings["device"].get("adb_path", "adb"), serial, control,
                        wireless_service=service, usb_serial=settings["device"].get("usb_serial"), **mode_options(settings))
    lock = Foreground(settings["_lock_key"])
    if not lock.try_acquire():
        return {"status": "failed", "error": "DeviceBusy"}
    passed = 0
    try:
        activity = phone.shell("cmd", "package", "resolve-activity", "--brief", "-a", SEARCH)
        package = next((p for p in PACKAGES if any(line.startswith(p.encode() + b"/")
                                                    for line in activity.splitlines())), None)
        if not package:
            return {"status": "failed", "error": "SettingsSearchUnavailable"}
        writes = [prepare_text(phone, package, value, local_test=True) for value in SAMPLES]
        phone.start("-a", SEARCH, "-p", package)
        phone.pause(.9)
        for write in writes:
            write()
            passed += 1
        phone.require_focus(package)
        phone.key("HOME")
        return {"status": "completed", "passed": passed, "total": len(SAMPLES)}
    except (KeyboardInterrupt, StopRequested):
        return {"status": "interrupted", "passed": passed, "total": len(SAMPLES)}
    except (CommandError, BudgetExpired, OSError) as exc:
        return {"status": "failed", "error": type(exc).__name__, "passed": passed, "total": len(SAMPLES)}
    finally:
        lock.release()
