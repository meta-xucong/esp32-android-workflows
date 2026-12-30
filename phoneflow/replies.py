"""Local v1 reply exchange. The connector owns transport and content generation."""

import json
import re
import time
import tomllib
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from uuid import UUID

from . import entry, tasks
from .publishing import Permit, TargetUnavailable, unique, comment_address, comment_addressable
from .storage import open_store, timestamp

CONFIG = Path("config/local.toml")
FLOWS = {"wechat.send": "wechat-send.yaml", "xhs.reply": "xhs-reply.yaml",
         "douyin.reply": "douyin-reply.yaml"}


def envelope(event, name, fields):
    if (not isinstance(event, dict) or event.keys() != {"v", "event", "request_id"} | fields
            or type(event["v"]) is not int or event["v"] != 1 or event["event"] != name
            or not isinstance(event["request_id"], str)
            or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", event["request_id"])
            or not all(isinstance(event[k], str) and event[k].strip() for k in fields)):
        raise ValueError("Unexpected reply event")
    return event["request_id"]


def binding(mode, alias, platform, account, device, config):
    if mode == "mock" and device is None:
        return {}
    if mode != "adb" or not device or device != alias:
        raise PermissionError
    settings = tomllib.loads(config.read_text(encoding="utf-8"))
    policy = settings.get("reply", {})
    profile = settings.get("apps", {}).get(platform, {}).get("profile", "main")
    if (policy.get("enabled") is not True or settings["device"]["alias"] != alias
            or settings["device"]["driver"] not in ("adb","cast") or account != profile):
        raise PermissionError
    return policy


def address(db, run_id, event, policy, mode):
    """Resolve one immutable address using the local source, never the callback."""
    platform, target = event["platform"], event["target_ref"]
    if platform == "wechat":
        name = target if mode == "mock" else policy.get("wechat_targets", {}).get(target)
        if not name:
            raise TargetUnavailable
        return "wechat.send", {"account": event["account_ref"], "target": name}
    if platform not in {"xhs", "douyin"}:
        raise ValueError("Unsupported platform")
    outputs = db.execute(
        """SELECT output FROM steps WHERE run_id=? AND action=? AND item_key=?
           AND status='completed'""", (run_id, platform + ".review", target))
    matches = {}
    for (output,) in outputs:
        for note in json.loads(output)["notes"]:
            if note["ref"] != target or note["platform"] != platform:
                continue
            keys = ("platform", "ref", "title", "author_name", "keyword", "search_screens")
            post = {k: note[k] for k in keys if k in note}
            for row in note["comments"]:
                if row["id"] == event["comment_ref"] and row.get("text"):
                    if not comment_addressable(row, post):
                        raise TargetUnavailable
                    args = {"target": post, "comment_ref": comment_address(row)}
                    # Screen is a bounded navigation hint, never identity. An
                    # exactly repeated observation can use its earliest screen.
                    key = json.dumps({"target": post, "comment_ref": {k: v for k, v in args["comment_ref"].items() if k != "screen"}}, sort_keys=True)
                    previous = matches.get(key)
                    page = args["comment_ref"].get("screen")
                    old_page = previous["comment_ref"].get("screen") if previous else None
                    if previous is None or (type(page) is int and page > 0 and (type(old_page) is not int or old_page <= 0 or page < old_page)):
                        matches[key] = args
    return platform + ".reply", unique(matches.values())


def request(work_dir, run_id, event, *, ttl=300, device=None, config=CONFIG):
    fields = {"platform", "account_ref", "target_ref", "context"}
    if isinstance(event, dict) and event.get("platform") != "wechat":
        fields.add("comment_ref")
    rid = envelope(event, "reply.requested", fields)
    if type(ttl) is not int or ttl <= 0:
        raise ValueError("Expected a positive lifetime")
    with open_store(work_dir) as store:
        db = store.db
        source = db.execute("SELECT device, snapshot, status FROM runs WHERE run_id=?", (run_id,)).fetchone()
        if source is None or source[2] not in {"completed", "partial"}:
            raise LookupError("Expected a finished source run")
        mode = json.loads(source[1]).get("mode", "mock")
        if mode == "adb" and str(UUID(rid)) != rid:
            raise ValueError("Use a canonical M5 UUID")
        policy = binding(mode, source[0], event["platform"], event["account_ref"], device, config)
        action, args = address(db, run_id, event, policy, mode)
        route = (run_id, event["target_ref"], mode, event["account_ref"], action,
                 json.dumps(args, sort_keys=True))
        with db:
            db.execute("BEGIN IMMEDIATE")
            old = db.execute(
                """SELECT run_id,target_ref,mode,account_ref,action,args FROM reply_events
                   JOIN reply_routes USING(request_id) WHERE request_id=?""", (rid,)).fetchone()
            if old is not None:
                if old != route:
                    raise PermissionError
            else:
                if store.dispatched(mode, rid):
                    raise PermissionError
                expires = (datetime.now(UTC) + timedelta(seconds=ttl)).isoformat()
                db.execute("INSERT INTO reply_events VALUES (?,?,?,'pending',?)",
                           (rid, *route[:2], timestamp()))
                db.execute("INSERT INTO reply_routes VALUES (?,?,?,?,?,?)", (rid, *route[2:], expires))
        return outcome(work_dir, db, rid)


def abandoned(work_dir, rid):
    owner = tasks.lease(work_dir, "reply/" + rid)
    if not owner.try_acquire():
        return False
    owner.release()
    return True


