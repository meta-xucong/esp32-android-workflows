"""Back up an existing PhoneFlow SQLite state, including committed WAL records."""
import argparse
import sqlite3
import time
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4


def backup(work_dir, *, timeout=60):
    local = work_dir.resolve() / ".local"
    source = local / "runs.sqlite3"
    if not source.is_file():
        raise FileNotFoundError(source)
    folder = local / "state-backups"
    folder.mkdir(exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%SZ")
    output = folder / f"phoneflow-{stamp}-{uuid4().hex[:10]}.sqlite3"
    deadline = time.monotonic() + timeout

    def progress(status, remaining, total):
        if time.monotonic() >= deadline:
            raise TimeoutError("State backup deadline exceeded")

    with TemporaryDirectory(dir=folder) as temp:
        copy = Path(temp) / "snapshot.sqlite3"
        with closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True, timeout=3)) as original, \
                closing(sqlite3.connect(copy)) as snapshot:
            original.backup(snapshot, pages=256, progress=progress, sleep=.1)
            snapshot.set_progress_handler(lambda: int(time.monotonic() >= deadline), 10000)
            if snapshot.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
                raise sqlite3.DatabaseError("State backup is incomplete")
        copy.replace(output)
    return output


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--work-dir", type=Path, default=Path("."))
    args = parser.parse_args()
    try:
        print(backup(args.work_dir))
    except (OSError, sqlite3.Error) as exc:
        parser.exit(1, f"Backup failed ({type(exc).__name__}). Check the work directory and available space.\n")
