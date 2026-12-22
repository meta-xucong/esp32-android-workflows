"""Finite groups of local public tasks. No worker remains alive between calls."""

import json
from uuid import uuid4

from ..archive import NoObservations
from ..storage import timestamp
from . import decisions, handoff, records, reports, session

MAX_TASKS = 12
LOCAL_ERRORS = (ValueError, LookupError, TypeError, OSError, NoObservations)


def recent(work, obj):
    records.fields(obj, (), {"size"})
    size = records.number(obj.get("size", 10), 30)
    with records.database(work) as db:
        rows = db.execute("SELECT id,name,created FROM sequences ORDER BY created DESC,rowid DESC LIMIT ?", (size,))
        return {"sequences": [dict(row) for row in rows]}


def prepare(work, value, position):
    """Resolve 'last search' once, before an intervening search can change its meaning."""
    obj = dict(value) if isinstance(value, dict) else {}
    dependency = obj.pop("depends_on", None)
    follow = "from_selected" in obj
    if follow:
        if dependency is not None or "run_id" in obj or "recent" in obj:
            raise ValueError
        dependency = records.number(obj.pop("from_selected"), position - 1)
    if dependency is not None:
        records.number(dependency, position - 1)
    if obj.get("kind", "comment") not in ("comment", "post") or "private" in obj:
        return None, None, "聊天记录请单独指定，这次没有读取。"
    records.fields(obj, {"goal"}, (records.OPTIONS - {"private"}) | {"run_id", "recent"})
    records.text(obj["goal"], 600)
    if "recent" in obj:
        query = obj.pop("recent")
        records.fields(query, (), {"keyword", "device", "day"})
        if "run_id" in obj:
            raise ValueError
        if "platform" in obj:
            query = {**query, "platform": obj["platform"]}
        found = reports.find(work, query)
        if found["match"] != "latest":
            return dependency, None, "“" + obj["goal"] + "”没能开始。" + found["message"]
        obj["run_id"] = found["reports"][0]["run_id"]
    if not follow:
        records.text(obj["run_id"], 128)
    with records.database(work) as db:
        settings = records.task_settings(db, obj)
    return dependency, records.pack({"task": obj, "settings": settings, "follow": follow}), None


def start(work, obj):
    requests = obj["start"]
    if not isinstance(requests, list) or not 1 <= len(requests) <= MAX_TASKS:
        raise ValueError
    name = records.text(obj.get("name", "一起整理的任务"), 120)
    key, parts = uuid4().hex, []
    for position, value in enumerate(requests, 1):
        try:
            part = prepare(work, value, position)
        except LOCAL_ERRORS:
            part = (None, None, "这项要求没有说清楚，先跳过，其他照常处理。")
        parts.append((key, position, *part))
    with records.database(work, write=True) as db:
        db.execute("INSERT INTO sequences(id,name,created) VALUES(?,?,?)", (key, name, timestamp()))
        db.executemany("""INSERT INTO sequence_parts(list_id,position,dependency,request,issue)
                          VALUES(?,?,?,?,?)""", parts)
    return key


def parts(db, key):
    group = db.execute("SELECT * FROM sequences WHERE id=?", (key,)).fetchone()
    if group is None:
        raise LookupError
    rows = db.execute("SELECT * FROM sequence_parts WHERE list_id=? ORDER BY position", (key,))
    return group, rows.fetchall()


