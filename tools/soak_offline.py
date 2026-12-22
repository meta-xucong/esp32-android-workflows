"""Bounded, offline-only acceptance. Always create a new, isolated output directory."""

import argparse
import json
import math
import os
import shutil
import sqlite3
import statistics
import subprocess
import sys
import threading
import time
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from phoneflow import __version__, archive, runtime, stress, tasks
from phoneflow.device.commands import DeviceOffline
from phoneflow.publishing import Permit
from phoneflow.runner import Action
from tools.bench_devices import exercise

MIB = 1024 ** 2
QUICK = (300, 0, 0)
LONG = ((0, 8 * 3600, 30), (0, 24 * 3600, 120))


def write_state(root, report):
    report["updated_utc"] = datetime.now(UTC).isoformat()
    temp = root / "status.tmp"
    temp.write_text(json.dumps(report, indent=2) + "\n", encoding="utf8")
    temp.replace(root / "status.json")


def resources():
    values = {"threads": threading.active_count()}
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes

        class Memory(ctypes.Structure):
            _fields_ = [("cb", wintypes.DWORD), ("faults", wintypes.DWORD),
                        ("peak", ctypes.c_size_t), ("working", ctypes.c_size_t),
                        ("other", ctypes.c_size_t * 7)]

        stats, handles = Memory(), wintypes.DWORD()
        stats.cb = ctypes.sizeof(stats)
        handle = ctypes.c_void_p(-1)
        if ctypes.windll.psapi.GetProcessMemoryInfo(handle, ctypes.byref(stats), stats.cb):
            values["rss_mib"] = round(stats.working / MIB, 2)
        if ctypes.windll.kernel32.GetProcessHandleCount(handle, ctypes.byref(handles)):
            values["handles"] = handles.value
    elif Path("/proc/self/status").exists():
        for line in Path("/proc/self/status").read_text().splitlines():
            if line.startswith("VmRSS:"):
                values["rss_mib"] = round(int(line.split()[1]) / 1024, 2)
        values["handles"] = len(list(Path("/proc/self/fd").iterdir()))
    return values


def percentile(rows, p=.95):
    return round(sorted(rows)[math.ceil(p * len(rows)) - 1], 2)


def check_batch(root, number):
    faults = number % 5 == 0
    result = stress.start(root, topics=4, posts=2, screens=2, comment_screens=3,
                          comments=32, faults=faults)
    expected = ("partial", 12, 352, 1) if faults else ("completed", 12, 384, 0)
    if tuple(result.get(k) for k in ("status", "posts", "comments", "gaps")) != expected:
        raise RuntimeError("Unexpected batch counts")
    if not result.get("stress", {}).get("path"):
        raise RuntimeError("Missing metrics")
    return result


def dummy_publication(root, run_id=None):
    """Local counter only. The child exits before the outcome can be recorded."""
    def invoke():
        if run_id:
            (root / "repeated").touch()
            raise AssertionError("Repeated dispatch")
        os._exit(73)

    grant = Permit("00000000-0000-4000-8000-000000000077", "probe", {})
    return runtime.execute(root, snapshot={"flow": {"name": "local-test", "steps": [
        {"id": "dispatch", "action": "probe"}]}}, run_id=run_id, permit=grant,
        build_actions=lambda _: {"probe": Action(lambda _: invoke, publish=True)})


def faults(root):
    """Isolate fault jobs so the measured workload has no publication records."""
    from tempfile import TemporaryDirectory
    with TemporaryDirectory(dir=root) as folder:
        probe = Path(folder)
        proc = subprocess.run([sys.executable, str(Path(__file__).resolve()), "--child", str(probe)],
                              cwd=probe, timeout=20, capture_output=True)
        if proc.returncode != 73:
            raise RuntimeError("Could not reproduce interruption")
        saved = tasks.status(probe)
        recovered = dummy_publication(probe, saved["run_id"])
        if (recovered.get("unknown") != 1 or tasks.stats(probe)["incomplete"] != 1
                or (probe / "repeated").exists()):
            raise RuntimeError("Unknown result was not preserved")
        lost = runtime.execute(probe, snapshot={"flow": {"name": "offline", "steps": [
            {"id": "step", "action": "read"}]}},
            build_actions=lambda _: {"read": Action(lambda _: offline_failure(), device=True)})
        if lost["status"] != "interrupted":
            raise RuntimeError("Expected to suspend")
        resumed = runtime.execute(probe, run_id=lost["run_id"],
                                  build_actions=lambda _: {"read": Action(lambda _: {}, device=True)})
        if resumed["status"] != "completed":
            raise RuntimeError("Recovery failed")
        with patch("phoneflow.excel.export", side_effect=PermissionError):
            failed = stress.start(probe, topics=1, comments=4)
        if failed["status"] != "partial" or not archive.export(probe, failed["run_id"])["rows"]:
            raise RuntimeError("Cannot rebuild blocked workbook")
        if tasks.status(probe, active=True)["active"]:
            raise RuntimeError("Orphan worker")
    exercise(ProcessPoolExecutor, 2, 8)
    return ["crash_unknown", "disconnect_resume", "locked_export", "process_contention"]


def offline_failure():
    raise DeviceOffline