def outcome(work_dir, db, rid, *, cancel=False):
    # A query or duplicate callback should not compete for the single writer.
    # Probe the owner outside a transaction. Conditional writes below cannot
    # overwrite a concurrent claim, cancellation or successful submission.
    row = db.execute(
        """SELECT status,expires_at FROM reply_events JOIN reply_routes USING(request_id)
           WHERE request_id=?""", (rid,)).fetchone()
    if not row:
        raise LookupError("Unknown reply")
    status, expires = row
    if status in {"pending", "preparing"}:
        now = timestamp()
        if expires <= now:
            end = "expired"
        elif cancel:
            end = "cancelled"
        elif status == "preparing" and abandoned(work_dir, rid):
            end = "skipped"
        else:
            return {"request_id": rid, "status": status, "expires_at": expires}
        with db:
            db.execute(
                """UPDATE reply_events SET status=?,updated_at=? WHERE request_id=?
                   AND status IN ('pending','preparing')""", (end, now, rid))
            status = db.execute("SELECT status FROM reply_events WHERE request_id=?", (rid,)).fetchone()[0]
    if status == "unknown":
        if not abandoned(work_dir, rid):
            return {"request_id": rid, "status": "submitting"}
        # The owner may have finished successfully between the read and probe.
        status = db.execute("SELECT status FROM reply_events WHERE request_id=?", (rid,)).fetchone()[0]
    result = {"v": 1, "event": "reply.result", "request_id": rid, "status": status}
    if status in {"expired", "cancelled"}:
        result.update(status="skipped", reason=status)
    return result


def result(work_dir, rid, *, cancel=False):
    with open_store(work_dir) as store:
        return outcome(work_dir, store.db, rid, cancel=cancel)


class ReplyStop(Event):
    """Stop a queued or preparing worker promptly. The final claim is authoritative."""

    def __init__(self, db, rid):
        super().__init__()
        self.db, self.rid, self.next_read = db, rid, 0

    def is_set(self):
        now = time.monotonic()
        if now >= self.next_read and not super().is_set():
            self.next_read = now + .08
            row = self.db.execute(
                """SELECT status,expires_at FROM reply_events JOIN reply_routes USING(request_id)
                   WHERE request_id=?""", (self.rid,)).fetchone()
            if (not row or row[0] in {"expired", "cancelled"}
                    or (row[0] == "preparing" and row[1] <= timestamp())):
                self.set()
        return super().is_set()


def ready(work_dir, event, *, device=None, config=CONFIG, permit=None):
    rid = envelope(event, "reply.ready", {"text"})
    with open_store(work_dir) as store:
        db = store.db
        current = outcome(work_dir, db, rid)
        if current["status"] != "pending":
            return current
        mode, alias, account, action, raw, source_id = db.execute(
            """SELECT mode,device,account_ref,action,args,reply_events.run_id FROM reply_events
               JOIN reply_routes USING(request_id) JOIN runs USING(run_id)
               WHERE request_id=?""", (rid,)).fetchone()
        policy = binding(mode, alias, action.split(".")[0], account, device, config)
        saved_args = json.loads(raw)
        if action in {"xhs.reply", "douyin.reply"}:
            # Re-resolve the immutable source, including addressability. Old
            # incomplete routes cannot silently reuse stripped thread scope.
            target, comment = saved_args.get("target", {}), saved_args.get("comment_ref", {})
            current_action, current_args = address(db, source_id, {"platform": action.split(".")[0],
                "target_ref": target.get("ref"), "comment_ref": comment.get("id")}, policy, mode)
            if current_action != action or current_args != saved_args:
                raise PermissionError("原评论或讨论关系已变化，请重新创建回复请求。")
        args = {**saved_args, "text": event["text"]}
        if mode == "adb" or permit is not None:
            if not permit or permit.request_id != rid or not permit.allows(action, args):
                raise PermissionError
        if mode == "adb":
            from . import live, ownership, runtime
            profile = live.binding(config, alias)[0]["_binding"]
            source_id = db.execute("SELECT run_id FROM reply_events WHERE request_id=?", (rid,)).fetchone()[0]
            runtime.check_binding(store.snapshot(source_id), profile)
            if not ownership.Fence(work_dir, profile, permit).available():
                raise PermissionError
        # A separate OS-released lease makes an abandoned preparation observable
        # immediately, without retaining a draft, waiting for expiry or retrying.
        owner = tasks.lease(work_dir, "reply/" + rid)
        if not owner.try_acquire():
            return outcome(work_dir, db, rid)
        try:
            with db:
                db.execute("BEGIN IMMEDIATE")
                now = timestamp()
                acquired = db.execute(
                    """UPDATE reply_events SET status='preparing', updated_at=?
                       WHERE request_id=? AND status='pending' AND request_id IN
                       (SELECT request_id FROM reply_routes WHERE request_id=? AND expires_at>?)""",
                    (now, rid, rid, now)).rowcount
            if acquired:
                entry.launch(work_dir, workflow=entry.EXAMPLES / "publish" / FLOWS[action],
                             permit=Permit(rid, action, args, reply=True, scope=permit.scope if permit else None),
                             device=device,
                             config=config, stop=ReplyStop(db, rid))
        finally:
            owner.release()
        return outcome(work_dir, db, rid)


def demo():
    """Replay the published example without consulting any installed device or local queue."""
    requested, draft, _ = json.loads((entry.EXAMPLES / "reply-events.json").read_text(encoding="utf-8"))
    with TemporaryDirectory() as directory:
        root = Path(directory)
        source = entry.launch(root, preset="cross_platform_review", params={"posts": 5})
        pending = request(root, source["run_id"], requested)
        first = ready(root, draft)
        repeat = ready(root, draft)
        with open_store(root) as store:
            count = store.db.execute("SELECT count(*) FROM dispatches WHERE mode='mock'").fetchone()[0]
        return {"status": first["status"], "initial": pending["status"], "result": first,
                "repeat": repeat["status"], "simulated_dispatches": count}
