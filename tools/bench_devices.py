"""Run simulated device actions across workers in a temporary local SQLite store."""

import argparse
import json
import math
import sys
import tempfile
import time
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from phoneflow import runtime, tasks
from phoneflow.runner import Action
from phoneflow.storage import open_store


def run_job(root, slot, index):
    entered = []
    alias = f"mock/bench-{slot}"
    started = time.monotonic_ns()

    def hold(ctx):
        entered.append(time.monotonic_ns())
        time.sleep(.075 if index % 13 == 0 else .015)
        entered.append(time.monotonic_ns())
        return {}

    result = runtime.execute(root, alias=alias, build_actions=lambda _: {"demo.hold": Action(hold, device=True)},
                             snapshot={"flow": {"name": "bench", "steps": [{"id": "hold", "action": "demo.hold"}]}})
    if result["status"] != "completed" or len(entered) != 2:
        raise RuntimeError("Unexpected synthetic job outcome")
    return alias, result["run_id"], started, *entered


def summary(rows):
    by_target = defaultdict(list)
    timeline = []
    for alias, _, start, begin, end in rows:
        by_target[alias].append((begin, end, (begin - start) / 1e6))
        timeline.extend(((begin, 1), (end, -1)))
    active = peak = 0
    for _, delta in sorted(timeline):
        active += delta
        peak = max(peak, active)
    waits = {}
    for alias, intervals in by_target.items():
        intervals.sort()
        if any(a[1] > b[0] for a, b in zip(intervals, intervals[1:])):
            raise RuntimeError("Overlapping device actions")
        values = sorted(v[2] for v in intervals)
        waits[alias] = {name: round(values[math.ceil(p * len(values)) - 1], 2)
                        for name, p in (("p50", .5), ("p95", .95), ("max", 1))}
    return {"count": len(rows), "peak": peak, "wait_ms": waits}


def exercise(executor, width, count):
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp)
        with open_store(root):
            pass
        with executor(max_workers=min(8, 2 * width)) as pool:
            futures = [pool.submit(run_job, root, i % width, i) for i in range(count)]
            rows = [f.result(timeout=90) for f in futures]
        with open_store(root) as store:
            actual = dict(store.db.execute("SELECT run_id,device FROM runs"))
            if actual != {r[1]: r[0] for r in rows} or len(actual) != count:
                raise RuntimeError("Lost task or changed device")
            if store.db.execute("PRAGMA quick_check").fetchone() != ("ok",):
                raise RuntimeError("Store failed integrity check")
        if tasks.status(root, active=True)["active"]:
            raise RuntimeError("Active tasks remain")
        return summary(rows)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--count", type=int, default=100)
    args = parser.parse_args()
    if not 8 <= args.count <= 10000:
        parser.error("Expected 8 to 10000 tasks per case")
    for executor in (ThreadPoolExecutor, ProcessPoolExecutor):
        for width in (1, 2, 4, 8):
            print(json.dumps({"pool": executor.__name__, "devices": width,
                              **exercise(executor, width, args.count)}), flush=True)
