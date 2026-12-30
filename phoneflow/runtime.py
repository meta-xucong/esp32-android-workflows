"""Shared lifecycle for offline, simulated and explicitly selected devices."""

import json
import time
from pathlib import Path
from uuid import UUID, uuid4

from . import build_info, ownership, tasks
from .device.commands import Control, StopRequested
from .device.queue import Foreground
from .runner import Runner
from .storage import open_store


class DeviceMismatch(Exception):
    """A saved run must use its original mode and device alias."""


def execute(work_dir: Path, *, build_actions, snapshot=None, run_id=None,
            mode="mock", alias="mock", control=None, foreground=None, permit=None, part=None,
            recover_device=None, binding=None, reserved_id=None, recover_screen=None, profiles=None, input_scope=None):
    control = control or Control()
    start, previous = time.monotonic(), control.metrics.copy()
    cpu_start = time.process_time()
    if mode == "adb" and not binding:
        raise DeviceMismatch
    fence = ownership.Fence(work_dir, binding, permit) if permit and mode == "adb" else None
    if fence:
        fence.available()
    inbox_send=(permit is not None and permit.action=="wechat.inbox_send" and snapshot is not None
                and snapshot.get("flow",{}).get("name")=="wechat_inbox_send"
                and bool(snapshot.get("wechat_inbox_identity")))
    public_send=(permit is not None and permit.action in {"douyin.like","douyin.comment","douyin.reply",
                 "xhs.like","xhs.comment","xhs.reply","douyin.forward","xhs.forward"} and snapshot is not None and
                 snapshot.get("flow",{}).get("name")=="public_interaction" and bool(snapshot.get("source_run_id"))
                 and bool(snapshot.get("public_interaction")))
    if reserved_id is not None and (run_id is not None or (permit and not (inbox_send or public_send)) or UUID(reserved_id).hex != reserved_id):
        raise ValueError("Invalid reserved run ID")
    identity = run_id or reserved_id or uuid4().hex
    completed = None
    with tasks.ownership(work_dir, identity), open_store(work_dir) as store:
        if run_id is None:
            snapshot = {**snapshot, "mode": mode, "device": alias}
            snapshot["requires"] = build_info.requirements(snapshot)
            if binding:
                if source_id := snapshot.get("source_run_id"):
                    source=store.snapshot(source_id)
                    if input_scope is not None and not permit:
                        check_history_chain(store,source,binding,profiles,input_scope,alias,used_apps(snapshot) or None)
                    else:
                        check_binding(source,binding)
                        check_profiles(source,profiles,used_apps(snapshot) or None)
                if permit and permit.reply:
                    row = store.db.execute("SELECT run_id FROM reply_events WHERE request_id=?",
                                           (permit.request_id,)).fetchone()
                    if not row:
                        raise PermissionError
                    check_binding(store.snapshot(row[0]), binding)
                snapshot["binding"] = binding
            if permit:
                snapshot["permit_digest"] = permit.fingerprint
            run_id = store.create(snapshot, identity)
            saved = {}
        else:
            snapshot, saved = store.load(run_id)
            if mode == "mock" and alias == "mock" and snapshot.get("device", "").startswith("mock/"):
                alias = snapshot["device"]
            if (snapshot.get("mode", "mock"), snapshot.get("device", "mock")) != (mode, alias):
                raise DeviceMismatch
            if mode == "adb":
                if input_scope is not None and not permit:
                    check_history_chain(store,snapshot,binding,profiles,input_scope,alias)
                else:
                    check_binding(snapshot, binding)
                    check_profiles(snapshot,profiles)
            if permit and permit.fingerprint != snapshot.get("permit_digest"):
                raise PermissionError
            if not permit and part is None and "batch" not in snapshot and "stress" not in snapshot:
                completed = store.db.execute(
                    """SELECT summary FROM runs JOIN run_control USING(run_id)
                       WHERE run_id=? AND status='completed' AND summary IS NOT NULL""", (run_id,)).fetchone()
        if "batch" in snapshot:
            from . import batch
            if permit:
                raise PermissionError
            batch.initialize(store, run_id, snapshot["batch"], part)
        elif part is not None:
            raise ValueError("Expected a batch")
        foreground = foreground or Foreground(f"{mode}/{alias}", work_dir / ".local" / "locks")
        with tasks.managed(store, run_id, control):
            if completed:
                result = json.loads(completed[0])
                tasks.complete(store, result, round((time.monotonic() - start) * 1000), {})
                return result
            runner = None
            try:
                actions = build_actions(snapshot)
                if "stress" in snapshot:
                    from . import stress
                    actions = {k: a for k, a in actions.items() if k in stress.ACTIONS and not a.publish}
                runner = Runner(store, run_id, work_dir, actions, saved, control,
                                foreground, permit=permit, mode=mode, recover_device=recover_device, fence=fence, recover_screen=recover_screen)
                try:
                    if "repair" in snapshot:
                        control.deadline = min(control.deadline, time.monotonic() + snapshot["repair"]["seconds"])
                    if "batch" in snapshot:
                        batch.run(runner, snapshot, part)
                    else:
                        runner.run(snapshot["flow"])
                    result = runner.summary()
                    if "repair" in snapshot:
                        from .repair import finish
                        result = finish(runner, result)
                except (KeyboardInterrupt, StopRequested):
                    result = runner.summary("interrupted")
            except Exception as exc:
                result = {"status": "failed", "run_id": run_id, "error": type(exc).__name__}
            if "batch" in snapshot:
                result["parts"] = tasks.parts(store.db, run_id)
                if result["status"] == "completed" and any(p["status"] != "completed" for p in result["parts"]):
                    result["status"] = "partial"
            elapsed = round((time.monotonic() - start) * 1000)
            counters = control.metrics - previous
            if "stress" in snapshot and runner is not None:
                counters["cpu_ms"] = round((time.process_time() - cpu_start) * 1000)
                try:
                    result["stress"] = stress.save(runner, snapshot, result, elapsed, counters)
                except Exception as exc:
                    # A locked or unwritable diagnostics file cannot invalidate saved reads.
                    result["stress"] = {"error": type(exc).__name__}
            if control.stop.signal.exists():
                result["stop_result"] = "interrupted" if result["status"] == "interrupted" else "too_late"
            tasks.complete(store, result, elapsed, counters)
        return result


