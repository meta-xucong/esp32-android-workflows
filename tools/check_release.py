"""Exercise the installed CLI in a temporary directory using synthetic data only."""

import argparse
import json
import sqlite3
import subprocess
import sys
import time
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

from openpyxl import load_workbook

ROOT = Path(__file__).resolve().parents[1]


def command(*args, expected=0):
    proc = subprocess.run([sys.executable, *args], cwd=ROOT, timeout=45, capture_output=True,
                          encoding="utf-8", errors="replace")
    if proc.returncode != expected:
        raise RuntimeError(f"Unexpected exit {proc.returncode} from {args[0:3]}: {proc.stdout} {proc.stderr}")
    return proc.stdout.strip()


def check():
    version = command("-m", "phoneflow", "--version")
    with TemporaryDirectory(prefix="PhoneFlow 离线 ") as tmp:
        def cli(*args, expected=0):
            text = command("-m", "phoneflow", *args, "--work-dir", tmp, expected=expected)
            return json.loads(text)

        normal = cli("batch", "--plan", "examples/batch.json")
        assert normal["mode"] == "mock" and normal["parts_completed"] == 6
        assert (normal["posts"], normal["comments"]) == (5, 5)
        fault = cli("stress", "--topics", "3", "--comments", "7", "--inject-faults", expected=2)
        rid = fault["run_id"]
        assert fault["mode"] == "mock" and fault["status"] == "partial"
        assert (fault["parts_completed"], fault["comments"], fault["gaps"]) == (5, 63, 1)
        delta = cli("recollect", rid, "--platform", "xhs", "--ref", "t0-1", "--comment-screens", "3")
        result = cli("export", rid, "--supplement", delta["path"], "--supplement", delta["path"], expected=2)
        assert (result["added"], result["comments"], result["gaps"]) == (8, 71, 0)
        with closing(load_workbook(result["path"])) as book:
            assert book["评论原文"].max_row == 75 and len(book.worksheets) == 4
        for run in (normal, fault, delta):
            stats = cli("stats", run["run_id"])
            assert not any(stats[k] for k in ("device_calls", "host_calls", "screenshots", "layout_reads"))
        assert not cli("status", "--active")["active"]
        command("tools/backup_state.py", "--work-dir", tmp)
        backup, = (Path(tmp) / ".local/state-backups").glob("*.sqlite3")
        with closing(sqlite3.connect(backup.as_uri() + "?mode=ro", uri=True)) as db:
            assert db.execute("SELECT count(*) FROM runs").fetchone() == (3,)
            assert db.execute("SELECT count(*) FROM dispatches").fetchone() == (0,)
        fleet = cli("fleet", "examples/fleet.json")
        assert fleet["mode"] == "mock" and fleet["completed"] == 3
        assert len(cli("history", "--device", "mock/alpha")["runs"]) == 2
        assert cli("storage")["eligible"] >= 1
        copied = cli("storage", "--archive", normal["run_id"])
        rebuilt = json.loads(command("-m", "phoneflow", "export", normal["run_id"], "--work-dir", copied["path"]))
        assert rebuilt["rows"] == 5
        assert not cli("status", "--active")["active"]
    return version


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true", help="Emit one local acceptance result")
    args = parser.parse_args(argv)
    if not __debug__:
        raise SystemExit("Run release checks without Python optimization")
    if not args.json:
        version = check()
        print(f"{version} offline acceptance OK: 6 parts, fault isolation, 71 merged rows, 0 device calls, "
              "backup, 3 fleet jobs, archive re-export")
        return 0
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from phoneflow import __version__, build_info
    start = time.monotonic()
    result = dict(kind="release", version=__version__, commit=build_info.commit(), status="passed")
    try:
        if check() != f"PhoneFlow {__version__}":
            raise ValueError("Version mismatch")
    except Exception as exc:
        result.update(status="failed", error=type(exc).__name__)
    result["seconds"] = round(time.monotonic() - start, 3)
    print(json.dumps(result))
    return int(result["status"] != "passed")


if __name__ == "__main__":
    raise SystemExit(main())
