"""Local device identity and an independent, durable fence for real submissions."""

import json
import os
import re
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from uuid import uuid4

from .device.android import bound_service


def digest(*parts):
    return sha256(json.dumps(parts, sort_keys=True).encode()).hexdigest()


def route(device):
    serial = device["serial"]
    tls = bound_service(serial)
    service = device.get("wireless_service") or tls
    endpoint = bool(re.search(r":\d+$", serial))
    usb = device.get("usb_serial") or (None if endpoint or tls else serial)
    if (tls and tls != service) or (not endpoint and not tls and usb != serial):
        raise ValueError("Inconsistent device mapping")
    # A legacy endpoint needs an explicit physical serial, verified by SerialBoundTcp.
    stable = bool(service or usb)
    previous_key=service or usb or serial
    identity=device.get("device_id") or previous_key
    # The lock belongs to the physical handset, not an editable user-facing
    # identity. Keep binding digests unchanged for historical records.
    inferred=re.fullmatch(r"adb-([A-Za-z0-9]+)-[A-Za-z0-9]+",service or "")
    if inferred and usb and inferred[1]!=usb:
        raise ValueError("Inconsistent physical serial and paired service")
    key=usb or (inferred[1] if inferred else previous_key)
    binding = {"device_id": digest("device", identity)[:24],
               "revision": digest("binding", identity, usb, service, device.get("generation", 1)),
               "stable": stable}
    if device.get("driver")=="cast":
        # Keep the physical lease and local history, require new task authority.
        binding["revision"]=digest("cast",binding["revision"],device["cast_pin"])
    # Prefer the exact paired name over a cached, possibly reassigned IP and port.
    if endpoint and service:
        serial = service + "._adb-tls-connect._tcp"
    return serial, service, key, binding


def authority_path():
    return Path.home() / ".phoneflow" / "publisher.sqlite3"


def directory(work_dir):
    return digest(os.path.normcase(str(work_dir.resolve())))


def enroll(work_dir, binding):
    if not binding["stable"]:
        raise PermissionError
    path = authority_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path, timeout=3)) as db, db:
        db.execute("PRAGMA synchronous=FULL")
        db.execute("BEGIN IMMEDIATE")
        db.execute("CREATE TABLE IF NOT EXISTS owner (id INTEGER PRIMARY KEY, root TEXT, epoch TEXT)")
        db.execute("CREATE TABLE IF NOT EXISTS used (request TEXT PRIMARY KEY)")
        db.execute("INSERT OR IGNORE INTO owner VALUES (1,?,?)", (directory(work_dir), uuid4().hex))
        return scope(db, work_dir, binding)


class OwnershipConflict(PermissionError):
    """The publishing ledger belongs to a different work directory."""


def scope(db, work_dir, binding):
    row = db.execute("SELECT root,epoch FROM owner WHERE id=1").fetchone()
    if not row or row[0] != directory(work_dir) or not binding["stable"]:
        raise OwnershipConflict
    return digest(row[1], row[0], binding)


def spent(work_dir,binding,request_id):
    """Positive read-only proof of a spent request in this existing owner ledger.

    Missing or inaccessible state is not proof. Never enroll or spend a fence
    solely to reconcile a possible previous dispatch.
    """
    path=authority_path()
    if not path.is_file() or not binding.get('stable') or not isinstance(request_id,str) or not request_id:return False
    try:
        with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True,timeout=3)) as db:
            scope(db,work_dir,binding)
            return db.execute("SELECT 1 FROM used WHERE request=?",(digest("adb",request_id),)).fetchone() is not None
    except (sqlite3.Error,PermissionError,OSError,ValueError):return False


@dataclass(frozen=True)
class Fence:
    root: Path
    binding: dict
    permit: object

    def available(self, *, reserve=False):
        """Fail closed on a missing ledger. Never roll back a spent request."""
        path = authority_path()
        if not self.permit.scope or not path.is_file():
            raise PermissionError
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=rw", uri=True, timeout=3)) as db, db:
            db.execute("PRAGMA synchronous=FULL")
            if reserve:
                db.execute("BEGIN IMMEDIATE")
            if self.permit.scope != scope(db, self.root, self.binding):
                raise PermissionError
            key = digest("adb", self.permit.request_id)
            if reserve:
                return db.execute("INSERT OR IGNORE INTO used VALUES (?)", (key,)).rowcount == 1
            return not db.execute("SELECT 1 FROM used WHERE request=?", (key,)).fetchone()
