"""Exercise the installed CLI in a temporary directory using synthetic data only."""

import json
import sqlite3
import subprocess
import sys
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
    print(f"{version} offline acceptance OK: 6 parts, fault isolation, 71 merged rows, 0 device calls, backup")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run release checks without Python optimization")
    check()
