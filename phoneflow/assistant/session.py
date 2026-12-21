"""One turn of a local conversation. Decisions are supplied by the current caller."""

from . import decisions, records, reports


def overview(task):
    counts, total = task["counts"], task["total"]
    skipped = counts.get("seen", 0) + counts.get("protected", 0)
    read = total - counts.get("new", 0) - skipped
    drafts = counts.get("drafted", 0) + counts.get("kept", 0)
    waiting = counts.get("hold", 0)
    chosen = counts.get("chosen", 0)
    unit = {"post": "篇作品", "comment": "条评论", "message": "条文字消息"}[task["kind"]]
    parts = [f"这次有 {total} {unit}", f"已看过 {read} {unit[0]}"]
    for n, label, measure in ((skipped, "跳过已有记录的", unit), (chosen, "已挑出", unit),
                              (drafts, "写好草稿", "份"), (waiting, "需要你补充", unit)):
        if n:
            parts.append(f"{label} {n} {measure}")
    if not total:
        parts = ["上次没有保存可用的" + unit[1:] + "，可以换一份记录"]
    elif task["phase"] == "done" and not (chosen or drafts) and read:
        parts.append("没有需要继续处理的内容")
    if task["source_status"] == "partial":
        parts.append("原来只保存了一部分")
    if "authors" in task:
        authors = task["authors"]
        if authors["known"]:
            parts.append(f"能区分出 {authors['known']} 个不同的平台账号")
        if authors["unknown"]:
            parts.append(f"选中的评论里有 {authors['unknown']} 条看不到账号，无法确定人数")
    if task["paused"]:
        parts.append("已暂停，之前的结果都在")
    elif task["phase"] == "cancelled":
        parts.append("已停止，之前的结果都在")
    return {"read": read, "skipped": skipped, "drafts": drafts, "waiting": waiting,
            "chosen": chosen, "message": "，".join(parts) + "。没有发送任何内容。"}


def turn(work, obj):
    """Start, resume reading, or accept a batch and return just the next useful work."""
    from .api import page

    records.fields(obj, (), {"start", "id", "reply", "private", "size"})
    if len(obj.keys() & {"start", "id", "reply"}) != 1:
        raise ValueError
    size = records.number(obj.get("size", 15), records.BATCH_SIZE)
    private = obj.get("private") is True
    outcome = {}
    if "start" in obj:
        request = obj["start"]
        if not isinstance(request, dict) or "private" in request:
            raise ValueError
        if request.get("kind") == "message":
            request = {**request, "private": private}
        created = reports.create_recent(work, request) if "recent" in request else records.create(work, request)
        if not created.get("id"):
            return created
        key = created["id"]
    elif "reply" in obj:
        batch = obj["reply"]
        records.fields(batch, {"id", "revision", "items"})
        with records.database(work) as db:
            job = records.job(db, batch["id"])
        if job["kind"] == "message" and not private:
            raise PermissionError
        op = {"discover": "decide", "draft": "draft"}.get(job["phase"])
        if not op:
            raise records.StaleRevision
        saved = decisions.apply(work, op, batch)
        key = saved["id"]
        outcome = {k: saved[k] for k in ("changed", "rejected", "status")}
    else:
        key = obj["id"]
    with records.database(work) as db:
        job = records.job(db, key)
        if job["kind"] == "message" and not private:
            raise PermissionError
        task = records.summary(db, key)
        action = None if task["paused"] else {"discover": "decide", "draft": "draft"}.get(task["phase"])
        result = {**task, **outcome, "overview": overview(task), "action": action}
        query = {"size": size, "private": private}
        if action:
            result.update(page(work, db, job, query, pending=True))
            result["settings"] = job["settings"]
            if action == "draft" and job["kind"] != "message":
                result["recent_drafts"] = [r[0] for r in db.execute(
                    """SELECT substr(draft,1,180) FROM items WHERE job=? AND state IN ('drafted','kept')
                       ORDER BY number DESC LIMIT 3""", (key,)
                )]
        else:
            result["items"] = []
            result["more"] = False
            if not task["paused"] and task["phase"] in ("review", "done"):
                result["results"] = {
                    state: page(work, db, job, {**query, "state": state})
                    for state in ("hold", "drafted", "chosen", "kept") if task["counts"].get(state)
                }
        return result
