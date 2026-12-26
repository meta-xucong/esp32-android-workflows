"""Single explicitly selected public work/comment interactions, disconnected from research."""
import hashlib
import json
import sqlite3
from contextlib import contextmanager
from uuid import NAMESPACE_URL, uuid4, uuid5

from .. import archive, live, ownership, runtime
from ..publishing import Permit, comment_address, comment_addressable
from ..storage import open_store
from .catalog import RequestError

KINDS={"like","comment","reply","forward"}
PASSIVE={"like","forward"}  # No draft; explicit positive action and recipient.
FLOW="public_interaction"
FIELDS=("platform","ref","legacy_ref","title","detail_title","author_name","author_ref",
        "keyword","search_screens","origin")


@contextmanager
def drafts(work):
    folder=work/".local"
    folder.mkdir(parents=True,exist_ok=True)
    db=sqlite3.connect(folder/"public-interactions.sqlite3",timeout=3)
    try:
        with db:
            db.execute("""CREATE TABLE IF NOT EXISTS drafts (
                key TEXT PRIMARY KEY, revision TEXT NOT NULL, text TEXT NOT NULL)""")
            columns={r[1] for r in db.execute("PRAGMA table_info(drafts)")}
            if not {"knowledge_refs","source_context","ai_binding"}<=columns:
                db.execute("BEGIN IMMEDIATE")
                columns={r[1] for r in db.execute("PRAGMA table_info(drafts)")}
                if "knowledge_refs" not in columns:db.execute("ALTER TABLE drafts ADD COLUMN knowledge_refs TEXT NOT NULL DEFAULT '[]'")
                if "source_context" not in columns:db.execute("ALTER TABLE drafts ADD COLUMN source_context TEXT")
                if "ai_binding" not in columns:db.execute("ALTER TABLE drafts ADD COLUMN ai_binding TEXT DEFAULT NULL")
                db.commit()
            yield db
    finally:
        db.close()


def source_report(app,alias,run,platform):
    if platform not in {"xhs","douyin"} or not isinstance(run,str) or not run.strip():
        raise RequestError("请选择一个原作品记录。")
    opts=app.access.binding(alias)
    with open_store(app.work) as store:
        snapshot=store.snapshot(run)
        state=store.db.execute("SELECT status FROM runs WHERE run_id=?",(run,)).fetchone()
    if (snapshot.get("device")!=alias or snapshot.get("mode")!="adb" or "permit_digest" in snapshot
            or not state or state[0] not in {"completed","partial"}):
        raise RequestError("请使用原手机的已完成作品记录。")
    settings,_,_=live.binding(opts["config"],alias)
    binding=settings["_binding"]
    runtime.check_binding(snapshot,binding)
    profile=settings.get("apps",{}).get(platform,{}).get("profile","current")
    previous=snapshot.get("source_profiles",{}).get(platform)
    if previous is not None and previous!=profile:
        raise RequestError("当前平台账号设置变了，请重新采集。")
    data=archive.snapshot(app.work,run)["data"]
    return opts,snapshot,binding,profile,data


def source(app,body,*,report=None):
    alias,run,platform,ref,kind=(body.get(n) for n in ("device","source_run","platform","ref","kind"))
    if platform not in {"xhs","douyin"} or kind not in KINDS or not all(
            isinstance(v,str) and v.strip() for v in (run,ref)):
        raise RequestError("请选择一个原作品或原评论。")
    opts,snapshot,binding,profile,data=report or source_report(app,alias,run,platform)
    choices=[p for p in data["items"] if p.get("platform")==platform and p.get("ref")==ref]
    if len(choices)!=1:
        raise RequestError("原作品找不到或不唯一。")
    post=choices[0]
    target={k:post[k] for k in FIELDS if k in post}
    from ..adapters.cards import addressable
    if not addressable(target):
        raise RequestError("这份记录没有足够信息重新定位原作品。请从搜索结果重新采集。")
    args={"target":target}
    comment_id=body.get("comment_id")
    if kind=="reply":
        if not isinstance(comment_id,str) or not comment_id:
            raise RequestError("请选择原评论。")
        rows=[r for r in data["rows"] if r.get("platform")==platform and r.get("post_ref")==ref and r.get("id")==comment_id]
        # Exact repeated observations are okay; different contents with same ID are not.
        identities={json.dumps({k:v for k,v in comment_address(r).items() if k!="screen"},sort_keys=True) for r in rows}
        if len(identities)!=1 or not rows[0].get("text"):
            raise RequestError("找不到能明确识别的原评论，不能改成普通评论。")
        row=rows[0]
        args["comment_ref"]=comment_address(row)
    elif comment_id:
        raise RequestError("当前动作不接受评论对象。")
    recipient=body.get("recipient")
    if kind=="forward":
        from ..adapters.forward import valid_recipient
        if not valid_recipient(recipient):
            raise RequestError("请输入平台内要转发给的准确联系人昵称。")
        args["recipient"]=recipient
    elif recipient:
        raise RequestError("本次动作不接受转发收件人。")
    note=body.get("note")
    if note is not None and note!="":
        if platform!="xhs" or kind!="forward" or not isinstance(note,str) or not note.strip() or len(note)>500 or not note.isprintable():
            raise RequestError("只有小红书原生分享可附单行备注（最多500字）。")
        args["note"]=note
    key=ownership.digest(binding,platform,profile,ref,kind,comment_id or recipient or "")
    return opts,snapshot,binding,key,platform,kind,args