def check_binding(snapshot, binding):
    if not binding["stable"] or snapshot.get("mode") != "adb" or snapshot.get("binding") != binding:
        raise DeviceMismatch



def used_apps(snapshot):
    """Only compare accounts of platforms the frozen operation uses."""
    platforms={"wechat","xhs","douyin"}
    result=set()
    def visit(value):
        if isinstance(value,dict):
            action=value.get("action")
            if isinstance(action,str) and action.split(".",1)[0] in platforms:
                result.add(action.split(".",1)[0])
            for item in value.values():visit(item)
        elif isinstance(value,list):
            for item in value:visit(item)
    visit(snapshot.get("flow",{}))
    for part in snapshot.get("batch",{}).get("parts",[]):
        if part.get("platform") in platforms:result.add(part["platform"])
    return result


def check_profiles(snapshot,profiles,apps=None):
    if profiles is None:return
    saved=snapshot.get("source_profiles",{})
    if not isinstance(saved,dict):raise DeviceMismatch
    selected=used_apps(snapshot) if apps is None else apps
    if any(key in saved and saved[key]!=profiles.get(key) for key in selected):
        raise DeviceMismatch



def check_historical_scope(snapshot,binding,profiles,input_scope,apps=None):
    """Authorize history-based read continuation only with recorded evidence.

    Legacy reports remain readable/exportable; never infer original execution
    mode, generation, or a used account from today's device configuration.
    This is distinct from a fresh explicit publish permit or new read task.
    """
    check_binding(snapshot,binding)
    if "permit_digest" in snapshot:raise DeviceMismatch
    from .device.input_port import valid_scope
    saved=snapshot.get("source_input")
    if not valid_scope(input_scope):raise DeviceMismatch
    if input_scope["mode"]=="esp32":
        if snapshot.get("hid_profile")!=input_scope["hid_profile"]:raise DeviceMismatch
        # M80 saved the original ESP32 profile, accounts and physical binding
        # before mode generations existed. Never infer a later generation.
        if "source_input" not in snapshot and input_scope["generation"]==1:
            saved=input_scope
    elif "hid_profile" in snapshot:
        raise DeviceMismatch
    if not valid_scope(saved) or saved!=input_scope:raise DeviceMismatch
    selected=used_apps(snapshot) if apps is None else apps
    accounts=snapshot.get("source_profiles")
    if selected and (type(accounts) is not dict or type(profiles) is not dict or any(
            type(accounts.get(k)) is not str or not accounts[k] or accounts[k]!=profiles.get(k) for k in selected)):
        raise DeviceMismatch



def check_history_chain(store,snapshot,binding,profiles,input_scope,alias,apps=None):
    """A child read cannot launder a different original account via current metadata."""
    selected=used_apps(snapshot) if apps is None else apps
    seen=set()
    while True:
        if snapshot.get("device")!=alias:raise DeviceMismatch
        check_historical_scope(snapshot,binding,profiles,input_scope,selected)
        parent=snapshot.get("source_run_id")
        if parent is None:return
        if type(parent) is not str or not parent or parent in seen:raise DeviceMismatch
        seen.add(parent)
        try:snapshot=store.snapshot(parent)
        except LookupError:raise DeviceMismatch from None
