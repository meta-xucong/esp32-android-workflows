"""An explicit, one-shot draft using the configured model; no scheduler or phone actions."""
import time
from ..assistant import model,records,wechat_reply,knowledge
from .catalog import RequestError


def model_view(work):
    status=model.status(work)
    return {"ready":status["ready"],"provider":status.get("provider"),"model":status.get("model"),
            "allow_private":status.get("allow_private",False)}


def profile(work):
    return {k:v for k,v in next((p for p in records.preferences(work,"profiles",{})["profiles"]
                                if p.get("default")),{}).items() if k not in {"memory","revision"}}


def generate(app,body,*,private=False):
    if body.get("confirmed") is not True:raise RequestError("请确认只让当前模型生成一条本机草稿。")
    scope=body.get("knowledge_scope")
    if scope is not None and (not private or not isinstance(scope,str) or not scope.strip() or len(scope)>80):
        raise RequestError("请选择有效的业务资料范围。")
    if private:
        from . import wechat_inbox as wx
        from ..adapters import wechat_inbox as store
        ident,account,name=wx.selected(app,body)
        before=store.get_context(app.work,ident,account,name)
        if (not before or before["refresh_required"] or before["revision"]!=body.get("revision")
            or before["draft"]!=body.get("expected_draft") or wx.submission(app,ident,account,name,before["revision"])):
            raise RequestError("请重新读取并核对当前会话。")
        request,_=wechat_reply.build_request(before,profile(app.work))
        def unchanged():
            try:
                current=store.get_context(app.work,ident,account,name)
                return (wx.selected(app,body)==(ident,account,name) and current and not current["refresh_required"]
                        and current["revision"]==before["revision"] and current["draft"]==before["draft"]
                        and not wx.submission(app,ident,account,name,before["revision"]))
            except (ValueError,LookupError,RequestError):return False
        phase="wechat"
    else:
        from . import public_interaction as pub
        _,_,_,key,_,kind,args=pub.source(app,body)
        if kind not in {"comment","reply"}:raise RequestError("此操作不需要文字草稿。")
        before=pub.current(app,key,kind)
        if before["state"] in {"unknown","submitted"} or before["revision"]!=body.get("revision"):
            raise RequestError("原草稿已变化或已经提交，请重新查看。")
        item={"number":1,"work":{"title":args["target"]["title"],"author":args["target"]["author_name"]}}
        from .. import archive
        from ..assistant import discussion
        data=archive.snapshot(app.work,body["source_run"])["data"]
        post=next(p for p in data["items"] if p.get("platform")==body["platform"] and p.get("ref")==body["ref"])
        excerpt=post.get("description") or post.get("text")
        if isinstance(excerpt,str) and excerpt.strip():item["work"]["excerpt"]=excerpt.strip()[:360]
        if kind=="reply":
            item["original_comment"]={k:v for k,v in args["comment_ref"].items() if k in {"text","commenter_name","depth"}}
            parents=discussion.index(data["rows"])
            row=parents.get((body["platform"],body["ref"],body["comment_id"]))
            item["discussion"]=discussion.context(row,parents) if row else {"context_issue":"ambiguous"}
        request={"phase":"draft","private":False,"goal":"仅为指定公开作品拟一条简短单行评论" if kind=="comment" else
                 "仅回应指定原评论，作品标题是背景；没有依据不猜测前文或产品事实。拟一条简短单行回复。",
                 "settings":{**profile(app.work),"shared_reply_style":records.SHARED_REPLY_STYLE},"items":[item]}
        def unchanged():
            try:
                _,_,_,latest,_,_,_=pub.source(app,body)
                now=pub.current(app,key,kind)
                return latest==key and now["revision"]==before["revision"] and now["state"]==before["state"]
            except (ValueError,LookupError,RequestError):return False
        phase="draft"
    try:
        config=model.load_settings(app.work)
        if private and not config.allow_private:raise RequestError("请先在模型设置中允许指定微信文字用于拟稿。")
        def active():
            try:return model.load_settings(app.work)==config
            except (ValueError,OSError,model.ModelUnavailable):return False
        if not active() or not unchanged():raise RequestError("原内容或模型配置已经变化，请重新查看。")
        adapter=model.create_provider(app.work,config,active)
        deadline=time.monotonic()+22
        refs=[]
        if private:
            decision,refs=wechat_reply.decide(app.work,request,adapter,deadline,scope,lambda:bool(scope) and time.monotonic()<deadline,lambda _:None,active)
        else:decision=model.validate(adapter.complete(request,deadline),phase,{1})[0]
        if not active() or not unchanged():raise RequestError("等待期间原内容或模型已变化，未覆盖草稿。")
        if "text" not in decision:
            why=next((decision[k] for k in ("question","fact","skip") if k in decision),"缺少可核对的内容")
            return {"text":None,"reason":why}
        text=decision["text"] if private else " ".join(decision["text"].splitlines())
        if not private and len(text)>1000:raise model.ModelInvalid("生成的公开草稿过长")
        if refs and not knowledge.references_valid(app.work,refs):raise RequestError("引用资料已经变化，请重新拟稿。")
        return {"text":text,"reason":None,"knowledge_refs":refs}
    except model.ModelConnectionError as e:raise RequestError(model.CONNECTION_MESSAGES[e.code]) from None
    except model.ModelTimeout:raise RequestError("模型拟稿超时，原有草稿未修改。") from None
    except model.ModelCancelled:raise RequestError("原内容或模型已变化，未修改草稿。") from None
    except (model.ModelUnavailable,model.ModelInvalid):raise RequestError("模型暂不可用或未返回有效草稿，原有草稿未修改。") from None
