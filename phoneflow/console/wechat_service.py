"""Single-switch customer service, backed by the existing bounded scheduler."""
import json
from ..assistant import model,wechat_watch
from ..assistant.scheduler import Scheduler,database
from ..adapters import wechat_inbox as wx
from .catalog import RequestError
from .device_unlock import DeviceUnlocks
from . import plans

POLICY="只回复已授权联系人本轮已核实的消息，遵循该手机统一人设、共用回复规则与业务资料。普通聊天自然接续，可确认的业务事实据实回复；历史断裂时优先回答最新可确认内容；需要更多信息则自然澄清。不声称读取未知媒体，不做未确认承诺；未知提交、交易授权或超出范围的请求不自动发送。"
LIMITS={"interval_minutes":1,"days":1,"max_runs":100,"max_items":5,"max_calls":10,"seconds":240}

def binding(app,alias):
    config=app.access.binding(alias,read_only=True)["config"]
    settings,_,_,device,account,names=wechat_watch.binding(app.work,config,alias)
    if not settings["_binding"]["stable"]:raise RequestError("手机身份暂不可确认")
    names=wx.service_scope(app.work,device,account,settings.get("apps",{}).get("wechat",{}))
    return config,device,account,list(names),list(names)

def plans_for(app,alias,device,account):
    sch=Scheduler(app.work)
    with database(app.work) as db:
        rows=[(r["id"],bool(r["enabled"]),r["state"],json.loads(r["spec"]))
              for r in db.execute("SELECT id,enabled,state,spec FROM plans ORDER BY rowid DESC")]
    same=[r for r in rows if r[3].get("kind")=="wechat" and r[3].get("device")==alias]
    managed=[r for r in same if r[3].get("customer_service")]
    exact=[r for r in managed if r[3].get("identity")==device and r[3].get("account")==account]
    foreign=any(r[1] and (not r[3].get("customer_service") or r not in exact) for r in same)
    # A unified plan owns the original settings even while between scans.
    from ..assistant.mobile_agent import conflicting
    for r in rows:
        if r[1] and r[3].get("kind")=="mobile_agent":
            if conflicting(app.work,{"kind":"wechat","device":alias,"config":str(app.access.binding(alias,read_only=True)["config"])},r[3]):foreign=True
    return sch,managed,exact,foreign

def view(app,alias):
    try:config,device,account,names,allowed=binding(app,alias)
    except Exception:
        if not isinstance(alias,str) or alias not in app.devices:raise RequestError("请选择手机")
        sch=Scheduler(app.work)
        with database(app.work) as db:
            enabled=any(bool(r["enabled"]) for r in db.execute("SELECT spec,enabled FROM plans")
                        if (sp:=json.loads(r["spec"])).get("customer_service") and sp.get("device")==alias)
        return {"device":alias,"enabled":enabled,"draining":False,"can_start":False,
                "issue":"原手机或微信账号配置暂不可确认；可以关闭客服。","contacts":[],"allowed":[],"model":{},
                "plan":None,"events":[],"limit":{"sends":20,"runs":LIMITS["max_runs"],"interval_minutes":1}}
    sch,managed,exact,foreign=plans_for(app,alias,device,account)
    row=next((r for r in exact if r[1]),exact[0] if exact else None)
    p=sch.get(row[0]) if row else None
    service_enabled=any(r[1] for r in managed)
    status=model.status(app.work)
    issue=None
    if foreign:issue="本机有其他客服计划或原设备设置已改变，请先停止旧计划。"
    elif not names or len(names)>10:issue="请先新增授权好友。"
    elif not status["ready"] or not status.get("allow_private"):issue="请在 AI 设置配置模型，并允许读取已授权微信会话。"
    events=[];draining=False;unified=False
    with database(app.work) as db:
        ids=[r[0] for r in exact]
        for r in db.execute("SELECT id,spec,enabled FROM plans"):
            sp=json.loads(r["spec"])
            wx_bound=sp.get("bound",{}).get("wechat",{})
            if (sp.get("service_plan") and sp.get("device")==alias and wx_bound.get("identity")==device
                    and wx_bound.get("account")==account):
                ids.append(r["id"]);unified|=bool(r["enabled"])
        if ids:
            for r in db.execute("""SELECT e.plan,e.target,e.revision,e.kind,e.content,e.recorded,g.status
                FROM wechat_service_events e LEFT JOIN send_grants g ON e.grant_id=g.id
                WHERE e.plan IN ("""+",".join("?" for _ in ids)+") ORDER BY e.recorded DESC,e.rowid DESC LIMIT 100",ids):
                if r["target"] not in names:continue
                events.append({"session":r["plan"],"target":r["target"],"revision":r["revision"],"kind":r["kind"],
                  "content":json.loads(r["content"]) if r["kind"]=="read" else r["content"],
                  "time":r["recorded"],"status":r["status"] or "read"})
        # A cancelled plan may still be finishing its in-flight native operation.
        for m in managed:
            if db.execute("SELECT 1 FROM occurrences WHERE plan=? AND status='running' AND lease>?",(m[0],sch.clock())).fetchone():
                draining=True;break
    owner_state="clear"
    if service_enabled:
        from ..device.human_priority import current_state
        from .. import live
        try:owner_state=current_state(live.binding(config,alias)[0]["_lock_key"])
        except Exception:pass
    return {"device":alias,"enabled":service_enabled,"draining":draining,"owner_state":owner_state,"foreign":foreign,"unified":unified,"can_start":not issue and not service_enabled and not draining,
            "unlock":app.access.device_unlocks.view(app.access,alias) if isinstance(getattr(app.access,"device_unlocks",None),DeviceUnlocks) else None,
            "issue":issue,"contacts":names,"allowed":allowed,"model":{k:status.get(k) for k in ("ready","provider","model","allow_private")},
            "plan":({k:p[k] for k in ("state","next","runs","sent_attempts","send_status","last","recent","end","max_runs")} if p else None),
            "events":events,"limit":{"sends":20,"runs":LIMITS["max_runs"],"interval_minutes":1}}

