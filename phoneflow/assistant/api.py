"""Local v1 API. Each call completes immediately, without an agent, phone or daemon."""

import json
import sys
from pathlib import Path

from . import history, records, reports, sources

OPERATIONS = (
    "capabilities",
    "knowledge-lookup",
    "reports",
    "session",
    "sequence",
    "sequences",
    "profiles",
    "remember",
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
        f"""SELECT i.*,e.request,e.old_draft,e.details,
            (SELECT h.state FROM items h WHERE h.origin_key=i.origin_key AND h.rowid<i.rowid
             AND h.job NOT IN (SELECT value FROM json_each(?))
             AND h.state IN ('drafted','kept','dismissed','chosen') ORDER BY h.rowid DESC LIMIT 1) AS previous
            FROM items i
            LEFT JOIN draft_edits e USING(job,number) WHERE job=? AND number>? {clause}
                          ORDER BY number LIMIT ?""",
        (records.pack(task["source"].get("lineage", [])), task["id"], after, *((state,) if state else ()), limit + 1),
    ).fetchall()
    originals = {}
    if private and rows and not panel:
        try:
            originals = dict(sources.observations(work, task["source"], "message", private=True))
        except (FileNotFoundError, json.JSONDecodeError):
            # A moved or archived report must not redirect the task to a different chat.
            originals = {}
    past = history.recall(db, task, [row["number"] for row in rows[:limit]]) if pending else {}
    result = []
    for row in rows[:limit]:
        item = {"number": row["number"], "platform": row["platform"], "state": row["state"]}
        if not (private and panel):
            item.update({k: row[k] for k in ("reason", "priority", "draft", "question") if row[k] is not None})
            item["content"] = originals.get(row["origin_key"]) if private else json.loads(row["context"])
            if item["content"] is not None:
                author = item["content"].pop("_author", None)
                if task["settings"].get("by_author"):
                    item["known_author"] = bool(author)
            if item["content"] is None:
                item["source_missing"] = True
            if row["details"]:
                item["details"] = json.loads(row["details"])
            if row["old_draft"] and row["state"] != "dismissed":
                item["can_restore"] = True
                if row["request"] and row["state"] in ("selected", "hold"):
                    item["rewrite"] = row["request"]
            if row["previous"]:
                item["previous"] = row["previous"]
            if row["number"] in past:
                item["earlier_work"] = past[row["number"]]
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
        if op=="next" and task["settings"].get("_ai_binding"):
            from .reply_context import from_database,token
            b=from_database(db,task["settings"]["_ai_binding"]["device_id"])
            if b is None or token(b)!=task["settings"]["_ai_binding"]:raise records.StaleRevision("设备 AI 设置已变化，请重新拟稿")
        if op != "show":
            result.update(page(work, db, task, obj, pending=op == "next"))
            result["settings"] = task["settings"]
            result["knowledge"] = "unavailable"
        return result


def execute(work, operation, payload):
    if operation == "capabilities":
        records.fields(payload, ())
        data = sources.capabilities()
    elif operation == "knowledge-lookup":
        from . import knowledge
        records.fields(payload,{"scope","question"},{"at"})
        data={"knowledge":knowledge.operation(work,"lookup",payload)}
    elif operation in {"profiles", "save-profile", "delete-profile", "remember"}:
        data = records.preferences(work, operation, payload)
    elif operation in {"sequence", "sequences"}:
        from . import sequence

        data = sequence.recent(work, payload) if operation == "sequences" else sequence.turn(work, payload)
    elif operation == "session":
        from .session import turn

        data = turn(work, payload)
    elif operation == "reports":
        data = reports.find(work, payload)
    elif operation == "create" and isinstance(payload, dict) and "recent" in payload:
        data = reports.create_recent(work, payload)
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
