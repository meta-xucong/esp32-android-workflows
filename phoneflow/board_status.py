"""Small local status files shared by listeners and the console. No hardware access."""
import json
import sqlite3
import time
from contextlib import closing
from datetime import datetime
from hashlib import sha256
from uuid import uuid4

from .board_profiles import Profiles, board_id, choices
from .board_routing import public_profile,aggregate,batch_marker
from .storage import timestamp
from .templates import RequestError


class Pulse:
    def __init__(self, work, uid, channel, mode):
        self.folder = work / ".local" / "board-status"
        self.path = self.folder / (channel + "-" + sha256(board_id(uid).encode()).hexdigest() + ".json")
        self.identity = dict(id=uid, channel=channel, mode=mode)
        self.last = None
        self.next_at = 0

    def __call__(self, state):
        now = time.monotonic()
        if state == self.last and now < self.next_at:
            return
        temp = self.path.with_suffix("." + uuid4().hex + ".tmp")
        try:
            self.folder.mkdir(parents=True, exist_ok=True)
            temp.write_text(json.dumps({**self.identity, **state, "updated_at": timestamp()},
                                       ensure_ascii=False), encoding="utf-8")
            temp.replace(self.path)
        except OSError:
            # UI status is optional. A locked file cannot prevent a stop event.
            self.last, self.next_at = state, now + 1
            return
        finally:
            try:
                temp.unlink(missing_ok=True)
            except OSError:
                pass
        self.last, self.next_at = state, now + 3


def progress(db, rid):
    # The counter is completed action instances, not an estimated completion percentage.
    if not isinstance(rid, str) or not rid:
        return {}
    row = db.execute("SELECT status FROM runs WHERE run_id=?", (rid,)).fetchone()
    if not row:
        return {}
    count = db.execute("SELECT COUNT(*) FROM steps WHERE run_id=? AND status='completed'", (rid,)).fetchone()[0]
    return {"run_id": rid, "done": count, "run_status": row[0]}


def overview(work, *, now=None):
    now = time.time() if now is None else now
    rows = []
    folder = work / ".local" / "board-status"
    with closing(sqlite3.connect(work / ".local" / "runs.sqlite3", timeout=1)) as db:
        for path in sorted(folder.glob("*.json")):
            try:
                row = json.loads(path.read_text(encoding="utf-8"))
                if not isinstance(row, dict) or row.get("channel") not in ("serial", "replay"):
                    continue
                board_id(row["id"])
                if (not isinstance(row.get("slots"), list) or not row["slots"]
                        or not all(isinstance(k, str) for k in row["slots"])
                        or not isinstance(row.get("events"), dict) or row.get("selected") not in row["slots"]):
                    continue
                age = now - datetime.fromisoformat(row["updated_at"]).timestamp()
                stale = age > 10 or age < -5
                if stale and row.get("link") in ("connected", "reconnecting", "opening"):
                    row["link"] = "stale"
                saved = progress(db, row.pop("run_id", None))
                batch=bool(row.get("children"))
                batch_active=batch and row.get("state") in ("running","busy","stop_requested","stale") and any(
                    isinstance(c,dict) and c.get("status") in ("waiting","running","stop_requested") for c in row["children"])
                if stale and not batch and row.get("state") in ("running", "busy", "stop_requested", "waiting"):
                    status = saved.get("run_status")
                    row["state"] = status if status in ("completed", "partial", "failed", "interrupted") else "stale"
                keys = ("id", "channel", "mode", "updated_at", "slots", "enabled", "state", "link",
                        "workflow", "selected", "active", "events")
                result={**{key: row[key] for key in keys}, **saved}
                if row.get("routing_mode") in ("single","multi") and isinstance(row.get("targets"),list):
                    result.update(routing_mode=row["routing_mode"],targets=[a for a in row["targets"] if isinstance(a,str)])
                if isinstance(row.get("children"),list):
                    children=[]
                    for child in row["children"][:32]:
                        if not isinstance(child,dict) or not isinstance(child.get("device"),str):continue
                        item={k:child[k] for k in ("device","status","reason") if k in child}
                        details=progress(db,child.get("run_id"))
                        item.update(details)
                        if details.get("run_status") in ("running","stop_requested","completed","partial","failed","interrupted"):item["status"]=details["run_status"]
                        children.append(item)
                    result["children"]=children
                    if row.get("batch_id"):
                        try:
                            batch_marker(work,row["batch_id"])
                            result["batch_id"]=row["batch_id"]
                        except RequestError:pass
                    if children:
                        result["batch_active"]=bool(batch_active and any(c.get("status") in ("waiting","running","stop_requested") for c in children))
                        result["done"]=sum(child.get("done",0) for child in children)
                        result.pop("run_status",None)
                        overall=aggregate(children,result["state"] in ("stop_requested","interrupted"))
                        if overall is not None:result["state"]=overall
                        elif not batch_active and any(c.get("run_status")=="running" for c in children):
                            result["state"]="resumed"
                        elif stale and result["state"] not in ("stop_requested",):
                            result["state"]="stale"
                rows.append(result)
            except (ValueError, TypeError, KeyError, OSError, RequestError):
                continue
    # A user can resume the same run from the task center after the physical
    # worker has exited. Refresh its result without granting the old key a new stop target.
    terminal = ("completed", "partial", "failed", "interrupted")
    for row in rows:
        if row.get("children"):continue
        status = row.get("run_status")
        if row["state"] in terminal and status in terminal:
            row["state"] = status
        elif row["state"] in terminal and status == "running":
            row["state"] = "resumed"
    rows.sort(key=lambda r: r["updated_at"], reverse=True)
    return {"profiles": [public_profile(p) for p in Profiles(work).read().values()], "choices": choices(work), "states": rows}
