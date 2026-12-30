"""Opt-in resident keepalive for the console's already paired wireless phones."""
import argparse
import re
import sqlite3
import subprocess
import sys
import time
from contextlib import closing, contextmanager
from pathlib import Path
from threading import Thread
from uuid import uuid4

from .device import screen
from .device.commands import BudgetExpired, CommandError
from .device.queue import Foreground
from .live import DeviceNotConfigured, binding

PERIOD = {"running": 60, "waiting": 15, "busy": 10}
CONFIG_ERRORS = (DeviceNotConfigured, OSError, ValueError, KeyError)
ROOT = Path(__file__).resolve().parents[1]


def wireless_ready(settings,serial,service):
    """A paired mDNS route or explicitly pinned legacy TCP; never a bare IP."""
    if settings.get("device",{}).get("driver")=="cast":return False
    return bool(service or settings["_binding"]["stable"] and re.search(r":\d+$",serial) and settings["device"].get("usb_serial"))


def fleet_revision(settings,serial,service):
    return "fleet2/"+settings["_binding"]["revision"] if wireless_ready(settings,serial,service) else None


class Resident:
    def __init__(self, work):
        self.path = work.resolve() / ".local" / "keepalive.sqlite3"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.db() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS keepalive (
                alias TEXT PRIMARY KEY, revision TEXT NOT NULL, token TEXT,
                state TEXT NOT NULL, changed REAL NOT NULL, last_ok REAL)""")

    @contextmanager
    def db(self, *, write=False):
        with closing(sqlite3.connect(self.path, timeout=4)) as db, db:
            db.row_factory = sqlite3.Row
            if write:
                db.execute("BEGIN IMMEDIATE")
            yield db

    def worker_lock(self, alias):
        return Foreground("resident/" + str(self.path) + "/" + alias)

    def row(self, alias):
        with self.db() as db:
            return db.execute("SELECT * FROM keepalive WHERE alias=?", (alias,)).fetchone()

    @staticmethod
    def revision(config, alias):
        settings, serial, service = binding(config, alias)
        return fleet_revision(settings,serial,service)

    def toggle(self, config, alias, enabled):
        revision = self.revision(config, alias) if enabled else ""
        if enabled and not revision:
            raise ValueError("A paired wireless phone is required")
        with self.db(write=True) as db:
            current = db.execute("SELECT * FROM keepalive WHERE alias=?", (alias,)).fetchone()
            if not (enabled and current and current["token"] and current["revision"] == revision):
                db.execute("INSERT OR REPLACE INTO keepalive VALUES (?,?,?,?,?,NULL)",
                           (alias, revision, uuid4().hex if enabled else None,
                            "pending" if enabled else "off", time.time()))
        return self.status(config, alias)

    def current(self, alias, token):
        row = self.row(alias)
        return bool(row and row["token"] == token)

    def record(self, alias, token, state):
        now = time.time()
        with self.db(write=True) as db:
            db.execute("""UPDATE keepalive SET state=?, changed=?, last_ok=coalesce(?,last_ok)
                          WHERE alias=? AND token=?""",
                       (state, now, now if state == "running" else None, alias, token))

    def status(self, config, alias):
        try:
            revision = self.revision(config, alias)
        except CONFIG_ERRORS:
            revision = None
        with self.db(write=True) as db:
            row = db.execute("SELECT * FROM keepalive WHERE alias=?", (alias,)).fetchone()
            enabled = bool(row and row["token"])
            if enabled and row["revision"] != revision:
                if revision and revision=="fleet2/"+row["revision"]:
                    # Same exact binding after upgrade: rotate the worker token.
                    # The old worker exits; one alias worker lock serializes handoff.
                    db.execute("UPDATE keepalive SET revision=?,token=?,state='pending',changed=? WHERE alias=?",
                               (revision,uuid4().hex,time.time(),alias))
                    row=db.execute("SELECT * FROM keepalive WHERE alias=?",(alias,)).fetchone()
                else:
                    # A physically different binding cannot inherit an opt-in.
                    db.execute("UPDATE keepalive SET token=NULL,state='off',last_ok=NULL WHERE alias=?", (alias,))
                    enabled=False
            if not enabled:
                return {"supported": bool(revision), "enabled": False, "state": "off", "last_ok": None}
            state = row["state"]
            lease = self.worker_lock(alias)
            free = lease.try_acquire()
            if free:
                lease.release()
            if free or state == "pending":
                if state != "starting" or not 0 <= time.time() - row["changed"] < 8:
                    state = "starting"
                    try:
                        self._launch(config, alias, row["token"])
                    except OSError:
                        state = "error"
                    db.execute("UPDATE keepalive SET state=?,changed=? WHERE alias=?", (state, time.time(), alias))
            return {"supported": True, "enabled": True, "state": state, "last_ok": row["last_ok"]}

    def _launch(self, config, alias, token):
        executable, flags = background_python()
        args = [executable, "-B", "-m", "phoneflow.resident_keepalive",
                str(self.path.parent.parent), str(config.resolve()), alias, token]
        process = subprocess.Popen(args, cwd=ROOT, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                   stderr=subprocess.DEVNULL, **flags)
        # Reap on POSIX even if the console stays open; worker owns its independent lifetime.
        Thread(target=process.wait, daemon=True).start()


def background_python():
    if sys.platform != "win32":
        return sys.executable, {"start_new_session": True}
    windowless = Path(sys.executable).with_name("pythonw.exe")
    # Use the windowless venv launcher too, so the venv's child cannot flash a terminal.
    if windowless.is_file():
        return str(windowless), {"creationflags": subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP}
    return sys.executable, {"creationflags": subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP}


def tick(resident, config, alias, token):
    try:
        settings, serial, service = binding(config, alias)
    except CONFIG_ERRORS:
        return None
    row = resident.row(alias)
    if not row or row["token"] != token or not wireless_ready(settings,serial,service) or row["revision"] != fleet_revision(settings,serial,service):
        return None
    key = settings["_lock_key"]
    manual = Foreground("keepalive/" + key)
    foreground = Foreground(key)
    if not manual.try_acquire():
        return "busy"
    try:
        if not foreground.try_acquire():
            return "busy"
        try:
            # Resolve only the selected profile. Legacy wireless can reconnect
            # to its configured address, but the serial-pinned transport
            # rejects any other physical phone before the first shell.
            try:
                phone = screen.connected_phone(settings, serial, service, timeout=4)
            except CommandError:
                if settings["device"].get("driver")=="cast" or service or not resident.current(alias, token):raise
                from .device.android import Android
                from .device.commands import Control
                from .device.input_port import mode_options
                candidate=Android.adb(settings["device"].get("adb_path","adb"),serial,
                    Control(run_timeout=5,call_timeout=4),usb_serial=settings["device"]["usb_serial"], **mode_options(settings))
                candidate.reconnect_once(4)
                phone=screen.connected_phone(settings,serial,None,timeout=4)
            if not resident.current(alias, token):
                return None
            if settings["device"].get("driver")!="cast":phone.shell("true")
            return "running"
        except (CommandError, BudgetExpired, OSError):
            return "waiting"
        finally:
            foreground.release()
    finally:
        manual.release()


def run(work, config, alias, token):
    resident = Resident(work)
    worker = resident.worker_lock(alias)
    expiry = time.monotonic() + 6
    while not worker.try_acquire():
        if not resident.current(alias, token) or time.monotonic() >= expiry:
            return
        time.sleep(.2)
    try:
        while resident.current(alias, token):
            state = tick(resident, config, alias, token)
            if state is None:
                return
            resident.record(alias, token, state)
            until = time.monotonic() + PERIOD[state]
            while (delay := until - time.monotonic()) > 0:
                if not resident.current(alias, token):
                    return
                time.sleep(min(delay, 1))
    finally:
        worker.release()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("work", type=Path)
    parser.add_argument("config", type=Path)
    parser.add_argument("alias")
    parser.add_argument("token")
    run(**vars(parser.parse_args()))