def control(work, key, command):
    if command not in ("pause", "resume", "cancel"):
        raise ValueError
    with records.database(work, write=True) as db:
        group, rows = parts(db, key)
        if group["state"] == "cancelled" or (command == "resume" and group["state"] != "paused"):
            raise records.StaleRevision
        state = {"pause": "paused", "resume": "active", "cancel": "cancelled"}[command]
        db.execute("UPDATE sequences SET state=? WHERE id=?", (state, key))
        for row in rows:
            if not row["job"]:
                continue
            job = records.job(db, row["job"])
            if job["phase"] not in ("discover", "draft"):
                continue
            if command == "resume" and not row["paused_here"]:
                continue
            if command == "pause" and job["paused"]:
                continue
            decisions.change(db, job, command, 1, "cancelled" if command == "cancel" else job["phase"],
                             paused=command == "pause")
            db.execute("UPDATE sequence_parts SET paused_here=? WHERE job=?", (command == "pause", job["id"]))
        if command == "cancel":
            db.execute("UPDATE sequence_parts SET request=NULL WHERE list_id=? AND job IS NULL", (key,))


def accept(work, key, response, *, failed=False):
    records.fields(response, {"id", "revision"} if failed else {"id", "revision", "items"})
    with records.database(work) as db:
        group, rows = parts(db, key)
        part = next((r for r in rows if r["job"] and r["job"] == response["id"]), None)
        if not part or part["issue"] or group["state"] != "active":
            raise records.StaleRevision
        task = decisions.current(db, response)
        op = {"discover": "decide", "draft": "draft"}.get(task["phase"])
        if not op or task["paused"]:
            raise records.StaleRevision
    if not failed:
        try:
            saved = decisions.apply(work, op, response)
        except (ValueError, TypeError):
            failed = True
        else:
            failed = not saved["changed"]
    # One correction for a stalled batch, then isolate just that job. No retry loop.
    with records.database(work, write=True) as db:
        if failed:
            task = decisions.current(db, response)
            if part["failures"]:
                decisions.change(db, task, "pause", 1, task["phase"], paused=True)
                message = "这项没能继续，结果已保留。可以稍后单独恢复。"
                db.execute("UPDATE sequence_parts SET issue=? WHERE job=?", (message, task["id"]))
                return {"notice": message}
            db.execute("UPDATE sequence_parts SET failures=1 WHERE job=?", (task["id"],))
            return {"notice": "这批没有处理完，只重试一次。"}
        db.execute("UPDATE sequence_parts SET failures=0 WHERE job=?", (task["id"],))
        return {"rejected": saved["rejected"]}


def totals(work, key):
    """Count each underlying public object once, but each distinct draft separately."""
    with records.database(work) as db:
        rows = db.execute(
            """SELECT j.kind,
               count(DISTINCT CASE WHEN i.state NOT IN ('new','protected','seen') THEN i.origin_key END),
               count(CASE WHEN i.state IN ('kept','drafted') THEN 1 END)
               FROM sequence_parts p JOIN jobs j ON p.job=j.id JOIN items i ON j.id=i.job
               WHERE p.list_id=? AND j.kind IN ('post','comment') GROUP BY j.kind""", (key,)
        )
        counts = {"comments": 0, "posts": 0, "drafts": 0}
        for kind, unique, drafts in rows:
            counts[kind + "s"] = unique
            counts["drafts"] += drafts
        return counts