def change(app,body):
    if not isinstance(body,dict) or not isinstance(body.get("device"),str):raise RequestError("请选择手机")
    alias=body["device"];op=body.get("op")
    if op not in ("enable","scope","scope-add","scope-remove"):raise RequestError("未知客服操作")
    with app.lock:
        # The user must always be able to stop a managed plan even after the
        # underlying phone profile changed or the original device disappeared.
        if op=="enable" and set(body)=={"op","device","enabled"} and body["enabled"] is False:
            if alias not in app.devices:raise RequestError("请选择手机")
            sch=Scheduler(app.work)
            for plan in sch.list():
                if plan["kind"]=="wechat" and plan["device"]==alias and plan["enabled"] and sch.spec(plan["id"]).get("customer_service"):
                    sch.cancel(plan["id"])
                    if hasattr(app,"session_unlocks"):app.session_unlocks.revoke(plan["id"])
            return view(app,alias)
        config,device,account,names,allowed=binding(app,alias)
        sch,managed,exact,foreign=plans_for(app,alias,device,account)
        if op in ("scope","scope-add","scope-remove"):
            if any(r[1] for r in managed) or foreign or view(app,alias)["draining"]:raise RequestError("请先关闭客服")
            if op=="scope": # compatibility for earlier local clients, not shown in UI
                chosen=body.get("names")
                if set(body)!={"op","device","names"} or not isinstance(chosen,list) or len(chosen)>10 or any(not wx.valid_service_name(n) for n in chosen):
                    raise RequestError("请输入最多10个准确的微信姓名")
            else:
                name=body.get("name")
                if set(body)!={"op","device","name"} or not wx.valid_service_name(name):raise RequestError("请输入准确的微信姓名")
                if op=="scope-add":
                    if name in names:return view(app,alias)
                    if len(names)>=10:raise RequestError("最多授权10位好友")
                    chosen=[*names,name]
                else:
                    if name not in names:return view(app,alias)
                    chosen=[n for n in names if n!=name]
            wx.save_service_scope(app.work,device,account,chosen)
        elif set(body)!={"op","device","enabled"} or type(body["enabled"]) is not bool:raise RequestError("请明确开启或关闭客服")
        elif any(r[1] for r in exact):
            pass # duplicate click has no effect
        else:
            state=view(app,alias)
            if not state["can_start"]:raise RequestError(state["issue"] or "原任务正在停止，请等待")
            if app.access.status(alias) not in {"ready","locked","sleeping","call"}:
                raise RequestError("手机未连接，请先连接原手机")
            # Old paused switch-managed plans are never silently reactivated.
            for r in exact:
                if r[2] not in {"completed","expired","cancelled"}:sch.cancel(r[0])
            spec,resource=wechat_watch.make_spec(app.work,config,alias,None,{"mode":"dynamic","targets":names,"policy":POLICY,"max_sends":20},customer_service=True,agent_mode=True)
            spec.update(customer_service=True,wake_on_due=True,name="微信 AI 客服")
            created=sch.create_spec(spec,resource,LIMITS)
            try:
                sch.enable(created["id"],True,authorized=True,configuration=model.load_settings(app.work))
                plans.launch_worker(app)
            except Exception:
                sch.cancel(created["id"]);raise
        return view(app,alias)