def inspect_store(root):
    local = root / ".local"
    files = [local / "runs.sqlite3", *local.glob("runs.sqlite3-*")]
    size = sum(f.stat().st_size for f in files if f.is_file())
    total = sum(f.stat().st_size for f in root.rglob("*") if f.is_file())
    if total > 512 * MIB or shutil.disk_usage(root).free < 1024 * MIB:
        raise RuntimeError("Disk budget exceeded")
    if tasks.status(root, active=True)["active"]:
        raise RuntimeError("Orphan worker")
    return {**resources(), "store_mib": round(size / MIB, 2), "size_mib": round(total / MIB, 2),
            "lease_files": len(list((local / "leases").glob("*.sqlite3"))), "active": 0}


def check_database(root):
    with closing(sqlite3.connect(root / ".local" / "runs.sqlite3", timeout=3)) as db:
        if db.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
            raise RuntimeError("Integrity check failed")
        if db.execute("SELECT count(*) FROM dispatches").fetchone()[0]:
            raise RuntimeError("Unexpected dispatch")
        for raw, in db.execute("SELECT counters FROM run_stats"):
            counters = json.loads(raw)
            if any(counters.get(k) for k in ("device_calls", "host_calls", "screenshots")):
                raise RuntimeError("Unexpected external calls")


def trend(samples, duration):
    result = {}
    for metric, limit in (("handles", 32), ("threads", 4), ("rss_mib", 64)):
        first = [s[metric] for s in samples if metric in s and 300 <= s["elapsed_s"] < 3900]
        last = [s[metric] for s in samples if metric in s and s["elapsed_s"] >= duration - 3600]
        if first and last:
            delta = round(statistics.median(last) - statistics.median(first), 2)
            result[metric] = delta
            if delta > limit:
                raise RuntimeError("Resource growth requires review: " + metric)
    return result


def run_phase(root, report, name, settings):
    count, duration, cadence = settings
    folder = root / name
    folder.mkdir()
    state = {"name": name, "target_s": duration, "cadence_s": cadence, "batches": 0,
             "fault_checks": 0, "status": "running"}
    report["phases"].append(state)
    write_state(root, report)
    start, samples, times, counts = time.monotonic(), [], [], Counter()
    due = start
    while True:
        if (root / "STOP").exists():
            raise InterruptedError
        now = time.monotonic()
        if duration and now - due > max(90, cadence):
            raise RuntimeError("Sampling interrupted")
        if duration and now >= start + duration:
            if state["batches"] < int(duration / cadence) * .99:
                raise RuntimeError("Not enough real-time samples")
            break
        if now < due:
            time.sleep(min(2, due - now))
            continue
        n = state["batches"] + 1
        result = check_batch(folder, n)
        times.append((time.monotonic() - now) * 1000)
        counts[result["status"]] += 1
        counts["comments"] += result["comments"]
        counts["gaps"] += result["gaps"]
        state.update(batches=n, **counts)
        events = []
        if duration and (n - 1) % max(1, round(3600 / cadence)) == 0:
            events = faults(root)
            state["fault_checks"] += 1
        if duration or n == 1 or n % 25 == 0 or n == count:
            sample = {"elapsed_s": round(time.monotonic() - start, 2), "batch": n,
                      "batch_ms": round(times[-1], 2), "events": events,
                      "injected_timeouts": n % 5 == 0, **inspect_store(folder)}
            samples.append(sample)
            state.update(last=sample, p95_ms=percentile(times), max_ms=round(max(times), 2))
            with (folder / "samples.jsonl").open("a", encoding="utf8") as stream:
                print(json.dumps(sample), file=stream)
            write_state(root, report)
        if count and n >= count:
            break
        due = start + cadence * n
    check_database(folder)
    if duration >= 7200:
        state["median_drift"] = trend(samples, duration)
    state.update(status="passed", elapsed_s=round(time.monotonic() - start, 2),
                 calls=0, submissions=0, database="ok")
    write_state(root, report)


def run(root, phases):
    root.mkdir(parents=True, exist_ok=False)
    report = {"version": __version__, "started_utc": datetime.now(UTC).isoformat(),
              "pid": os.getpid(), "status": "running", "phases": []}
    try:
        for name, settings in phases:
            run_phase(root, report, name, settings)
    except BaseException as exc:
        state = "stopped" if isinstance(exc, (KeyboardInterrupt, InterruptedError)) else "failed"
        if report["phases"]:
            report["phases"][-1]["status"] = state
        report.update(status=state, error=type(exc).__name__)
        write_state(root, report)
        raise
    report["status"] = "passed"
    write_state(root, report)
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, nargs="?")
    parser.add_argument("--long", action="store_true", help="After 300 batches, run 8h then 24h")
    parser.add_argument("--child", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.child:
        # Windows runners may spell the same temp directory with a short (8.3) path.
        if not args.child.samefile(Path.cwd()) or any(args.child.iterdir()):
            parser.error("Expected a fresh temporary child directory")
        dummy_publication(args.child)
        sys.exit(1)
    if not args.output:
        parser.error("Use a new output directory")
    stages = [("quick", QUICK)]
    if args.long:
        stages.extend(zip(("8h", "24h"), LONG))
    print(json.dumps(run(args.output.resolve(), stages)))
