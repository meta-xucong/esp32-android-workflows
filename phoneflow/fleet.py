"""Bounded, device-local queues for explicitly assigned presets and read batches."""

import json
import time
import tomllib
from collections import defaultdict, deque
from concurrent.futures import FIRST_COMPLETED, Future, wait
from dataclasses import dataclass, field
from pathlib import Path
from threading import Event, Thread
from time import monotonic
from uuid import uuid4

from . import entry, fleet_store, fleet_templates, live, runtime, tasks
from .catalog import presets_for
from .device.commands import DeviceOffline
from .storage import open_store

PRESETS = frozenset(presets_for("fleet"))


def run(work_dir, path, *, configured=False, brief=False):
    plan = json.loads(path.read_text(encoding="utf-8-sig"))
    workers = plan.get("workers", 2)
    devices = plan["devices"]
    if "split" in plan:
        from .templates import split
        if "jobs" in plan:
            raise ValueError("Choose split or explicit jobs")
        jobs = split(work_dir, devices, plan["split"], PRESETS)
    else:
        jobs = plan["jobs"]
    budget = plan.get("queue_seconds", 180)
    worker_seconds = plan.get("worker_seconds")
    if worker_seconds is not None and (type(worker_seconds) is not int or not 1 <= worker_seconds <= 86400):
        raise ValueError("Expected a positive worker time limit")
    if (type(workers) is not int or not 1 <= workers <= 8 or not isinstance(devices, dict)
            or type(budget) is not int or not 1 <= budget <= 86400
            or not isinstance(jobs, list) or not 1 <= len(jobs) <= 10000):
        raise ValueError("Invalid fleet limits")
    for job in jobs:
        alias = job["device"]
        if (not alias or alias not in devices or set(job) - {"device", "preset", "params", "batch"}
                or ("preset" in job) == ("batch" in job)
                or "preset" in job and job["preset"] not in PRESETS
                or "batch" in job and ("params" in job or not isinstance(job["batch"], dict))):
            raise ValueError("Expected an assigned preset or independent read batch")

    profiles = {}
    defaults, timeouts = {}, {}
    owners = defaultdict(list)
    if configured:
        for alias in dict.fromkeys(job["device"] for job in jobs):
            try:
                config = (path.parent / devices[alias]).resolve()
                settings, serial, service = live.binding(config, alias)
                profile = settings["_binding"]
            except (ValueError, TypeError, KeyError, OSError, live.DeviceNotConfigured) as error:
                profiles[alias] = type(error).__name__
                continue
            if not profile["stable"]:
                profiles[alias] = "DeviceMismatch"
                continue
            for value in {serial, service, settings["device"].get("usb_serial"), profile["device_id"]} - {None, ""}:
                owners[value].append(alias)
            # Route labels and logical IDs can differ while a USB and its
            # inferred/explicit TLS physical serial own the same handset lock.
            owners["physical_lock", settings["_lock_key"]].append(alias)
            from .board_routing import account_profiles
            from .device.input_port import execution_mode, mode_generation
            profiles[alias] = {"config": str(config), "binding": profile,
                               "accounts": account_profiles(settings),
                               "input": {"mode": execution_mode(settings["device"]),
                                         "generation": mode_generation(settings["device"])}}
            defaults[alias] = settings.get("presets", {})
            timeout = settings.get("execution", {}).get("run_timeout_s", 180)
            if type(timeout) in (int, float) and timeout > 0:
                timeouts[alias] = timeout + 30
        for group in owners.values():
            if len(group) > 1:
                for alias in group:
                    profiles[alias] = "DeviceMismatch"

    definition = {"workers": workers, "queue_seconds": budget, "profiles": profiles,
                  "timeouts": timeouts, "worker_seconds": worker_seconds,
                  **fleet_templates.freeze(jobs, defaults)}
    with open_store(work_dir) as store:
        fleet_id = fleet_store.create(store, definition, "adb" if configured else "mock")
    return resume(work_dir, fleet_id, configured=configured, brief=brief)


def resume(work_dir, fleet_id, *, configured=False, brief=False):
    with tasks.ownership(work_dir, "fleet/" + fleet_id), open_store(work_dir) as store:
        saved = fleet_store.pending(store, fleet_id)
        if not saved:
            result = fleet_store.result(store, fleet_id, brief=brief, owner=True)
            if (result["mode"] == "adb") != configured:
                raise runtime.DeviceMismatch
            return result
        mode, plan = fleet_store.load(store, fleet_id)
        if (mode == "adb") != configured:
            raise runtime.DeviceMismatch
        token = uuid4().hex
        signal = tasks.marker(work_dir, token)
        fleet_store.set_generation(store, fleet_id, token)
        try:
            schedule(store, fleet_id, plan, saved, signal)
        except KeyboardInterrupt:
            # schedule has notified its workers. Keep the plan ID
            # in the normal summary so Ctrl+C can be followed by fleet-resume.
            pass
        finally:
            fleet_store.set_generation(store, fleet_id, None)
            try:
                signal.unlink(missing_ok=True)
            except OSError:
                pass  # Each new session has its own generation.
        return fleet_store.result(store, fleet_id, brief=brief, mode=mode, plan=plan, owner=True)


