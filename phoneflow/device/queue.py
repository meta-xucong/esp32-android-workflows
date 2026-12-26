"""Cross-process foreground exclusion, with no transaction on the progress database."""

import hashlib
import sqlite3
import time
from pathlib import Path

from .commands import Control


class Foreground:
    """One SQLite write lock per physical target, released by the OS on exit."""

    def __init__(self, identity: str, directory: Path | None = None):
        directory = directory or Path.home() / ".phoneflow" / "locks"
        filename = hashlib.sha256(identity.encode("utf-8")).hexdigest()
        self.path = directory / f"{filename}.sqlite3"
        self.owner = None
        self.validate = None  # optional local binding validation at lease acquisition only

    def acquire(self, control: Control):
        if self.owner is not None:
            return
        start = time.monotonic_ns()
        try:
            while self.owner is None:
                control.remaining()
                if not self.try_acquire():
                    control.pause(0.05)
        finally:
            control.metrics["queue_us"] += (time.monotonic_ns() - start) // 1000

    def try_acquire(self):
        if self.owner is not None:
            return True
        self.path.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(self.path, timeout=0)
        try:
            db.execute("BEGIN IMMEDIATE")
        except sqlite3.OperationalError as exc:
            db.close()
            if exc.sqlite_errorcode in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
                return False
            raise
        except BaseException:
            db.close()
            raise
        try:
            if self.validate is not None:
                self.validate()
        except BaseException:
            db.close()
            raise
        self.owner = db
        return True

    def release(self):
        if self.owner is not None:
            self.owner.close()
            self.owner = None
