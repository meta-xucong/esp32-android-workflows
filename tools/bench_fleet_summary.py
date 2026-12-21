"""Compare compacting full fleet details with SQL aggregation. Synthetic local records only."""
import json
import statistics
import sys
import tempfile
import time
import tracemalloc
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from phoneflow import fleet_store
from phoneflow.storage import open_store
from phoneflow.summary import compact


def fixture(root, size, reports):
    plan = {"snapshot_version": 1, "jobs": [
        {"device": "alpha", "preset": "douyin_feed", "params": {"count": 1}}] * size}
    with open_store(root) as store, store.db as db:
        fid = fleet_store.create(store, plan, "mock")
        db.execute("""UPDATE fleet_jobs SET state=CASE WHEN position%2=0 THEN 'completed' ELSE 'failed' END
                      WHERE fleet_id=?""", (fid,))
        if reports:
            db.execute("""UPDATE fleet_jobs SET detail=CASE WHEN position%2=0
                THEN json_object('path', 'outputs/'||run_id||'/review.xlsx')
                ELSE json_object('error', 'TimeoutError') END WHERE fleet_id=?""", (fid,))
            db.execute("""INSERT INTO runs SELECT run_id,'example','mock',state,'{}','1','1'
                          FROM fleet_jobs WHERE fleet_id=?""", (fid,))
    return fid


def benchmark(root, size, reports=False):
    fid = fixture(root, size, reports)

    def read(brief):
        result = fleet_store.status(root, fid, brief=brief)
        return json.dumps(compact(result), separators=(",", ":")).encode("utf8")

    expected = read(False)
    assert read(True) == expected
    times = {False: [], True: []}
    # Alternate order to reduce warm-cache bias. Profile Python allocations separately.
    for i in range(6):
        for brief in ((True, False) if i % 2 else (False, True)):
            started = time.perf_counter_ns()
            raw = read(brief)
            times[brief].append((time.perf_counter_ns() - started) / 1_000_000)
            assert raw == expected
    result = {"jobs": size, "with_reports": reports, "output_bytes": len(expected)}
    for brief in (False, True):
        tracemalloc.start()
        try:
            read(brief)
            peak = tracemalloc.get_traced_memory()[1]
        finally:
            tracemalloc.stop()
        result["sql" if brief else "full_then_compact"] = {
            "median_ms": round(statistics.median(times[brief]), 3), "python_peak_bytes": peak}
    return result


if __name__ == "__main__":
    for n, with_reports in ((10, False), (1000, False), (1000, True)):
        with tempfile.TemporaryDirectory() as folder:
            print(json.dumps(benchmark(Path(folder), n, with_reports)))
