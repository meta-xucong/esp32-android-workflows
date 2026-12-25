"""Link an individually verified notification original to an existing public comment.

This is deliberately not a notification-row parser. Nonempty native notification
controls have not yet been captured on an actual handset. A preview string alone
is not evidence of the event type or original identity. The operator first opens
and checks the specific original (same device/account), or a future verified
native adapter supplies that exact observation. This module searches only local
saved observations, reusing the existing comment worklist and draft pipeline.
It never starts a phone job, grants a publication permit, or marks a notice read.
"""
import argparse
import json
import sys
from pathlib import Path

from . import archive, runtime
from .adapters.social_identity import ACCOUNT_ID
from .assistant import discussion
from .console import public_interaction as pub, social_comments as comments, one_shot
from .console.catalog import RequestError

HISTORY_LIMIT = 50
POST_FIELDS = ("title", "author_name")
COMMENT_FIELDS = ("commenter_name", "text")
RELATION_FIELDS = ("thread_ref", "parent_id", "reply_to")
MATCH_FIELDS = ("post_ref", "comment_id", "author_ref", "commenter_ref", *RELATION_FIELDS)


def _required(body, field, limit):
    value = body.get(field)
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise RequestError("请核对原作品标题、作者及原评论的完整文字、作者。")
    return value


def _observation(body):
    if not isinstance(body, dict) or body.get("platform") not in {"douyin", "xhs"}:
        raise RequestError("请选择原通知所在平台。")
    if body.get("notice_kind") != "comment":
        raise RequestError("请先核实这是一条评论通知。点赞、关注和仅@提示不能当作原评论。")
    if body.get("original_confirmed") is not True or body.get("same_account_confirmed") is not True:
        raise RequestError("请先打开通知的原作品，确认实际评论和当前账号与历史记录一致。通知预览不能直接用于关联。")
    alias = _required(body, "device", 120)
    account = _required(body, "account_ref", 100)
    if not ACCOUNT_ID.fullmatch(account):
        raise RequestError("请核实通知所属原生账号。")
    query = {key: _required(body, key, limit) for key, limit in (
        ("title", 1000), ("author_name", 300), ("commenter_name", 300), ("text", 4000))}
    # Root vs. nested replies is a real identity dimension. A nested original
    # needs explicit comparison to the observed parent, not just matching words.
    depth = body.get("depth")
    if type(depth) is not int or not 0 <= depth <= 32:
        raise RequestError("请核实原评论是一级评论还是某条评论下的回复。")
    query["depth"] = depth
    for field in MATCH_FIELDS:
        if field in body:
            query[field] = _required(body, field, 500)
    if "parent_commenter_name" in body or "parent_text" in body:
        query["parent_commenter_name"] = _required(body,"parent_commenter_name",300)
        query["parent_text"] = _required(body,"parent_text",4000)
    if depth and not ((query.get("parent_id") and query.get("thread_ref")) or query.get("parent_text")):
        raise RequestError("这是一条楼中楼回复，请核实它所回复的父评论作者和完整文字。")
    if not depth and any(k in query for k in ("parent_id", "reply_to", "parent_text")):
        raise RequestError("原评论层级与回复关系不一致，请重新核实。")
    return alias, account, query


def _sources(app, alias, platform, body):
    if "source_run" in body:
        return [_required(body, "source_run", 120)]
    return [r["run_id"] for r in archive.history(app.work,device=alias,limit=HISTORY_LIMIT)["runs"]
            if r.get("mode")=="adb" and r.get("status") in {"completed","partial"}
            and r.get("workflow","").startswith(platform+"_") and r.get("saved_posts",0)>0]


def _matches(data, platform, query):
    parents = discussion.index(data["rows"]) if query.get("parent_text") else {}
    for post in data["items"]:
        if post.get("platform") != platform or any(post.get(k)!=query[k] for k in POST_FIELDS):
            continue
        if "post_ref" in query and post.get("ref") != query["post_ref"]:
            continue
        if "author_ref" in query and post.get("author_ref") != query["author_ref"]:
            continue
        for row in data["rows"]:
            if (row.get("platform") != platform or row.get("post_ref") != post.get("ref")
                    or any(row.get(k)!=query[k] for k in COMMENT_FIELDS)):
                continue
            # Missing depth is not evidence of a root comment. The existing
            # real adapters emit explicit depth=0 for top-level comments.
            if type(row.get("depth")) is not int or row["depth"] != query["depth"]:
                continue
            if "comment_id" in query and row.get("id") != query["comment_id"]:
                continue
            if any(field in query and row.get(field)!=query[field]
                   for field in ("commenter_ref", *RELATION_FIELDS)):
                continue
            if query.get("parent_text"):
                parent=parents.get((platform,post.get("ref"),row.get("parent_id")))
                if (not parent or not row.get("thread_ref")
                        or parent.get("thread_ref")!=row.get("thread_ref")
                        or parent.get("text")!=query["parent_text"]
                        or parent.get("commenter_name")!=query["parent_commenter_name"]):
                    continue
            yield post.get("ref"), row.get("id")


def _summary(app, body, report, ref, cid):
    key, args = comments.resolve(app, body, report, ref, cid, body["platform"])
    with pub.drafts(app.work) as db:
        comments.table(db, body["platform"])
        row = comments.get_row(app, body, report, ref, cid, db, body["platform"])
    return key, pub.source_context(args), row, pub.current(app,key,"reply",args)


