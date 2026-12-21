"""Explicit device binding, independent of the offline fixture registry."""

import tomllib
from pathlib import Path

from . import local, ownership, runtime
from .adapters import wechat
from .adapters.douyin_live import Douyin
from .adapters.xhs_live import Xiaohongshu
from .device.android import Android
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
    serial, service, key, identity = ownership.route(device)
    settings["_lock_key"] = key
    settings["_binding"] = identity
    return settings, serial, service


def enroll(work_dir, config, alias):
    settings, _, _ = binding(config, alias)
    identity = settings["_binding"]
    return {"status": "completed", "device_id": identity["device_id"],
            "scope": ownership.enroll(work_dir, identity)}


def bind_legacy(work_dir, config, alias, run_id):
    """An explicit, offline migration for the operator's own pre-M10 read run."""
    import json
    from .storage import open_store
    from .tasks import ownership as acquire
    settings, _, _ = binding(config, alias)
    target = settings["_binding"]
    with acquire(work_dir, run_id), open_store(work_dir) as store, store.db:
        store.db.execute("BEGIN IMMEDIATE")
        source = store.snapshot(run_id)
        if (source.get("mode") != "adb" or source.get("device") != alias or not target["stable"]
                or "binding" in source or "permit_digest" in source
                or store.db.execute("SELECT 1 FROM dispatches WHERE run_id=?", (run_id,)).fetchone()):
            raise runtime.DeviceMismatch
        source["binding"] = target
        store.db.execute("UPDATE runs SET snapshot=? WHERE run_id=?", (json.dumps(source), run_id))
    return {"status": "completed", "run_id": run_id, "device_id": target["device_id"]}


def recovery_seconds(settings, *, default=15):
    wait = settings.get("execution", {}).get("wireless_recovery_s", default)
    if type(wait) is not int or not 0 <= wait <= 120:
        raise ValueError("Expected wireless_recovery_s from 0 to 120")
    return wait


def execute(work_dir: Path, *, alias, config, snapshot=None, run_id=None, permit=None, stop=None, part=None,
            expected_binding=None, reserved_id=None):
    settings, serial, service = binding(config, alias)
    if expected_binding is not None and expected_binding != settings["_binding"]:
        raise runtime.DeviceMismatch
    if snapshot is not None and run_id is None and permit is None:
        # Keep only configured account aliases. Never copy app settings or allowed recipients.
        profiles = {key: value["profile"] for key, value in settings.get("apps", {}).items()
                    if isinstance(value, dict) and isinstance(value.get("profile"), str)}
        snapshot = {**snapshot, "source_profiles": profiles}
    limits = settings.get("execution", {})
    control = Control(stop=stop, run_timeout=limits.get("run_timeout_s", 180),
                      call_timeout=limits.get("call_timeout_s", 10))
    wait = recovery_seconds(settings)
    phone = Android.adb(settings["device"].get("adb_path", "adb"), serial, control, wireless_service=service)
    return runtime.execute(
        work_dir, snapshot=snapshot, run_id=run_id, reserved_id=reserved_id, mode="adb", alias=alias,
        build_actions=lambda _: registry(phone, settings.get("apps", {})),
        control=control, foreground=Foreground(settings["_lock_key"]), permit=permit, part=part,
        binding=settings["_binding"],
        recover_device=(lambda: phone.reconnect_once(wait)) if wait and service and not permit else None,
    )
