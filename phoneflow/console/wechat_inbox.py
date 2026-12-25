"""Local console endpoints for the independent WeChat inbox."""
from uuid import uuid4
from contextlib import contextmanager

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
    if (body.get("confirm") is not True or not current or wechat_inbox.manual_state(current.get("handling_state")) or current["revision"]!=revision or
            current["draft_stale"] or current["refresh_required"] or current["draft"]!=text or not isinstance(text,str) or not text.strip()):
        raise RequestError("请先核对当前原话、保存草稿，并确认发送。")
    if current.get("knowledge_refs"):
        from ..assistant import knowledge,reply_context
        cfg=reply_context.for_alias(app,alias)
        if cfg["knowledge_scope"] is None or not knowledge.references_valid(app.work,current["knowledge_refs"],audience="private",scope=cfg["knowledge_scope"]):raise RequestError("业务资料范围或版本已变化，请重新拟稿。")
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


def target(app, alias, *, read_only=False):
    from ..runtime import DeviceMismatch
    try:
        opts = app.access.binding(alias,read_only=read_only)
        local, _, _ = live.binding(opts["config"], alias)
        binding = local["_binding"]
        settings = local.get("apps", {}).get("wechat", {})
        if not binding["stable"]:
            raise ValueError
        return opts, binding, wechat_inbox.identity(binding, settings), settings.get("profile", "main")
    except DeviceMismatch:
        raise RequestError("原手机或账号配置已变化，请重新打开控制台。") from None
    except (OSError, ValueError, live.DeviceNotConfigured):
        raise RequestError("请先绑定这台手机和微信，再扫描未读。") from None


def inbox(app, alias):
    _, _, device, account = target(app, alias,read_only=True)
    names = wechat_inbox.scope(app.work, device, account)
    items=wechat_inbox.pending(app.work,device,account,names)
    return {"account":account,"names":names,"items":[{**i,"context_available":bool(
        wechat_inbox.get_context(app.work,device,account,i["name"]))} for i in items],
        "handled":[{**i,"revision":(wechat_inbox.get_context(app.work,device,account,i["name"]) or {}).get("revision")}
                   for i in wechat_inbox.pending(app.work,device,account,names,handled=True)]}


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
    if any(i["state"]=="no_reply" for i in wechat_inbox.pending(app.work,device,account,{name},handled=True)):
        raise RequestError("此会话已标记无需回复，请在已处理列表恢复待办。")
    items=wechat_inbox.pending(app.work,device,account,{name})
    if any(i["state"]=="handoff" for i in items):
        raise RequestError("此会话已转人工，请点击恢复待办。")
    if not items:
        wechat_inbox.mark(app.work,device,account,{name:(None,"manual")})
    return inbox(app,body.get("device"))


def disposition(app,body):
    alias=body.get("device");device,account,name=selected(app,body)
    opts,binding,_,_=target(app,alias)
    settings,_,_=live.binding(opts["config"],alias)
    operation=body.get("operation");revision=body.get("revision");state=body.get("expected_state");seen=body.get("expected_seen")
    if (not isinstance(operation,str) or operation not in {"handoff","no_reply","reopen"} or not isinstance(state,str)
            or (revision is None and (operation=="no_reply" or not isinstance(seen,str)))
            or (revision is not None and not isinstance(revision,str))):
        raise RequestError("请选择当前会话的处理方式。")
    with app.lock:
        if alias in app.busy:raise RequestError("手机任务正在执行，请先完成或停止任务。")
        if settings["_binding"]!=binding:raise RequestError("设备绑定已变化。")
        lease=live.Foreground(settings["_lock_key"])
        if not lease.try_acquire():raise RequestError("手机任务正在执行，请稍后再试。")
        try:
            if revision is not None and submission(app,device,account,name,revision):
                raise RequestError("该回复已提交或结果不确定，请勿改变其处理状态。")
            try:wechat_inbox.disposition(app.work,device,account,name,revision,state,operation,seen)
            except (ValueError,LookupError):raise RequestError("会话内容或处理状态已变化，请刷新并核对新消息。") from None
        finally:lease.release()
    return inbox(app,alias)


def context(app, body):
    device,account,name=selected(app,body)
    from ..assistant import records
    data=wechat_inbox.get_context(app.work,device,account,name)
    if data:
        data["send_state"]=submission(app,device,account,name,data["revision"])
        from ..assistant.wechat_media import image_index,attachment_index,media_choices
        options=app.access.binding(body.get("device"))
        settings,_,_=live.binding(options["config"],body.get("device"))
        visual=(settings.get("apps",{}).get("wechat",{}).get("search_mode")=="windows_ocr"
                and not wechat_inbox.manual_state(data.get("handling_state")))
        data["image_preview_available"]=visual and image_index(data) is not None
        data["voice_preview_available"]=visual and attachment_index(data,"voice") is not None
        data["file_preview_available"]=visual and attachment_index(data,"file") is not None
        data["media_choices"]=media_choices(data) if visual else []
    from .one_shot import model_view
    from ..assistant import reply_context
    return {"context":data,**reply_context.display(app,body.get("device")),"draft_model":model_view(app.work)}