def request_id(key,revision):
    return str(uuid5(NAMESPACE_URL,"phoneflow/public/"+key+"/"+revision))


def state(app,key,revision):
    if not revision:
        return None
    with open_store(app.work) as store:
        found=store.db.execute("""SELECT s.status FROM dispatches d LEFT JOIN steps s ON d.run_id=s.run_id
            WHERE d.mode='adb' AND d.request_id=?""",(request_id(key,revision),)).fetchone()
    return (found[0] if found and found[0] in {"submitted","unknown"} else "unknown") if found else None


def source_context(args):
    """Exact relevant original text and identity, not scroll count or screen position."""
    target=args["target"]
    comment=args.get("comment_ref")
    return json.dumps({"target":{k:target.get(k) for k in ("platform","ref","title","detail_title","author_name","author_ref")},
        "comment":({k:comment.get(k) for k in ("id","text","commenter_name","commenter_ref","post_ref","thread_ref","depth","parent_id","reply_to")}
                   | ({"read_scope":comment["read_scope"]} if comment.get("read_scope") is not None else {})) if comment else None},ensure_ascii=False,sort_keys=True)


def references_valid_for_public(work,refs,ai_binding):
    from ..assistant.knowledge import references_valid
    return ai_binding.get("knowledge_scope") is not None and references_valid(work,refs,audience="public",scope=ai_binding["knowledge_scope"])

def current(app,key,kind,args=None):
    if kind in PASSIVE:
        return {"revision":kind,"text":"","state":state(app,key,kind),"knowledge_refs":[],"knowledge_stale":False}
    with drafts(app.work) as db:
        row=db.execute("SELECT revision,text,knowledge_refs,source_context,ai_binding FROM drafts WHERE key=?",(key,)).fetchone()
    rev,text,raw,context,ai_raw=row if row else (None,"","[]",None,None)
    ai_binding=json.loads(ai_raw) if ai_raw else None
    from ..assistant.reply_context import token_valid
    refs=json.loads(raw)
    from ..assistant.knowledge import references_valid
    return {"revision":rev,"text":text,"state":state(app,key,rev),"knowledge_refs":refs,"knowledge_stale":bool(refs and (not ai_binding or not references_valid_for_public(app.work,refs,ai_binding))),
            "ai_binding":ai_binding,"context_stale":bool((rev and args is not None and context!=source_context(args)) or ai_binding and not token_valid(app.work,ai_binding))}


def get(app,body):
    _,_,_,key,platform,kind,args=source(app,body)
    post=args["target"]
    comment=args.get("comment_ref")
    from ..assistant import reply_context
    from .one_shot import model_view
    return {"key":key,"platform":platform,"kind":kind,
            "submission_available":kind!="reply" or comment_addressable(comment,post),
            "target":{"title":post["title"],"author":post["author_name"],
                      **({"comment":comment["text"],"commenter":comment.get("commenter_name") or ""} if comment else {}),
                      **({"recipient":args["recipient"],"note":args.get("note","")} if kind=="forward" else {})},
            **current(app,key,kind,args),"active_ai":reply_context.display(app,body.get("device")),"draft_model":model_view(app.work)}


def save(app,body):
    _,_,_,key,_,kind,args=source(app,body)
    if kind in PASSIVE:
        raise RequestError("本次动作不需要草稿。")
    text=body.get("text")
    if not isinstance(text,str) or len(text)>1000 or not text.strip() or not text.replace(" ","").isprintable():
        raise RequestError("请写一条非空的单行公开评论。")
    with app.lock:
        if body.get("device") in app.busy:
            raise RequestError("手机正执行任务，请完成后再修改这条草稿。")
    old=current(app,key,kind,args)
    if body.get("revision")!=old["revision"]:
        raise RequestError("草稿已有改动，请先刷新。")
    if old["state"]=="unknown":
        raise RequestError("前一次提交结果不确定，请先到平台核对，不自动换草稿重发。")
    if old["state"]=="submitted":
        raise RequestError("这次互动已经提交，原记录保留，不能换草稿重复提交。")
    refs=body.get("knowledge_refs",old["knowledge_refs"])
    from ..assistant import reply_context
    ai_binding=body.get("ai_binding",old["ai_binding"])
    if ai_binding is not None and not reply_context.validate_for_alias(app,body.get("device"),ai_binding):raise RequestError("手机 AI 设置已变化，请重新拟稿。")
    if refs:
        if ai_binding is None:ai_binding=reply_context.token(reply_context.for_alias(app,body.get("device")))
        if not references_valid_for_public(app.work,refs,ai_binding):raise RequestError("业务资料未获公开使用授权或已变更")
    from ..assistant.knowledge import references_valid
    if not references_valid(app.work,refs):raise RequestError("引用的业务资料已变化，请重新查询并拟稿。")
    if old["text"]!=text or refs!=old["knowledge_refs"] or old["context_stale"] or ai_binding!=old["ai_binding"]:
        revision=uuid4().hex
        with drafts(app.work) as db:
            # CAS check protects two concurrently editing browser tabs.
            prev=db.execute("SELECT revision FROM drafts WHERE key=?",(key,)).fetchone()
            if (prev[0] if prev else None)!=old["revision"]:
                raise RequestError("草稿已有改动，请先刷新。")
            db.execute("""INSERT INTO drafts(key,revision,text,knowledge_refs,source_context,ai_binding) VALUES (?,?,?,?,?,?) ON CONFLICT(key)
                DO UPDATE SET revision=excluded.revision,text=excluded.text,knowledge_refs=excluded.knowledge_refs,source_context=excluded.source_context,ai_binding=excluded.ai_binding""",
                (key,revision,text,json.dumps(refs,ensure_ascii=False),source_context(args),json.dumps(ai_binding,ensure_ascii=False) if ai_binding else None))
    return get(app,body)