def execute(work_dir, job, profile, previous, reserved, event, signal, templates):
    if event.is_set() or signal.exists():
        return {"status": "interrupted", "reason": "QueueCancelled"}
    if isinstance(profile, str):
        return {"status": "failed", "error": profile}
    if "error" in job:
        return {"status": "failed", "error": job["error"]}
    if profile is None:
        route = {"mock_alias": "mock/" + job["device"]}
    else:
        # An older queued first-run definition has no account/input admission
        # evidence. Never adopt today's possibly different scope by resuming it.
        accounts, input_scope = profile.get("accounts"), profile.get("input")
        if not isinstance(accounts, dict) or not isinstance(input_scope, dict):
            return {"status": "interrupted", "error": "DeviceMismatch"}
        route = {"device": job["device"], "config": Path(profile["config"]),
                 "expected_binding": profile["binding"],
                 "expected_profiles": accounts, "expected_input": input_scope}
    if previous:
        args = {"run_id": previous}
    elif templates is not None:
        args = {"reserved_id": reserved, "frozen": fleet_templates.expand(job, templates)}
    else:
        args = {"reserved_id": reserved, "preset": job.get("preset"),
                "params": job.get("params"), "batch_plan": job.get("batch")}
    try:
        return entry.launch(work_dir, **args, **route, stop=event)
    except (tasks.AlreadyRunning, runtime.DeviceMismatch, live.DeviceNotConfigured, DeviceOffline) as error:
        return {"status": "interrupted", "error": type(error).__name__}
    except (OSError, tomllib.TOMLDecodeError) as error:
        # A formerly bound profile can be temporarily unavailable on resume.
        return {"status": "interrupted" if profile else "failed", "error": type(error).__name__}
    except Exception as error:
        return {"status": "failed", "error": type(error).__name__}


STOP_GRACE = 5.0


@dataclass
class Worker:
    alias: str
    index: int
    deadline: float
    event: Event = field(default_factory=Event)
    stopping: float | None = None
    reason: str | None = None

    def cancel(self, now, reason):
        if self.stopping is None:
            self.stopping = now
            self.reason = reason
            self.event.set()


def start_worker(worker, root, fleet_id, plan, previous, reserved, signal):
    future = Future()

    def work():
        try:
            # Keep the alias reserved even if the coordinator has stopped waiting.
            with tasks.ownership(root, f"worker/{fleet_id}/{worker.alias}"):
                result = execute(root, plan["jobs"][worker.index], plan["profiles"].get(worker.alias),
                                 previous, reserved, worker.event, signal, plan.get("templates"))
        except tasks.AlreadyRunning:
            result = {"status": "interrupted", "reason": "WorkerUnresponsive"}
        except BaseException as exc:
            future.set_exception(exc)
            return
        future.set_result(result)

    Thread(target=work, daemon=True, name="fleet-reader").start()
    return future


def schedule(store, fleet_id, plan, saved, signal):
    queues = defaultdict(deque)
    for i in saved:
        queues[plan["jobs"][i]["device"]].append(i)
    ready, pending, stalled = deque(queues), {}, set()
    started = time.monotonic()
    workers = plan["workers"]

    def interrupt(index, reason):
        fleet_store.record(store, fleet_id, index, {"status": "interrupted", "reason": reason})

    try:
        while ready or pending:
            stopping = signal.exists()
            if stopping:
                ready.clear()
            stalled = {f for f in stalled if not f.done()}
            while ready and len(pending) + len(stalled) < workers and not signal.exists():
                alias = ready.popleft()
                index = queues[alias].popleft()
                previous = saved[index]
                queued = time.monotonic() - started
                reserved = fleet_store.claim(store, fleet_id, index, round(queued * 1000))
                if signal.exists():
                    interrupt(index, "QueueCancelled")
                    break
                if not previous and queued >= plan["queue_seconds"]:
                    fleet_store.record(store, fleet_id, index, {"status": "skipped", "error": "QueueTimeout"})
                    if queues[alias]:
                        ready.append(alias)
                    continue
                budget = plan.get("worker_seconds") or plan.get("timeouts", {}).get(alias, 210)
                worker = Worker(alias, index, monotonic() + budget)
                try:
                    future = start_worker(worker, store.work_dir, fleet_id, plan, previous, reserved, signal)
                except RuntimeError:
                    interrupt(index, "WorkerLost")
                    continue
                pending[future] = worker
            if not pending:
                if stalled:
                    break  # No free slot. Keep the rest queued for explicit recovery.
                continue
            finished, waiting = wait(pending, timeout=.08, return_when=FIRST_COMPLETED)
            now = monotonic()
            for future in waiting:
                worker = pending[future]
                if stopping or now >= worker.deadline:
                    worker.cancel(now, "QueueCancelled" if stopping else "WorkerTimeout")
                if worker.stopping is not None and now - worker.stopping >= STOP_GRACE:
                    interrupt(worker.index, "WorkerUnresponsive")
                    stalled.add(future)
                    del pending[future]
            for future in finished:
                worker = pending.pop(future)
                try:
                    result = future.result()
                except KeyboardInterrupt:
                    interrupt(worker.index, "QueueCancelled")
                    raise
                except Exception:
                    interrupt(worker.index, "WorkerLost")
                    continue
                if result["status"] == "interrupted" and worker.reason:
                    result.setdefault("reason", worker.reason)
                fleet_store.record(store, fleet_id, worker.index, result)
                if queues[worker.alias] and result["status"] != "interrupted":
                    ready.append(worker.alias)
    finally:
        for worker in pending.values():
            worker.event.set()
        if pending:
            _, unfinished = wait(pending, timeout=STOP_GRACE)
            for future, worker in pending.items():
                interrupt(worker.index, "WorkerUnresponsive" if future in unfinished else "QueueCancelled")