def associate(app, body):
    """Return one exact *saved* original, or require review without side effects.

    The original-confirmation flags are operator attestations; archived source
    profiles alone do not prove a native account. Thus this endpoint is strictly
    draft-only, and real publication, if separately requested, still goes through
    public_interaction's existing exact-target resolver and confirmation.
    """
    alias, account, query = _observation(body)
    platform = body["platform"]
    runs = _sources(app,alias,platform,body)
    candidates, unavailable, skipped = {}, 0, 0
    for run in runs:
        source_body = {"device":alias,"platform":platform,"source_run":run}
        try:
            report = comments.report_for(app,source_body,platform)
        except (RequestError, LookupError, ValueError, runtime.DeviceMismatch, archive.NoObservations):
            skipped += 1
            continue
        if (("device_id" in body and report[2].get("device_id")!=body["device_id"])
                or ("binding_revision" in body and report[2].get("revision")!=body["binding_revision"])):
            skipped += 1
            continue
        pairs = list(dict.fromkeys(_matches(report[4],platform,query)))
        # Even an unresolved match is ambiguity, not permission to pick a
        # different match from another post/source/run.
        for ref,cid in pairs:
            try:
                key,context,row,saved = _summary(app,source_body,report,ref,cid)
            except (RequestError, LookupError, ValueError, runtime.DeviceMismatch):
                unavailable += 1
                continue
            entry = {**source_body,"ref":ref,"comment_id":cid,"kind":"reply"}
            candidates.setdefault((key,context),(entry,row,saved))
    count = len(candidates)
    base = {"scope":"operator_reviewed_saved_comment","platform":platform,"device":alias,
            "account_ref":account,"searched_runs":len(runs)-skipped,"skipped_records":skipped,"unavailable_records":unavailable,
            "publication_authorized":False}
    if unavailable or count!=1:
        if unavailable:
            reason="存在无法核实或有冲突的历史记录，请选定原作品重新核对。"
        elif skipped and "source_run" in body:
            reason="指定记录不可读取、账号或原手机绑定已变化，请重新选择。"
        elif count>1:
            reason="多个原评论都符合通知内容，请核对具体作品和评论身份。"
        else:
            reason="已查找的本机记录没有完全一致的原评论，请采集原作品评论后再关联。"
        return {**base,"status":"needs_review","candidate_count":count,"reason":reason}
    source,row,saved = next(iter(candidates.values()))
    draftable = row["status"] in {"pending","draft"} and not row.get("context_stale") and not row.get("knowledge_stale")
    return {**base,"status":"linked_saved_original","candidate_count":1,"source":source,
            "comment":row,"existing_draft":saved["text"],"revision":saved["revision"],
            "can_draft":draftable,
            "reason":"已关联本机历史原评论。真实平台仍须核对原评论，未执行回复。"
                      if draftable else "原评论草稿或处置状态需要人工核对，未生成新稿。"}


def draft(app, body):
    """Explicitly generate an unsent preview through the existing exact source."""
    if not isinstance(body,dict) or body.get("confirmed") is not True:
        raise RequestError("请确认仅根据核实的原评论生成一条本机草稿。")
    linked = associate(app,body)
    if linked["status"] != "linked_saved_original" or not linked["can_draft"]:
        return {**linked,"draft_generated":False,"saved":False}
    if linked["existing_draft"]:
        return {**linked,"draft_generated":False,"saved":False,"text":linked["existing_draft"],
                "reason":"保留该原评论已有草稿，不重复生成。"}
    result = one_shot.generate(app,{**linked["source"],"revision":linked["revision"],"confirmed":True})
    # one_shot checks the source and draft on both ends of the model call;
    # also repeat our notification association, so a concurrently changed
    # disposition or ambiguous original cannot promote a late result.
    latest = associate(app,body)
    if (latest["status"]!="linked_saved_original" or latest["source"]!=linked["source"]
            or not latest["can_draft"] or latest["revision"]!=linked["revision"]
            or latest["comment"]!=linked["comment"]):
        raise RequestError("原评论或处理状态已变化，未保留此次草稿。")
    return {**latest,**result,"draft_generated":bool(result.get("text")),
            **({"reason":"已生成待核对草稿；未保存、未发送。"} if result.get("text") else {}),
            "saved":False,"publication_authorized":False}


def main():
    parser=argparse.ArgumentParser(description="只在本机历史记录中关联已核实的通知原评论；不操作手机，不发送。")
    parser.add_argument("action",choices=("associate","draft"))
    parser.add_argument("--work-dir",type=Path,default=Path.cwd())
    parser.add_argument("--config",type=Path,default=Path("config/local.toml"))
    args=parser.parse_args()
    from .console.service import Console
    app=Console(args.work_dir,[args.config])
    raw=sys.stdin.read(16001)
    if len(raw)>16000:parser.error("原评论内容过长。")
    try:
        body=json.loads(raw)
        response=(associate if args.action=="associate" else draft)(app,body)
        from .presentation import link_output
        if response.get("source"):
            link=link_output({"run_id":response["source"]["source_run"]},"history",args.work_dir).get("console_url")
            if link:response["console_url"]=link
        print(json.dumps(response,ensure_ascii=False))
    except (RequestError, ValueError) as error:
        print(json.dumps({"status":"needs_review","reason":str(error),"publication_authorized":False},ensure_ascii=False))
        raise SystemExit(2)


if __name__=="__main__":
    main()
