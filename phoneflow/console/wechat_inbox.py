"""Local console endpoints for the independent WeChat inbox."""
from uuid import uuid4

from .. import entry, live
from ..adapters import wechat_inbox
from ..storage import open_store
from .catalog import RequestError

WORKFLOW = "wechat_inbox_scan"
CONTEXT = "wechat_inbox_context"

SEND = "wechat_inbox_send"


def request_id(device,account,name,revision):
    from uuid import NAMESPACE_URL,uuid5
    return str(uuid5(NAMESPACE_URL,"phoneflow/wechat/"+device+"/"+account+"/"+name+"/"+revision))


def submission(app,device,account,name,revision):
    request=request_id(device,account,name,revision)
    with open_store(app.work) as store:
        red=store.db.execute("""SELECT s.status FROM dispatches d LEFT JOIN steps s
            ON d.run_id=s.run_id AND s.action='wechat.inbox_send'
            WHERE d.mode='adb' AND d.request_id=?""",(request,)).fetchone()
    return (red[0] if red and red[0] in {"submitted","unknown"} else "unknown") if red else None


def send(app,body):
    from .. import ownership
    from ..publishing import Permit
    alias=body.get("device")
    opts,binding,device,account=target(app,alias)
    _,_,name=selected(app,body)
    revision,text=body.get("revision"),body.get("text")
    current=wechat_inbox.get_context(app.work,device,account,name)
    if (body.get("confirm") is not True or not current or current["revision"]!=revision or
            current["draft_stale"] or current["refresh_required"] or current["draft"]!=text or not isinstance(text,str) or not text.strip()):
        raise RequestError("请先核对当前原话、保存草稿，并确认发送。")
    if submission(app,device,account,name,revision):
        raise RequestError("这份回复已经提交或结果不确定，不能重复发送。")
    request=request_id(device,account,name,revision)
    scope=ownership.enroll(app.work,binding)
    grant=Permit(request,"wechat.inbox_send",{"account":account,"target":name,
                 "revision":revision,"text":text},scope=scope)
    rid=uuid4().hex
    frozen={"wechat_inbox_identity":device,"flow":{"name":SEND,"version":1,"steps":[
        {"id":"submit","action":"wechat.inbox_send","args":{k:"$permit."+k for k in grant.args}}]}}
    def callback(identity):
        if identity!=binding:
            raise RequestError("手机绑定已变更，请重新选择。")
        result=live.execute(app.work,alias=alias,config=opts["config"],snapshot=frozen,
                            expected_binding=identity,permit=grant,reserved_id=rid)
        state=submission(app,device,account,name,revision)
        if state:
            wechat_inbox.finish(app.work,device,account,name,revision,state)
        return result
    return app._enqueue(rid,alias,callback)


def target(app, alias):
    opts = app.access.binding(alias)
    try:
        local, _, _ = live.binding(opts["config"], alias)
        binding = local["_binding"]
        settings = local.get("apps", {}).get("wechat", {})
        if not binding["stable"]:
            raise ValueError
        return opts, binding, wechat_inbox.identity(binding, settings), settings.get("profile", "main")
    except (OSError, ValueError, live.DeviceNotConfigured):
        raise RequestError("请先绑定这台手机和微信，再扫描未读。") from None


def inbox(app, alias):
    _, _, device, account = target(app, alias)
    names = wechat_inbox.scope(app.work, device, account)
    items=wechat_inbox.pending(app.work,device,account,names)
    return {"account":account,"names":names,"items":[{**i,"context_available":bool(
        wechat_inbox.get_context(app.work,device,account,i["name"]))} for i in items],
        "handled":wechat_inbox.pending(app.work,device,account,names,handled=True)}


def save(app, body):
    _, _, device, account = target(app, body.get("device"))
    names = body.get("names")
    if (not isinstance(names, list) or len(names) > 50 or any(
            not isinstance(n, str) or not n.strip() or len(n.strip()) > 100 for n in names)):
        raise RequestError("请每行填一个微信会话全名，最多 50 个。")
    wechat_inbox.save_scope(app.work, device, account, sorted({n.strip() for n in names}))
    return inbox(app, body.get("device"))


