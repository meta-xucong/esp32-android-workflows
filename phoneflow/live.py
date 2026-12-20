"""Explicit device binding, independent of the offline fixture registry."""

import tomllib
from pathlib import Path

from . import local, runtime
from .adapters import wechat
from .adapters.douyin_live import Douyin
from .adapters.xhs_live import Xiaohongshu
from .device.android import Android, bound_service
from .device.commands import Control
from .device.queue import Foreground
from .runner import Action


class DeviceNotConfigured(Exception):
    """The requested local alias has no enabled ADB binding."""


def registry(phone, apps):
    def settings(ctx):
        phone.start("-a", "android.settings.SETTINGS")
        phone.pause(0.5)
        return {"status": "submitted"}

    def home(ctx):
        phone.key("HOME")
        return {"status": "submitted"}

    def back(ctx):
        phone.key("BACK")
        return {"status": "submitted"}

    return {
        **local.registry(),
        **wechat.registry(phone, apps.get("wechat", {})),
        **Douyin(phone, apps.get("douyin", {})).registry(),
        **Xiaohongshu(phone, apps.get("xhs", {})).registry(),
        "android.settings": Action(settings, device=True),
        "android.home": Action(home, device=True),
        "android.back": Action(back, device=True, retry_safe=False),
    }


def binding(config, alias):
    settings = tomllib.loads(config.read_text(encoding="utf-8"))
    device = settings.get("device", {})
    if (device.get("driver") != "adb" or alias != device.get("alias")
            or not device.get("serial")):
        raise DeviceNotConfigured
    serial = device["serial"]
    service = device.get("wireless_service") or bound_service(serial)
    return settings, serial, service


def recovery_seconds(settings, *, default=15):
    wait = settings.get("execution", {}).get("wireless_recovery_s", default)
    if type(wait) is not int or not 0 <= wait <= 120:
        raise ValueError("Expected wireless_recovery_s from 0 to 120")
    return wait


def execute(work_dir: Path, *, alias, config, snapshot=None, run_id=None, permit=None, stop=None, part=None):
    settings, serial, service = binding(config, alias)
    limits = settings.get("execution", {})
    control = Control(stop=stop, run_timeout=limits.get("run_timeout_s", 180),
                      call_timeout=limits.get("call_timeout_s", 10))
    wait = recovery_seconds(settings)
    phone = Android.adb(settings["device"].get("adb_path", "adb"), serial, control, wireless_service=service)
    return runtime.execute(
        work_dir, snapshot=snapshot, run_id=run_id, mode="adb", alias=alias,
        build_actions=lambda _: registry(phone, settings.get("apps", {})),
        control=control, foreground=Foreground(service or serial), permit=permit, part=part,
        recover_device=(lambda: phone.reconnect_once(wait)) if wait and service and not permit else None,
    )