@contextmanager
def media_target(app, alias, expected, ident, wx, timeout):
    """Reuse normal lock preparation only when required, never prepare twice."""
    from ..device import screen
    from .access import AccessError,MANUAL
    for attempt in range(2):
        with app.access.target(alias,writing=True,timeout=timeout) as (phone,binding):
            if binding!=expected or wechat_inbox.identity(binding,wx)!=ident:
                raise RequestError("手机或微信绑定已变化。")
            if screen.read_screen(phone).status=="ready":
                yield phone
                return
        if attempt==0:
            # Access.ready obtains its own lease; release the preview lease first.
            app.access.ready(alias,expected)
    raise AccessError("manual",MANUAL)


def capture_thumbnail(app,body,ident,account,name,current):
    """Explicit one-shot preview; leave all model waiting outside the phone lease."""
    from types import SimpleNamespace
    from ..assistant import wechat_media
    from ..device import screen
    from ..device.android import LayoutUnavailable
    from ..device.commands import BudgetExpired,CommandTimeout
    from ..adapters import wechat
    alias=body.get("device")
    options,expected,device,expected_account=target(app,alias)
    if (device,expected_account)!=(ident,account):raise RequestError("会话绑定已变化。")
    settings,_,_=live.binding(options["config"],alias)
    wx=settings.get("apps",{}).get("wechat",{})
    if wx.get("search_mode")!="windows_ocr":raise RequestError("当前微信适配方式尚不支持读取图片缩略预览。")
    try:
        with media_target(app,alias,expected,ident,wx,60) as phone:
            launch=wechat.registry(phone,wx)["wechat.open"].execute
            try:
                return wechat_media.capture(phone,SimpleNamespace(control=phone.control),launch,account,name,wx,current,selected=body.get("media_index"))
            except (LayoutUnavailable,ImportError,ValueError,TimeoutError):
                raise RequestError("当前单张图片无法可靠定位或会话已变化，请重新读取会话；未上传图片。") from None
            except (BudgetExpired,CommandTimeout):
                raise RequestError("图片预览读取超时，原会话和草稿未修改；未上传图片。") from None
    except RequestError:
        raise
    except (LayoutUnavailable,ImportError,ValueError,TimeoutError):
        raise RequestError("没有可靠定位当前的单张图片，或会话已经变化。请重新读取会话；没有上传其他图片。") from None


def capture_attachment(app,body,ident,account,name,current,kind):
    """One exact selected media attachment; release foreground before AI."""
    from types import SimpleNamespace
    from ..assistant import wechat_document,wechat_voice
    from ..device import screen
    from ..device.android import LayoutUnavailable
    from ..device.commands import BudgetExpired,CommandTimeout
    from ..adapters import wechat
    if kind not in {"voice","file"}:raise RequestError("请指定本轮语音或文件。")
    alias=body.get("device");options,expected,device,expected_account=target(app,alias)
    if (device,expected_account)!=(ident,account):raise RequestError("会话绑定已变化。")
    settings,_,_=live.binding(options["config"],alias);wx=settings.get("apps",{}).get("wechat",{})
    if wx.get("search_mode")!="windows_ocr":raise RequestError("当前微信适配方式暂不支持原生媒体预览。")
    reader=wechat_document if kind=="file" else wechat_voice
    with media_target(app,alias,expected,ident,wx,90 if kind=="file" else 55) as phone:
        launch=wechat.registry(phone,wx)["wechat.open"].execute
        try:return reader.capture(phone,SimpleNamespace(control=phone.control),launch,account,name,wx,current,selected=body.get("media_index"))
        except (LayoutUnavailable,ImportError,ValueError,TimeoutError,IndexError):
            raise RequestError("未能可靠识别指定附件、原生预览或当前会话变化。未上传未确认内容。") from None
        except (BudgetExpired,CommandTimeout):
            raise RequestError("本轮附件预览读取超时，原草稿未修改。") from None


def draft(app, body):
    device,account,name=selected(app,body)
    revision,text=body.get("revision"),body.get("text")
    if not isinstance(revision,str) or not isinstance(text,str) or len(text)>4000:
        raise RequestError("请填写本次回复草稿。")
    if submission(app,device,account,name,revision):
        raise RequestError("该回复已提交或提交结果不确定，不能覆盖原草稿。")
    try:
        from ..assistant import reply_context
        ai_binding=body.get("ai_binding")
        if ai_binding is None and body.get("knowledge_refs"):ai_binding=reply_context.token(reply_context.for_alias(app,body.get("device")))
        if ai_binding is not None and not reply_context.validate_for_alias(app,body.get("device"),ai_binding):raise LookupError("手机 AI 设置已变化")
        wechat_inbox.save_draft(app.work,device,account,name,revision,text,body.get("knowledge_refs"),body.get("expected_draft"),ai_binding=ai_binding)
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
        items=wechat_inbox.pending(app.work,device,account,{name})
        if not items or wechat_inbox.manual_state(items[0]["state"]):
            raise RequestError("该会话没有可读取的待办，请先恢复处理。")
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
