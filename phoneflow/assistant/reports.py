"""Find saved public searches for natural-language requests, without opening a device."""

import json
import sqlite3
import unicodedata
from contextlib import closing
from datetime import date, datetime

from ..catalog import presets_for
from ..platforms import SOURCES
from . import records, sources


def topic(value):
    return "".join(unicodedata.normalize("NFKC", value).casefold().split())


def _counts(summary, name, selected, platforms):
    each = summary.get({"posts": "posts_by_platform", "comments": "by_platform"}[name])
    if selected and isinstance(each, dict) and selected in each:
        count = each[selected]
    elif not selected or len(platforms) == 1:
        count = summary.get(name)
    else:
        return None
    return count if type(count) is int and count >= 0 else None


def _matches(db, obj):
    # Do not read the original post/comment outputs. Device bindings stay inside the scope key.
    selected = obj.get("platform")
    keyword = topic(obj.get("keyword", ""))
    device = obj.get("device")
    sql = """
        SELECT r.run_id,r.created_at,r.status,r.device,
               json_extract(r.snapshot,'$.flow.params.keyword') AS keyword,
               json_extract(r.snapshot,'$.binding') AS binding,
               json_extract(r.snapshot,'$.source_profiles') AS profiles,
               json_extract(r.snapshot,'$.flow.params.account') AS account,
               group_concat(DISTINCT s.action) AS searches,
               CASE WHEN json_valid(c.summary) THEN
                   json_extract(c.summary,'$.posts','$.comments','$.posts_by_platform','$.by_platform')
               END AS counts
          FROM runs r JOIN steps s ON s.run_id=r.run_id
          LEFT JOIN run_control c ON c.run_id=r.run_id
         WHERE r.status IN ('completed','partial') AND (? IS NULL OR r.device=?)
           AND r.workflow IN (SELECT value FROM json_each(?))
           AND CASE WHEN json_valid(r.snapshot) THEN
               json_extract(r.snapshot,'$.mode')='adb'
               AND json_type(r.snapshot,'$.permit_digest') IS NULL
               AND json_type(r.snapshot,'$.flow.params.keyword')='text' END
           AND s.action IN (SELECT value FROM json_each(?))
           AND s.status IN ('completed','reading','deferred') AND s.output IS NOT NULL
           AND NOT EXISTS (SELECT 1 FROM steps p WHERE p.run_id=r.run_id AND p.action LIKE 'wechat.%')
         GROUP BY r.rowid ORDER BY r.created_at DESC,r.rowid DESC"""
    presets = [key for key in presets_for("skill") if not key.startswith(("wechat_", "open_"))]
    actions = [platform + ".search" for platform in SOURCES]
    for row in db.execute(sql, (device, device, json.dumps(presets), json.dumps(actions))):
        channels = sorted(action.partition(".")[0] for action in row["searches"].split(","))
        if selected and selected not in channels:
            continue
        word = row["keyword"].strip()
        if not word or (keyword and topic(word) != keyword):
            continue
        try:
            when = datetime.fromisoformat(row["created_at"]).astimezone()
        except (ValueError, OverflowError, OSError):
            continue
        if "day" in obj and when.date().isoformat() != obj["day"]:
            continue
        summary = dict(zip(("posts", "comments", "posts_by_platform", "by_platform"),
                           json.loads(row["counts"] or "[]")))
        shown = [selected] if selected else channels
        posts = _counts(summary, "posts", selected, channels)
        comments = _counts(summary, "comments", selected, channels)
        labels = ["和".join(SOURCES[p].label for p in shown) + "「" + word + "」",
                  when.strftime("%Y年%m月%d日 %H:%M:%S"), row["device"]]
        if posts is not None:
            labels.append(f"{posts} 篇作品")
        if comments is not None:
            labels.append(f"共保存 {comments} 条评论")
        if row["status"] == "partial":
            labels.append("只保存了一部分")
        scope = sources.fingerprint(row["device"], row["binding"], row["profiles"], row["account"],
                                    shown, topic(word))
        yield scope, {
            "run_id": row["run_id"], "device": row["device"], "created_at": row["created_at"],
            "keyword": word, "platforms": shown, "source_status": row["status"],
            "posts": posts, "comments": comments, "label": " · ".join(labels),
        }


def find(work, obj):
    records.fields(obj, (), {"keyword", "platform", "device", "day", "size"})
    size = records.number(obj.get("size", 5), 20)
    for key in ("device", "keyword", "platform", "day"):
        if key in obj:
            records.text(obj[key], 500)
    if "platform" in obj and obj["platform"] not in SOURCES:
        raise ValueError
    if "day" in obj and date.fromisoformat(obj["day"]).isoformat() != obj["day"]:
        raise ValueError

    path = work / ".local" / "runs.sqlite3"
    newest, others = {}, []
    if path.is_file():
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=3)) as db:
            db.row_factory = sqlite3.Row
            for scope, item in _matches(db, obj):
                # Keep different devices/accounts visible even behind many newer repeats.
                if scope not in newest:
                    newest[scope] = item
                elif len(others) <= size:
                    others.append(item)
                if len(newest) > size:
                    break
    reports = [*newest.values(), *others]
    if not reports:
        message = "电脑上没找到这次搜索的结果。可以告诉我当时搜的词，或换个日期再找。"
    elif len(newest) > 1:
        message = "找到了几份不同的结果。告诉我想用哪一份，比如搜索词、平台或时间。"
    else:
        message = "上次的搜索是" + reports[0]["label"] + "。"
    return {"reports": reports[:size], "more": len(reports) > size, "message": message,
            "match": "none" if not reports else "choose" if len(newest) > 1 else "latest"}


def create_recent(work, obj):
    if "run_id" in obj or "private" in obj or obj.get("kind", "comment") not in ("post", "comment"):
        raise ValueError
    payload = obj.copy()
    query = payload.pop("recent")
    records.fields(query, (), {"keyword", "device", "day"})
    if "platform" in payload:
        query = {**query, "platform": payload["platform"]}
    found = find(work, query)
    if found["match"] != "latest":
        return {**found, "created": False, "can_publish": False}
    return {**records.create(work, {**payload, "run_id": found["reports"][0]["run_id"]}), "created": True}
