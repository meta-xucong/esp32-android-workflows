"""Apply provider decisions as data. No industry heuristics, evaluation of code or dispatch."""

from ..storage import timestamp
from . import knowledge, records


def decide(db, task, item):
    records.fields(item, {"number", "choice", "reason"}, {"priority"})
    choice = records.text(item["choice"], 16)
    reason = records.text(item["reason"], 600)
    if choice not in {"candidate", "skip", "hold"}:
        raise ValueError
    priority = records.number(item.get("priority", 0), 100, 0) if choice == "candidate" else None
    return db.execute(
        """UPDATE items SET state=?,reason=?,priority=?,question=?
                         WHERE job=? AND number=? AND state='new'""",
        (choice, reason, priority, reason if choice == "hold" else None, task["id"], item["number"]),
    ).rowcount


def draft(db, task, item):
    # A model can supply text, ask for help or decline. It cannot choose a recipient,
    # attach a grant or assert that a missing company fact was verified.
    if "text" in item:
        records.fields(item, {"number", "text"})
        state, body, question = "drafted", records.text(item["text"]), None
    elif "skip" in item:
        records.fields(item, {"number", "skip"})
        state, body, question = "declined", None, records.text(item["skip"], 600)
    else:
        key = "fact" if "fact" in item else "question"
        records.fields(item, {"number", key})
        state, body, question = "hold", None, records.text(item[key], 600)
        if key == "fact":
            query = knowledge.Query(question, task["source"]["origin"], timestamp())
            if knowledge.Disconnected().lookup(query).status == "unavailable":
                question = "缺少已确认的资料。" + question
    return db.execute(
        """UPDATE items SET state=?,draft=?,question=?
                         WHERE job=? AND number=? AND state='selected'""",
        (state, body, question, task["id"], item["number"]),
    ).rowcount


def advance(db, task):
    key = task["id"]

    def has(state):
        return db.execute("SELECT 1 FROM items WHERE job=? AND state=? LIMIT 1", (key, state)).fetchone()

    if has("new"):
        return "discover"
    if task["phase"] == "discover":
        # Apply the requested ceiling once over the entire source. Ties keep observation order.
        target = "selected" if task["policy"] == "draft" else "chosen"
        used = db.execute(
            """SELECT count(*) FROM items WHERE job=? AND priority IS NOT NULL
                             AND state NOT IN ('candidate','reserve','skip','dismissed','declined')""",
            (key,),
        ).fetchone()[0]
        db.execute(
            """UPDATE items SET state=? WHERE job=? AND number IN (
                       SELECT number FROM items WHERE job=? AND state='candidate'
                       ORDER BY priority DESC, number LIMIT ?)""",
            (target, key, key, max(0, task["max_targets"] - used)),
        )
        db.execute("UPDATE items SET state='reserve' WHERE job=? AND state='candidate'", (key,))
    if has("selected"):
        return "draft"
    return "review" if has("hold") or has("drafted") else "done"


def change(db, task, operation, changed, phase, *, paused=False):
    now, revision = timestamp(), task["revision"] + 1
    db.execute(
        "UPDATE jobs SET phase=?,paused=?,revision=?,updated=? WHERE id=?",
        (phase, int(paused), revision, now, task["id"]),
    )
    db.execute("INSERT INTO events VALUES(?,?,?,?,?)", (task["id"], revision, operation, changed, now))


def current(db, payload):
    task = records.job(db, payload["id"])
    if task["revision"] != records.number(payload["revision"], 2**31):
        raise records.StaleRevision
    return task


def apply(work, operation, payload):
    records.fields(payload, {"id", "revision", "items"})
    items = payload["items"]
    if not isinstance(items, list) or not 1 <= len(items) <= records.BATCH_SIZE:
        raise ValueError
    handler, phase = {"decide": (decide, "discover"), "draft": (draft, "draft")}[operation]
    rejected = []
    with records.database(work, write=True) as db:
        task = current(db, payload)
        if task["paused"] or phase != task["phase"]:
            raise records.StaleRevision
        for index, item in enumerate(items):
            try:
                if not isinstance(item, dict):
                    rejected.append(index)
                    continue
                records.number(item.get("number"), 2**31)
                if not handler(db, task, item):
                    raise ValueError
            except ValueError:
                rejected.append(index)
        changed = len(items) - len(rejected)
        if changed:
            change(db, task, operation, changed, advance(db, task))
        return {
            **records.summary(db, task["id"]),
            "changed": changed,
            "rejected": rejected,
            "status": "partial" if rejected else "completed",
        }


def review(db, task, payload):
    key = task["id"]
    number = records.number(payload["number"], 2**31)
    row = db.execute("SELECT state,priority FROM items WHERE job=? AND number=?", (key, number)).fetchone()
    if not row or task["paused"] or task["phase"] in ("cancelled", "empty"):
        raise records.StaleRevision
    choice, state = payload["choice"], row["state"]
    if choice == "dismiss" and state in ("drafted", "hold", "chosen", "kept"):
        db.execute("UPDATE items SET state='dismissed',draft=NULL WHERE job=? AND number=?", (key, number))
    elif choice == "keep" and state == "drafted" and task["policy"] == "draft":
        db.execute(
            "UPDATE items SET state='kept',draft=coalesce(?,draft) WHERE job=? AND number=?",
            (records.text(payload["text"]) if "text" in payload else None, key, number),
        )
    elif choice == "clarify" and state == "hold":
        # Return only this item to its original phase. The answer is local to this task.
        phase, next_state = ("discover", "new") if row["priority"] is None else ("draft", "selected")
        db.execute(
            "UPDATE items SET state=?,question=? WHERE job=? AND number=?",
            (next_state, "用户补充：" + records.text(payload["text"]), key, number),
        )
        return "discover" if task["phase"] == "discover" else phase
    else:
        raise ValueError
    return advance(db, task)


def control(work, operation, payload, *, allowed_origins=None):
    required = {"id", "revision"}
    if operation == "review":
        required.update({"choice", "number"})
    records.fields(payload, required, {"text"} if operation == "review" else ())
    with records.database(work, write=True) as db:
        task = current(db, payload)
        if allowed_origins is not None and task["source"]["origin"] not in allowed_origins:
            raise PermissionError
        phase, paused = task["phase"], bool(task["paused"])
        if operation == "review":
            phase = review(db, task, payload)
            operation = payload["choice"]
        elif operation == "pause" and phase in {"discover", "draft"} and not paused:
            paused = True
        elif operation == "resume" and paused:
            paused = False
        elif operation == "cancel" and phase in {"discover", "draft", "review"}:
            phase, paused = "cancelled", False
        else:
            raise records.StaleRevision
        change(db, task, operation, 1, phase, paused=paused)
        return records.summary(db, task["id"])
