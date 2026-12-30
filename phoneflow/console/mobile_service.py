"""One explicit, bounded cross-platform service switch per configured phone."""
import json
from pathlib import Path
from ..assistant import mobile_agent,model
from ..assistant.scheduler import Scheduler,database
from .. import live
from .catalog import RequestError
from . import plans,wechat_service

PLATFORMS=("wechat","douyin","xhs")
LABELS={"wechat":"微信","douyin":"抖音","xhs":"小红书"}

def alias_check(app,alias):
    if not isinstance(alias,str) or alias not in app.devices:raise RequestError("请选择手机")

def rows(sch,alias,bound=None):
    """Legacy, current and draining plans on the original physical phone."""
    result=[]
    with database(sch.work) as db:
        for r in db.execute("SELECT id,enabled,state,spec FROM plans ORDER BY rowid DESC"):
            spec=json.loads(r["spec"])
            if spec.get("kind") not in {"wechat","mobile_agent"}:continue
            same=spec.get("device")==alias
            if bound is not None:
                if spec.get("kind")=="mobile_agent":same|=spec.get("bound",{}).get("physical_key")==bound
                else:
                    try:same|=live.binding(Path(spec["config"]),spec["device"])[0]["_lock_key"]==bound
                    except Exception:pass
            if not same:continue
            draining=bool(db.execute("SELECT 1 FROM occurrences WHERE plan=? AND status='running' AND lease>?",
                                     (r["id"],sch.clock())).fetchone())
            result.append((r["id"],bool(r["enabled"]),r["state"],spec,draining))
    return result

def view(app,alias):
    alias_check(app,alias);sch=Scheduler(app.work)
    settings=None;config=None;key=None
    try:
        config=app.access.binding(alias,read_only=True)["config"]
        settings=live.binding(config,alias)[0]
        if settings["_binding"]["stable"]:key=settings["_lock_key"]
    except Exception:pass
    found=rows(sch,alias,key)
    owned=[r for r in found if r[3].get("service_plan") and r[3].get("device")==alias]
    current=next((r for r in owned if r[1] or r[4]),owned[0] if owned else None)
    running=bool(current and current[1]);draining=bool(current and current[4])
    foreign=any((r[1] or r[4]) and r not in owned for r in found)
    permission=model.status(app.work)
    options=[]
    for platform in PLATFORMS:
        count=0
        if key:
            try:count=len(mobile_agent.snapshot(app.work,config,alias,[platform])["contacts"][platform])
            except Exception:pass
        permitted=permission.get("ready") is True and (permission.get("allow_private") is True if platform=="wechat" or permission.get("provider")=="harness"
                                                        else permission.get("allow_social_private") is True)
        options.append({"platform":platform,"label":LABELS[platform],"count":count,"available":bool(count and permitted),
                        "issue":None if count and permitted else "尚未授权好友" if not count else "需要授权模型"})
    status=sch.get(current[0]) if current else None
    owner="clear"
    if running and key:
        from ..device.human_priority import current_state
        owner=current_state(key)
    issue="原手机身份暂不可确认" if not key else "本机已有其他客服计划，请先关闭旧计划" if foreign else None
    return {"device":alias,"enabled":running,"draining":draining,"owner_state":owner,"foreign":foreign,
            "platforms":options,"selected":current[3]["platforms"] if current else [],"issue":issue,
            "can_start":not issue and not running and not draining and any(p["available"] for p in options),
            "plan":({k:status[k] for k in ("state","next","runs","last","sent_attempts","send_status")} if status else None)}

def change(app,body):
    if not isinstance(body,dict):raise RequestError("请选择手机")
    alias=body.get("device");alias_check(app,alias)
    if type(body.get("enabled")) is not bool:raise RequestError("请明确开启或关闭 AI 托管")
    enabled=body["enabled"]
    with app.lock:
        sch=Scheduler(app.work)
        # Stop remains available even if the previously bound phone disappeared.
        if not enabled:
            if set(body)!={"device","enabled"}:raise RequestError("无效的关闭操作")
            for r in rows(sch,alias):
                if r[1] and r[3].get("service_plan") and r[3].get("device")==alias:sch.cancel(r[0])
            return view(app,alias)
        if set(body)!={"device","enabled","platforms"}:raise RequestError("请选择托管平台")
        platforms=body["platforms"]
        if (not isinstance(platforms,list) or not platforms or any(not isinstance(p,str) or p not in PLATFORMS for p in platforms)
                or len(set(platforms))!=len(platforms)):raise RequestError("请选择托管平台")
        state=view(app,alias)
        if state["enabled"]:
            if state["selected"]==platforms:return state
            raise RequestError("请先关闭 AI 托管再更换平台")
        if not state["can_start"]:raise RequestError(state["issue"] or "请确认手机、授权好友和模型")
        if not set(platforms)<={p["platform"] for p in state["platforms"] if p["available"]}:raise RequestError("请选择已配置的平台")
        if app.access.status(alias) not in {"ready","locked","sleeping","call"}:raise RequestError("手机未连接，请先连接原手机")
        config=app.access.binding(alias)["config"]
        bound=mobile_agent.snapshot(app.work,config,alias,platforms)
        targets=[mobile_agent.target_key(p,row[0],row[1]) for p,items in bound["contacts"].items() for row in items]
        spec,resource=mobile_agent.make_spec(app.work,config,alias,platforms,
             {"targets":targets,"policy":wechat_service.POLICY,"max_sends":20})
        # Use the scope from the same frozen task and reject a concurrent configuration change.
        if spec["bound"]!=bound:raise RequestError("授权范围已变化，请重新开启")
        spec["service_plan"]=True;spec["name"]="手机 AI 托管"
        configured=model.load_settings(app.work)
        if bound.get("hid_profile") and configured.provider=="harness" and all(p in mobile_agent.SOCIAL for p in platforms):
            # The existing switch authorizes the frozen contact set and text
            # policy only. It never opts a user into inbox-wide or media replies.
            from ..assistant.codex_session import local
            local(app.work,configured,platforms[0],lambda:True)
            spec["service_decider"]="codex_session"
        for r in rows(sch,alias,bound["physical_key"]):
            if r[3].get("service_plan") and r[3].get("device")==alias and r[2] not in {"completed","expired","cancelled"}:
                if r[1] or r[4]:raise RequestError("原任务尚未停止")
                sch.cancel(r[0])
        created=sch.create_spec(spec,resource,wechat_service.LIMITS)
        try:
            sch.enable(created["id"],True,authorized=True,configuration=configured)
            plans.launch_worker(app)
        except Exception:
            sch.cancel(created["id"]);raise
    return view(app,alias)