def next_work(work, key, size):
    with records.database(work) as db:
        group, rows = parts(db, key)
    active = group["state"] == "active"
    result = {"id": key, "name": group["name"], "state": group["state"], "can_publish": False,
              "parts": [], "current": None}
    produced = set()
    no_matches = set()
    for row in rows:
        position, job = row["position"], row["job"]
        part = {"position": position}
        result["parts"].append(part)
        if row["issue"]:
            part.update(issue=row["issue"], job=job)
            continue
        if not job:
            if not active:
                part["message"] = "尚未开始" if group["state"] == "paused" else "已停止"
                continue
            request = json.loads(row["request"])
            part["goal"] = request["task"]["goal"]
            if request.get("follow") and row["dependency"] in no_matches:
                part.update(not_needed=True, message="前面没有选出合适的内容，这项不用做。")
                no_matches.add(position)
                continue
            if row["dependency"] and row["dependency"] not in produced:
                part["message"] = "前一项还没选出合适内容，这项先不做。"
                part["deferred"] = True
                continue
            if result["current"]:
                part["message"] = "接下来处理"
                continue
            try:
                task = request["task"]
                upstream = None
                if request.get("follow"):
                    upstream = handoff.read(work, key, row["dependency"], task)
                    task["run_id"] = upstream["source"]["run_id"]
                    if upstream["direct"]:
                        task.setdefault("limit", max(1, len(upstream["items"])))
                created = records.create(work, task, part=(key, position), frozen=request["settings"],
                                         upstream=upstream)
                job = created["id"]
            except LOCAL_ERRORS:
                issue = "“" + part["goal"] + "”没能打开原资料，其他任务继续。"
                with records.database(work, write=True) as db:
                    db.execute("""UPDATE sequence_parts SET issue=?,request=NULL
                                  WHERE list_id=? AND position=? AND job IS NULL""", (issue, key, position))
                part["issue"] = issue
                continue
        with records.database(work) as db:
            summary = records.summary(db, job)
        overview = session.overview(summary)
        part.update(job=job, goal=summary["goal"], phase=summary["phase"], paused=summary["paused"], **overview)
        if summary["phase"] in ("review", "done") and (overview["chosen"] or overview["drafts"]):
            produced.add(position)
        elif summary["phase"] in ("empty", "done"):
            no_matches.add(position)
        if active and not result["current"] and not summary["paused"] and summary["phase"] in ("discover","draft"):
            result["current"] = session.turn(work, {"id": job, "size": size})
            result["current"]["position"] = position
    issues = sum("issue" in p for p in result["parts"])
    result["issues"] = issues
    if not result["current"] and active:
        waiting = sum(p.get("waiting", 0) for p in result["parts"])
        paused = sum(bool(p.get("paused")) for p in result["parts"])
        deferred = sum(bool(p.get("deferred")) for p in result["parts"])
        result["message"] = "这轮整理结束。" if any("phase" in p for p in result["parts"]) else "这次没有可整理的内容。"
        counts = result["totals"] = totals(work, key)
        quantities = [f"{counts[k]} {unit}" for k, unit in (("posts", "篇作品"), ("comments", "条评论"))
                      if counts[k]]
        if quantities:
            result["message"] += "去掉重复后看过 " + "、".join(quantities) + "。"
        if counts["drafts"]:
            result["message"] += f"写好草稿 {counts['drafts']} 份。"
        if waiting:
            result["message"] += f"有 {waiting} 条等你补充。"
        if paused:
            result["message"] += f"有 {paused} 项已暂停。"
        if deferred:
            result["message"] += f"有 {deferred} 项还没有可用的前一步结果。"
        if issues:
            result["message"] += f"有 {issues} 项没有完成，其他结果已保留。"
        result["message"] += "没有发送任何内容。"
        result["state"] = ("waiting" if waiting or paused else "partial" if issues or deferred else "finished")
    elif active:
        result["state"] = "working"
    else:
        result["message"] = "整组已暂停，之前的结果都在。" if group["state"] == "paused" else "整组已停止，之前的结果都在。"
    return result


def turn(work, obj):
    records.fields(obj, (), {"start", "name", "id", "reply", "problem", "command", "size"})
    size = records.number(obj.get("size", 15), records.BATCH_SIZE)
    notice = {}
    if "start" in obj:
        records.fields(obj, {"start"}, {"name", "size"})
        key = start(work, obj)
    else:
        records.fields(obj, {"id"}, {"reply", "problem", "command", "size"})
        key = records.text(obj["id"], 64)
        if len(obj.keys() & {"reply", "problem", "command"}) > 1:
            raise ValueError
        if "command" in obj:
            control(work, key, obj["command"])
        elif "reply" in obj or "problem" in obj:
            notice = accept(work, key, obj.get("reply", obj.get("problem")), failed="problem" in obj)
    return {**next_work(work, key, size), **notice}
