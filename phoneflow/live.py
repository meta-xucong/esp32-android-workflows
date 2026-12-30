"""Explicit device binding, independent of the offline fixture registry."""

import tomllib
from pathlib import Path

from . import local, ownership, runtime
from .adapters import wechat
from .adapters.douyin_live import Douyin
from .adapters.xhs_live import Xiaohongshu
from .device.input_port import mode_options, execution_mode, mode_generation, require_input_ready, input_scope as control_scope, valid_scope
from .device.android import Android, SerialBoundTcp
from .device.commands import Control
from .device.queue import Foreground
from .runner import Action


class DeviceNotConfigured(Exception):
    """The requested local alias has no enabled ADB binding."""


def registry(phone, apps, inbox_device=None):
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

    from .adapters.forward import Forward
    from .adapters.private_note import registry as note_registry
    dy=Douyin(phone, apps.get("douyin", {}))
    xhs=Xiaohongshu(phone, apps.get("xhs", {}))
    return {
        **local.registry(),
        **wechat.registry(phone, apps.get("wechat", {}), inbox_device),
        **dy.registry(),
        **Forward(dy,"douyin","com.ss.android.ugc.aweme").registry(),
        **note_registry(phone,"douyin","com.ss.android.ugc.aweme"),
        **xhs.registry(),
        **Forward(xhs,"xhs","com.xingin.xhs").registry(),
        **note_registry(phone,"xhs","com.xingin.xhs"),
        "android.settings": Action(settings, device=True),
        "android.home": Action(home, device=True),
        "android.back": Action(back, device=True, retry_safe=False),
    }


