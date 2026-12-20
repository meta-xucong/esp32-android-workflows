"""Cross-process foreground exclusion, with no transaction on the progress database."""

import hashlib
import sqlite3
from pathlib import Path

from .commands import Control


class Foreground:
    """One SQLite write lock per physical target, released by the OS on exit."""

    def __init__(self, identity: str, directory: Path | None = None):
        directory = directory or Path.home() / ".phoneflow" / "locks"
        filename = hashlib.sha256(identity.encode("utf-8")).hexdigest()
        self.path = directory / f"{filename}.sqlite3"
        self.owner = None

    def acquire(self, control: Control):
        if self.owner is not None:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(self.path, timeout=0)
        try:
            while True:
                control.remaining()
                try:
                    db.execute("BEGIN IMMEDIATE")
                except sqlite3.OperationalError as exc:
                    if exc.sqlite_errorcode not in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
                        raise
                    control.pause(0.05)
                else:
                    self.owner = db
                    return
        except BaseException:
            db.close()
            raise

    def release(self):
        if self.owner is not None:
            self.owner.close()
            self.owner = None
