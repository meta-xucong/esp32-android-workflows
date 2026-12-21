"""Local v1 API. Each call completes immediately, without an agent, phone or daemon."""

import json
import sys
from pathlib import Path

from . import records, sources

OPERATIONS = (
    "capabilities",
    "profiles",
    "save-profile",
    "delete-profile",
    "create",
    "jobs",
    "show",
    "next",
    "items",
    "decide",
    "draft",
    "review",
    "pause",
    "resume",
    "cancel",
    "events",
)
MAX_INPUT = 512 * 1024


def register(commands):
    command = commands.add_parser(
        "assistant", allow_abbrev=False, help="Work with completed local observations. No device or publishing."
    )
    command.add_argument("operation", choices=OPERATIONS)
    command.add_argument("--work-dir", type=Path, default=Path("."))
    command.add_argument("--input", help="Path to UTF-8 request JSON or - for stdin")


def command(args):
    payload = {}
    if args.input:
        if args.input == "-":
            raw = sys.stdin.buffer.read(MAX_INPUT + 1)
        else:
            with Path(args.input).open("rb") as stream:
                raw = stream.read(MAX_INPUT + 1)
        if len(raw) > MAX_INPUT:
            raise ValueError
        payload = json.loads(raw.decode("utf-8-sig"))
    return execute(args.work_dir.resolve(), args.operation, payload)


def page(work, db, task, obj, *, pending=False, panel=False):
    private = task["kind"] == "message"
    if private and not panel and obj.get("private") is not True:
        raise PermissionError
    limit = records.number(obj.get("size", 15), records.BATCH_SIZE)
    after = records.number(obj.get("after", 0), 2**31, 0)
    if pending and (task["paused"] or task["phase"] not in {"discover", "draft"}):
        return {"items": [], "more": False}
    state = {"discover": "new", "draft": "selected"}.get(task["phase"]) if pending else obj.get("state")
    clause = "AND state=?" if state else ""
    rows = db.execute(
        f"""SELECT * FROM items WHERE job=? AND number>? {clause}
                          ORDER BY number LIMIT ?""",
        (task["id"], after, *((state,) if state else ()), limit + 1),
    ).fetchall()
    originals = {}
    if private and rows and not panel:
        try:
            originals = dict(sources.observations(work, task["source"], "message", private=True))
        except (FileNotFoundError, json.JSONDecodeError):
            # A moved or archived report must not redirect the task to a different chat.
            originals = {}
    result = []
    for row in rows[:limit]:
        item = {"number": row["number"], "platform": row["platform"], "state": row["state"]}
        if not (private and panel):
            item.update({k: row[k] for k in ("reason", "priority", "draft", "question") if row[k] is not None})
            item["content"] = originals.get(row["origin_key"]) if private else json.loads(row["context"])
            if item["content"] is None:
                item["source_missing"] = True
            previous = db.execute(
                """SELECT state FROM items WHERE origin_key=? AND job!=?
                                     AND state IN ('kept','dismissed','chosen') ORDER BY rowid DESC LIMIT 1""",
                (row["origin_key"], task["id"]),
            ).fetchone()
            if previous:
                item["previous"] = previous[0]
        result.append(item)
    return {"items": result, "more": len(rows) > limit}


def read(work, op, obj):
    with records.database(work) as db:
        if op == "jobs":
            records.fields(obj, (), ("size",))
            size = records.number(obj.get("size", 10), 100)
            ids = db.execute("SELECT id FROM jobs ORDER BY updated DESC LIMIT ?", (size,))
            return {"jobs": [records.summary(db, row[0]) for row in ids]}
        if op == "events":
            from . import history

            records.fields(obj, {"id"}, {"after"})
            task = records.job(db, obj["id"])
            return history.log(db, task["id"], records.number(obj.get("after", 0), 2**31, 0))
        options = (
            {"private", "size"}
            if op == "next"
            else {"private", "size", "after", "state"}
            if op == "items"
            else ()
        )
        records.fields(obj, {"id"}, options)
        task = records.job(db, obj["id"])
        result = records.summary(db, task["id"])
        if op != "show":
            result.update(page(work, db, task, obj, pending=op == "next"))
            result["settings"] = task["settings"]
            result["knowledge"] = "unavailable"
        return result


def execute(work, operation, payload):
    if operation == "capabilities":
        records.fields(payload, ())
        data = sources.capabilities()
    elif operation in {"profiles", "save-profile", "delete-profile"}:
        data = records.preferences(work, operation, payload)
    elif operation == "create":
        data = records.create(work, payload)
    elif operation in {"decide", "draft"}:
        from .decisions import apply

        data = apply(work, operation, payload)
    elif operation in {"pause", "resume", "cancel", "review"}:
        from .decisions import control

        data = control(work, operation, payload)
    elif operation in {"jobs", "show", "next", "items", "events"}:
        data = read(work, operation, payload)
    else:
        raise ValueError
    return {"v": 1, "status": "completed", **data}
