"""A local, explicit worklist for collected public comments, not live notifications."""
from . import public_interaction as pub
from .catalog import RequestError

PAGE = 30
DISPOSITIONS = {"pending", "human", "ignored"}
NAMES={"douyin":"抖音","xhs":"小红书"}
TABLES={"douyin":"douyin_dispositions","xhs":"xhs_dispositions"}


def report_for(app,body,platform="douyin"):
    if platform not in NAMES or body.get("platform",platform)!=platform:
        raise RequestError("请选择当前平台评论。")
    report=pub.source_report(app,body.get("device"),body.get("source_run"),platform)
    if not report[1]["flow"]["name"].startswith(platform+"_"):
        raise RequestError("请选择独立的"+NAMES[platform]+"采集记录。")
    return report


def table(db,platform):
    db.execute(f"""CREATE TABLE IF NOT EXISTS {TABLES[platform]}(
        key TEXT PRIMARY KEY, original TEXT NOT NULL, commenter TEXT NOT NULL,
        disposition TEXT NOT NULL)""")


def resolve(app, body, report, ref, cid,platform):
    request = {"device": body["device"], "source_run": body["source_run"],
               "platform": platform, "ref": ref, "kind": "reply", "comment_id": cid}
    _, _, _, key, _, _, args = pub.source(app, request, report=report)
    return key, args


def handling_for(db,key,args,platform):
    comment=args["comment_ref"]
    row=db.execute(f"SELECT original,commenter,disposition FROM {TABLES[platform]} WHERE key=?",(key,)).fetchone()
    return row[2] if row and tuple(row[:2])==(comment["text"], comment.get("commenter_name") or "") else "pending"


def manual_hold(app,key,args,platform):
    with pub.drafts(app.work) as db:
        table(db,platform)
        return handling_for(db,key,args,platform) != "pending"


def get_row(app, body, report, ref, cid, db,platform):
    key, args = resolve(app, body, report, ref, cid,platform)
    comment = args["comment_ref"]
    identity = (comment["text"], comment.get("commenter_name") or "")
    handling = handling_for(db,key,args,platform)
    saved = pub.current(app, key, "reply",args)
    state = saved["state"] or (handling if handling != "pending" else "draft" if saved["revision"] else "pending")
    return {"key": key,"platform":platform, "ref": ref, "id": cid, "title": args["target"]["title"],
            "author_name": args["target"]["author_name"], "text": identity[0], "commenter_name": identity[1],
            "status": state, "revision": saved["revision"], "knowledge_stale": saved["knowledge_stale"],"context_stale":saved["context_stale"]}


def listing(app,body,platform="douyin"):
    report=report_for(app,body,platform)
    try:
        offset = int(body.get("offset", 0))
    except (ValueError, TypeError):
        raise RequestError("请选择有效的评论页。") from None
    if not 0 <= offset <= 100000:
        raise RequestError("请选择有效的评论页。")
    pairs = list(dict.fromkeys((r["post_ref"], r["id"]) for r in report[4]["rows"]
        if r.get("platform") == platform and isinstance(r.get("post_ref"), str) and r["post_ref"]
        and isinstance(r.get("id"), str) and r["id"]))
    entries = []; unavailable = 0
    with pub.drafts(app.work) as db:
        table(db,platform)
        for ref, cid in pairs[offset:offset+PAGE]:
            try:
                entries.append(get_row(app, body, report, ref, cid, db,platform))
            except RequestError:
                unavailable += 1
    return {"device": body["device"], "source_run": body["source_run"],"platform":platform, "entries": entries,
            "scope": "saved_public_comments", "total_candidates": len(pairs), "unavailable_on_page": unavailable,
            "next": offset+PAGE if offset+PAGE < len(pairs) else None,
            "previous": max(0, offset-PAGE) if offset else None}


def disposition(app,body,platform="douyin"):
    report=report_for(app,body,platform)
    if not isinstance(body.get("disposition"),str) or body["disposition"] not in DISPOSITIONS:
        raise RequestError("请选择处理方式。")
    ref, cid = body.get("ref"), body.get("comment_id")
    with app.lock:
        if body["device"] in app.busy:
            raise RequestError("手机正在处理任务，请稍后再操作。")
        with pub.drafts(app.work) as db:
            table(db,platform)
            # Console writers share the same lock; original send still uses
            # its separate durable dispatch ledger.
            current = get_row(app, body, report, ref, cid, db,platform)
            if (current["status"] in {"submitted", "unknown"} or
                    current["status"] != body.get("expected_status") or current["revision"] != body.get("revision")):
                raise RequestError("处理状态已变化，请刷新原评论。")
            db.execute(f"""INSERT INTO {TABLES[platform]}(key,original,commenter,disposition) VALUES(?,?,?,?)
                ON CONFLICT(key) DO UPDATE SET original=excluded.original,commenter=excluded.commenter,
                disposition=excluded.disposition""", (current["key"], current["text"],current["commenter_name"],body["disposition"]))
    with pub.drafts(app.work) as db:
        return get_row(app, body, report, ref, cid, db,platform)