def start(app,body):
    opts,original,binding,key,platform,kind,args=source(app,body)
    saved=current(app,key,kind,args)
    if kind=="reply":
        if not comment_addressable(args.get("comment_ref"),args["target"]):
            raise RequestError("这条评论仅支持查看与拟稿，原回复位置尚未可靠识别。")
        from .social_comments import manual_hold
        if manual_hold(app,key,args,platform):raise RequestError("原评论已转人工或标记无需回复，请先恢复待处理。")
    if (body.get("confirm") is not True or body.get("revision")!=saved["revision"]
            or not saved["revision"] or saved["state"]):
        raise RequestError("请核对本次动作；已提交或结果不确定的内容不能重复提交。")
    if saved.get("context_stale"):
        raise RequestError("原内容或讨论关系已变化，请核对并重新保存草稿。")
    if saved["knowledge_stale"]:
        raise RequestError("引用的业务资料已变化，请重新查询并拟稿。")
    if kind not in PASSIVE:
        if not saved["text"] or body.get("text")!=saved["text"]:
            raise RequestError("请先保存本次要发送的草稿。")
        args["text"]=saved["text"]
    grant=Permit(request_id(key,saved["revision"]),platform+"."+kind,args,
                 scope=ownership.enroll(app.work,binding))
    rid=uuid4().hex
    snap={"source_run_id":body["source_run"],"public_interaction":{"key":key,"revision":saved["revision"]},
          "flow":{"name":FLOW,"version":1,"steps":[{"id":"submit","action":grant.action,
                  "args":{k:"$permit."+k for k in args}}]}}
    def callback(identity):
        if identity!=binding:
            raise RequestError("原手机绑定有变更。")
        _,_,_,latest_key,_,_,latest_args=source(app,body)
        latest=current(app,key,kind,latest_args)
        if kind=="reply" and manual_hold(app,key,latest_args,platform):
            raise RequestError("这条评论已转人工或标记无需回复，不再提交。")
        if latest_key!=key or (latest_args!={k:v for k,v in args.items() if k!="text"}) or latest["revision"]!=saved["revision"] or latest["state"] or latest["knowledge_stale"] or latest.get("context_stale") or latest["text"]!=saved["text"]:
            raise RequestError("来源、账号或草稿已变化，请重新确认。")
        def reference_check():
            entry=current(app,key,kind,args)
            return entry["revision"]==saved["revision"] and not entry["knowledge_stale"] and not entry["context_stale"]
        return live.execute(app.work,alias=body["device"],config=opts["config"],snapshot=snap,
                            expected_binding=identity,permit=grant,reserved_id=rid,
                            reference_check=reference_check if saved["knowledge_refs"] or saved.get("ai_binding") else None)
    app._enqueue(rid,body["device"],callback,original)
    return {"run_id":rid,"key":key}


def status(app,body):
    alias,rid=body.get("device"),body.get("id")
    app.access.binding(alias)
    with open_store(app.work) as store:
        row=store.db.execute("SELECT status,snapshot FROM runs WHERE run_id=?",(rid,)).fetchone()
        if row:
            run_state,raw=row
            snap=json.loads(raw)
            if (snap.get("mode")!="adb" or snap.get("device")!=alias or
                    snap["flow"]["name"]!=FLOW or "permit_digest" not in snap):
                raise RequestError("该任务不属于平台互动。")
            s=store.db.execute("SELECT status FROM steps WHERE run_id=? AND step_id='submit'",(rid,)).fetchone()
            return {"status":run_state,"send_state":s[0] if s else "not_submitted"}
    with app.lock:
        if app.busy.get(alias,{}).get("run_id")==rid:
            return {"status":"running"}
        if rid in app.failures:
            # No durable run or send step exists. A known launch failure is
            # not an uncertain external submission; keep the original draft.
            return {"status":"failed","send_state":"not_submitted","reason":app.failures[rid]}
    raise RequestError("未找到这次互动。")