def binding(config, alias):
    settings = tomllib.loads(config.read_text(encoding="utf-8"))
    device = settings.get("device", {})
    if (device.get("driver") not in ("adb","cast") or alias != device.get("alias")
            or not device.get("serial")):
        raise DeviceNotConfigured
    if device["driver"]=="cast":
        from .device.cast_transport import validate
        try:validate(settings)
        except (ValueError,TypeError,KeyError,AttributeError):raise DeviceNotConfigured from None
    elif "cast_pin" in device or "cast_host" in device:
        raise DeviceNotConfigured
    execution_mode(device)
    mode_generation(device)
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
            expected_binding=None, reserved_id=None, reference_check=None,expected_profiles=None,owner_background=False,screen_recovery_factory=None,expected_input=None):
    settings, serial, service = binding(config, alias)
    try:
        input_scope=control_scope(settings)
    except ValueError as exc:
        raise runtime.DeviceMismatch from exc
    if expected_input is not None and (not valid_scope(expected_input) or expected_input!=input_scope):
        raise runtime.DeviceMismatch
    require_input_ready(settings)
    if expected_binding is not None and expected_binding != settings["_binding"]:
        raise runtime.DeviceMismatch
    # Freeze logical account identities, not account contents, credentials or
    # device-specific UI parameters. New runs can never inherit another
    # device or a subsequently changed app account for a resume/repair.
    from .board_routing import account_profiles
    profiles=account_profiles(settings)
    if expected_profiles is not None and expected_profiles!=profiles:raise runtime.DeviceMismatch
    hardware = {k:input_scope[k] for k in ("hid_profile",) if k in input_scope}
    if snapshot is not None and run_id is None and hardware:
        if "hid_profile" in snapshot and snapshot["hid_profile"]!=hardware["hid_profile"]:
            raise runtime.DeviceMismatch
        snapshot = {**snapshot, **hardware}
    if permit is None and (run_id is not None or snapshot is not None and snapshot.get("source_run_id")):
        # Before Android construction, connection observation, wake or queueing:
        # a saved run must first prove its own historical execution scope.
        from .storage import open_store
        with open_store(work_dir) as store:
            try:
                source=run_id if run_id is not None else snapshot["source_run_id"]
                historical=store.snapshot(source)
            except LookupError as exc:
                raise runtime.DeviceMismatch from exc
            apps=None if run_id is not None else (runtime.used_apps(snapshot) or None)
            runtime.check_history_chain(store,historical,settings["_binding"],profiles,input_scope,alias,apps)
    if snapshot is not None and run_id is None and permit is None:
        snapshot={**snapshot,"source_profiles":profiles,"source_reply_profile":settings.get("device",{}).get("reply_profile"),
                  "source_input":input_scope}
    limits = settings.get("execution", {})
    control = Control(stop=stop, run_timeout=limits.get("run_timeout_s", 180),
                      call_timeout=limits.get("call_timeout_s", 10))
    wait = recovery_seconds(settings)
    from .device.hid_control import attach, controller
    cast_only=settings["device"].get("driver")=="cast"
    if cast_only:
        from .device.cast import configured
        phone=configured(settings,control)
    else:
        phone = Android.adb(settings["device"].get("adb_path", "adb"), serial, control,
                            wireless_service=service, usb_serial=settings["device"].get("usb_serial"), **mode_options(settings))
        attach(phone, settings)
    from .adapters.wechat_inbox import identity
    device = identity(settings["_binding"], settings.get("apps", {}).get("wechat", {}))
    if not cast_only and service and snapshot is not None and (snapshot.get("wechat_inbox_identity") == device or
                                             snapshot.get("public_interaction")):
        # The earlier screen check may have resolved an mDNS alias. Use the same verified route.
        from .device import screen
        phone.transport = screen.connected_phone(settings, serial, service).transport
    def actions(frozen):
        if frozen.get("hid_profile") != hardware.get("hid_profile"):
            raise runtime.DeviceMismatch
        inbox_device = frozen.get("wechat_inbox_identity")
        if inbox_device is not None and inbox_device != device:
            raise runtime.DeviceMismatch
        result=registry(phone, settings.get("apps", {}), inbox_device)
        if reference_check is not None:
            from dataclasses import replace
            from .publishing import TargetUnavailable
            if not permit or not result[permit.action].publish:
                raise ValueError("A reference check must accompany a single publish request")
            original=result[permit.action]
            def guarded(ctx,**kwargs):
                if not reference_check():raise TargetUnavailable
                dispatch=original.execute(ctx,**kwargs)
                def send():
                    if not reference_check():raise TargetUnavailable
                    dispatch()
                return send
            result[permit.action]=replace(original,execute=guarded)
        return result

    from .assistant.screen_recovery import ScreenRecovery
    foreground=Foreground(settings["_lock_key"])
    # A second entrance can queue on the same physical phone. Its plan was
    # admitted before obtaining this lease; never use old captured configuration
    # if device/account/input scope changed while waiting or disconnected.
    def validate_lease():
        try:
            fresh,_,_=binding(config,alias)
            valid=(fresh["_binding"]==settings["_binding"] and fresh["_lock_key"]==settings["_lock_key"]
                   and account_profiles(fresh)==profiles
                   and control_scope(fresh)==input_scope)
        except (OSError,ValueError,KeyError,DeviceNotConfigured):
            raise runtime.DeviceMismatch from None
        if not valid:raise runtime.DeviceMismatch
    foreground.validate=validate_lease
    from .device.human_priority import observe
    with observe(phone,settings["_lock_key"],package="com.tencent.mm",background=owner_background):
        recovery=(ScreenRecovery(phone,work_dir,foreground=foreground)
                  if screen_recovery_factory is None else screen_recovery_factory(phone,foreground))
        if controller(phone):
            phone.hid.recover_screen=recovery
        return runtime.execute(
            work_dir, snapshot=snapshot, run_id=run_id, reserved_id=reserved_id, mode="adb", alias=alias,
            recover_screen=recovery,
            build_actions=actions,
            control=control, foreground=foreground, permit=permit, part=part,
            binding=settings["_binding"], profiles=profiles, input_scope=input_scope,
            recover_device=(lambda: phone.reconnect_once(wait)) if wait and not permit and (cast_only or service or isinstance(getattr(phone,"transport",None),SerialBoundTcp)) else None,
        )