def selected(app, body):
    _,_,device,account=target(app,body.get("device"))
    name=body.get("name")
    if not isinstance(name,str) or name not in wechat_inbox.scope(app.work,device,account):
        raise RequestError("请先选定客服会话。")
    return device,account,name


def manual(app,body):
    device,account,name=selected(app,body)
    if not wechat_inbox.pending(app.work,device,account,{name}):
        wechat_inbox.mark(app.work,device,account,{name:(None,"manual")})
    return inbox(app,body.get("device"))


def context(app, body):
    device,account,name=selected(app,body)
    from ..assistant import records
    data=wechat_inbox.get_context(app.work,device,account,name)
    if data:
        data["send_state"]=submission(app,device,account,name,data["revision"])
    from .one_shot import model_view
    return {"context":data,"profiles":records.preferences(app.work,"profiles",{}),"draft_model":model_view(app.work)}


def draft(app, body):
    device,account,name=selected(app,body)
    revision,text=body.get("revision"),body.get("text")
    if not isinstance(revision,str) or not isinstance(text,str) or len(text)>4000:
        raise RequestError("请填写本次回复草稿。")
    try:
        wechat_inbox.save_draft(app.work,device,account,name,revision,text,body.get("knowledge_refs"),body.get("expected_draft"))
    except LookupError:
        raise RequestError("会话或引用资料已更新，请重新查看并拟稿。") from None
    return context(app,body)


def start(app, body, *, read=False):
    alias = body.get("device")
    opts, original, device, account = target(app, alias)
    if not wechat_inbox.scope(app.work, device, account):
        raise RequestError("请先保存要扫描的微信会话。")
    rid = uuid4().hex
    args={"account":account}
    if read:
        _,_,name=selected(app,body)
        if not wechat_inbox.pending(app.work,device,account,{name}):
            raise RequestError("该会话没有待回复记录。")
        args["target"]=name
    frozen = {"wechat_inbox_identity": device, "flow": {"version": 1, "name": CONTEXT if read else WORKFLOW, "params": {}, "steps": [
        {"id": "unread", "action": "wechat.inbox_context" if read else "wechat.inbox_scan", "args": args}]}}
    def callback(binding):
        if binding != original:
            raise RequestError("手机绑定已变更，请重新选择。")
        return entry.launch(app.work, reserved_id=rid, expected_binding=binding, frozen=frozen, **opts)
    return app._enqueue(rid, alias, callback)


def status(app, alias, run_id):
    _, _, device, _ = target(app, alias)
    with open_store(app.work) as store:
        match = store.db.execute("SELECT status,snapshot FROM runs WHERE run_id=?", (run_id,)).fetchone()
        if match:
            import json
            state, raw = match
            saved = json.loads(raw)
            if (saved.get("device") != alias or saved.get("mode") != "adb" or
                    saved["flow"]["name"] not in {WORKFLOW,CONTEXT,SEND} or saved.get("wechat_inbox_identity") != device):
                raise RequestError("该任务不属于当前微信。")
            if saved["flow"]["name"]==SEND:
                sent=store.db.execute("SELECT status FROM steps WHERE run_id=? AND action='wechat.inbox_send'",(run_id,)).fetchone()
                return {"status":state,"send":True,"send_state":sent[0] if sent else "not_submitted"}
            result = store.db.execute("SELECT output FROM steps WHERE run_id=? AND action IN ('wechat.inbox_scan','wechat.inbox_context') "
                                      "AND status='completed'", (run_id,)).fetchone()
            return {"status": state,"context_read":saved["flow"]["name"]==CONTEXT,
                    **(json.loads(result[0]) if result and result[0] else {})}
    with app.lock:
        if app.busy.get(alias, {}).get("run_id") == run_id:
            return {"status": "running"}
        if run_id in app.failures:
            raise RequestError(app.failures[run_id])
    raise RequestError("未找到这次扫描。")
