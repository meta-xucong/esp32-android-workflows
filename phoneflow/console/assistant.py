"""Narrow console view of the local assistant. No model input, phone actions or publish routes."""

from .. import live
from ..assistant import api, decisions, records, sources
from .catalog import RequestError


def origins(app):
    allowed = set()
    for alias, (config, _) in app.devices.items():
        try:
            settings, _, _ = live.binding(config, alias)
            allowed.add(sources.fingerprint("adb", alias, settings["_binding"]))
        except (ValueError, OSError, live.DeviceNotConfigured):
            continue
    return allowed


def public_summary(db, key):
    result = records.summary(db, key)
    if result["kind"] == "message":
        result["goal"] = "整理指定微信会话"
    return result


def panel(app, query):
    if query.get("view") == "profiles":
        return records.preferences(app.work, "profiles", {})
    allowed = origins(app)
    with records.database(app.work) as db:
        if "id" not in query:
            view = query.get("view")
            rows = db.execute(
                """SELECT id FROM jobs WHERE json_extract(source,'$.mode')='adb'
                               AND json_extract(source,'$.origin') IN (SELECT value FROM json_each(?))
                               AND (?=0 OR (paused=0 AND phase!='cancelled' AND EXISTS (
                                 SELECT 1 FROM items WHERE items.job=jobs.id AND state IN ('hold','drafted'))))
                               AND (?=0 OR (kind!='message' AND EXISTS (
                                 SELECT 1 FROM items WHERE items.job=jobs.id AND state='kept')))
                               ORDER BY updated DESC,rowid DESC LIMIT 51 OFFSET ?""",
                (records.pack(sorted(allowed)), view == "attention", view == "kept",
                 max(0, int(query.get("offset", 0)))),
            ).fetchall()
            return {"jobs": [public_summary(db, r[0]) for r in rows[:50]], "more": len(rows) > 50}
        task = records.job(db, query["id"])
        if task["source"]["origin"] not in allowed:
            raise RequestError("找不到这台手机的助手任务。")
        result = public_summary(db, task["id"])
        if task["kind"] == "message":
            return {**result, "items": [], "more": False}
        page = {"after": int(query.get("after", 0)), "size": 12, "state": query.get("state")}
        return {**result, **api.page(app.work, db, task, page, panel=True)}


def change(app, payload):
    operation = payload.get("operation")
    if operation not in ("review", "pause", "resume", "cancel"):
        raise RequestError("这里仅能整理本机草稿或管理助手任务。")
    try:
        data = {k: v for k, v in payload.items() if k != "operation"}
        with records.database(app.work) as db:
            task = records.job(db, data.get("id"))
            if operation == "review" and task["kind"] == "message":
                raise RequestError("请回到原来的 Codex 对话处理微信内容。")
        decisions.control(app.work, operation, data, allowed_origins=origins(app))
        return {"saved": True}
    except records.StaleRevision:
        raise RequestError("任务已经更新。请刷新后查看最新内容。") from None
