"""Shared lifecycle for offline, simulated and explicitly selected devices."""

import time
from pathlib import Path
from uuid import uuid4

from . import tasks
from .device.commands import Control, StopRequested
from .device.queue import Foreground
from .runner import Runner
from .storage import open_store


class DeviceMismatch(Exception):
    """A saved run must use its original mode and device alias."""


def execute(work_dir: Path, *, build_actions, snapshot=None, run_id=None,
            mode="mock", alias="mock", control=None, foreground=None, permit=None, part=None,
            recover_device=None):
    control = control or Control()
    start, previous = time.monotonic(), control.metrics.copy()
    foreground = foreground or Foreground(f"{mode}/{alias}", work_dir / ".local" / "locks")
    identity = run_id or uuid4().hex
    with tasks.ownership(work_dir, identity), open_store(work_dir) as store:
        if run_id is None:
            snapshot = {**snapshot, "mode": mode, "device": alias}
            if permit:
                snapshot["permit_digest"] = permit.fingerprint
            run_id = store.create(snapshot, identity)
            saved = {}
        else:
            snapshot, saved = store.load(run_id)
            if (snapshot.get("mode", "mock"), snapshot.get("device", "mock")) != (mode, alias):
                raise DeviceMismatch
            if permit and permit.fingerprint != snapshot.get("permit_digest"):
                raise PermissionError
        if "batch" in snapshot:
            from . import batch
            if permit:
                raise PermissionError
            batch.initialize(store, run_id, snapshot["batch"], part)
        elif part is not None:
            raise ValueError("Expected a batch")
        with tasks.managed(store, run_id, control):
            try:
                runner = Runner(store, run_id, work_dir, build_actions(snapshot), saved, control,
                                foreground, permit=permit, mode=mode, recover_device=recover_device)
                try:
                    if "batch" in snapshot:
                        batch.run(runner, snapshot, part)
                    else:
                        runner.run(snapshot["flow"])
                except (KeyboardInterrupt, StopRequested):
                    result = runner.summary("interrupted")
                else:
                    result = runner.summary()
            except Exception as exc:
                result = {"status": "failed", "run_id": run_id, "error": type(exc).__name__}
            if "batch" in snapshot:
                result["parts"] = tasks.parts(store.db, run_id)
                if result["status"] == "completed" and any(p["status"] != "completed" for p in result["parts"]):
                    result["status"] = "partial"
            tasks.complete(store, result, round((time.monotonic() - start) * 1000), control.metrics - previous)
        return result
