"""Shared lifecycle for offline, simulated and explicitly selected devices."""

from pathlib import Path

from .device.commands import Control, StopRequested
from .device.queue import Foreground
from .runner import Runner
from .storage import open_store


class DeviceMismatch(Exception):
    """A saved run must use its original mode and device alias."""


def execute(work_dir: Path, *, build_actions, snapshot=None, run_id=None,
            mode="mock", alias="mock", control=None, foreground=None, permit=None):
    control = control or Control()
    foreground = foreground or Foreground(f"{mode}/{alias}", work_dir / ".local" / "locks")
    with open_store(work_dir) as store:
        if run_id is None:
            snapshot = {**snapshot, "mode": mode, "device": alias}
            if permit:
                snapshot["permit_digest"] = permit.fingerprint
            run_id = store.create(snapshot)
            saved = {}
        else:
            snapshot, saved = store.load(run_id)
            if (snapshot.get("mode", "mock"), snapshot.get("device", "mock")) != (mode, alias):
                raise DeviceMismatch
            if permit and permit.fingerprint != snapshot.get("permit_digest"):
                raise PermissionError
            store.set_status(run_id, "running")
        try:
            runner = Runner(store, run_id, work_dir, build_actions(snapshot), saved, control,
                            foreground, permit=permit, mode=mode)
            try:
                runner.run(snapshot["flow"])
            except (KeyboardInterrupt, StopRequested):
                result = runner.summary("interrupted")
            else:
                result = runner.summary()
        except Exception as exc:
            result = {"status": "failed", "run_id": run_id, "error": type(exc).__name__}
        store.set_status(run_id, result["status"])
        return result
