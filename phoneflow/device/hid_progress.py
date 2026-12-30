"""One resumable CLI navigation plan per device/app. Never store text or a USB token."""
from contextlib import contextmanager
from contextvars import ContextVar
from hashlib import sha256
import json
from pathlib import Path
import sqlite3

from .queue import Foreground

ACTIVE = ContextVar("ble_motion_cursor", default=None)
NAMES = frozenset(("tab", "down", "page", "move", "scroll", "next", "feed", "search", "comments"))


class ProgressError(Exception):
    def __init__(self, reason, *, unknown=None):
        super().__init__(reason)
        self.unknown = unknown


def digest(value):
    return sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


class Cursor:
    def __init__(self, db, scope, motions, resume):
        self.db, self.scope = db, scope
        db.execute("CREATE TABLE IF NOT EXISTS progress (id INTEGER PRIMARY KEY, scope TEXT, "
                   "motions TEXT, pos INTEGER, pending INTEGER)")
        old = db.execute("SELECT scope,motions,pos,pending FROM progress WHERE id=1").fetchone()
        self.interrupted = None
        if resume:
            if motions or not old or old[0] != scope:
                raise ProgressError("no_matching_plan")
            try:
                motions = json.loads(old[1])
            except (TypeError, ValueError):
                raise ProgressError("invalid_progress") from None
            if (not isinstance(motions, list) or type(old[2]) is not int or
                    not 0 <= old[2] <= len(motions) or old[3] not in (0,1)
                    or old[3] and not old[2] or any(type(m) is not str or m not in NAMES for m in motions)):
                raise ProgressError("invalid_progress")
            if old[3] and old[2] > 0:
                self.interrupted = motions[old[2]-1]
            motions = motions[old[2]:]
        if not motions:
            raise ProgressError("no_unissued_actions", unknown=self.interrupted)
        if any(type(m) is not str or m not in NAMES for m in motions):
            raise ProgressError("invalid_motion")
        self.motions = list(motions)
        self.index = 0
        self.store(False)

    def store(self, pending):
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO progress VALUES(1,?,?,?,?)",
                            (self.scope, json.dumps(self.motions), self.index, int(pending)))

    def reserve(self, operation):
        if self.index >= len(self.motions):
            raise ProgressError("unexpected_action")
        expected = self.motions[self.index]
        if operation != ("tap" if expected in ("feed","search","comments") else
                         "drag" if expected=="next" else expected):
            raise ProgressError("unexpected_action")
        self.index += 1
        self.store(True)

    def finish(self, *, refused=False):
        if refused:
            self.index -= 1
        self.store(False)


@contextmanager
def journal(root, alias, app, binding, motions, *, resume=False):
    folder = Path(root)/".local"/"hid-progress"
    identity = digest([alias, app])
    lock = Foreground("progress-"+identity, folder)
    if not lock.try_acquire():
        raise ProgressError("plan_busy")
    try:
        db = sqlite3.connect(folder/(identity+".sqlite3"), timeout=.5)
        try:
            cursor = Cursor(db, digest([alias,app,binding]), motions, resume)
            token = ACTIVE.set(cursor)
            try:
                yield cursor
            finally:
                ACTIVE.reset(token)
        finally:
            db.close()
    finally:
        lock.release()
