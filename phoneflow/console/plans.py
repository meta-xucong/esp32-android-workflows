"""Console configures bounded public assistant and explicitly scoped WeChat plans."""
import os
from types import SimpleNamespace
from ..assistant import records,model,wechat_watch
from .. import live
from ..assistant.scheduler import Scheduler,ScopeChanged
from ..assistant_worker import launch
from .assistant import origins
from .catalog import RequestError
from .access import AccessError
from .session_unlock import valid_pin

def eligible(app):
    allowed=origins(app)
    with records.database(app.work) as db:
        result=[]
        for (ident,) in db.execute("SELECT id FROM jobs WHERE paused=0 AND phase IN ('discover','draft') ORDER BY updated DESC LIMIT 100"):
            r=records.job(db,ident);src=r["source"]
            if r["kind"] in {"post","comment"} and src["mode"]=="adb" and src["origin"] in allowed:
                result.append(records.summary(db,ident))
        return result

def view(app):
    wechat=[]
    for alias,(config,_) in app.devices.items():
        try:
            spec,_=wechat_watch.make_spec(app.work,config,alias,None)
            wechat.append({"alias":alias,"label":getattr(app,"device_labels",{}).get(alias,alias),"count":len(spec["names"])})
        except (OSError,ValueError,KeyError,RuntimeError,live.DeviceNotConfigured):continue
    sch=Scheduler(app.work)
    grants=getattr(app,"session_unlocks",None)
    if grants is not None:grants.prune(sch)
    items=sch.list()
    for p in items:
        if p["kind"]=="public_review":
            from ..assistant.public_plan import progress
            p["progress"]=progress(app.work,p)
        p["device_label"]=getattr(app,"device_labels",{}).get(p.get("device"),p.get("device"))
        p["session_unlock_ready"]=bool(grants is not None and p["enabled"] and grants.authorized(p["id"],p["epoch"]))
    metadata=getattr(app,"device_metadata",{})
    devices=[{"alias":alias,"label":getattr(app,"device_labels",{}).get(alias,alias),
              "esp32_configured":metadata.get(alias,{}).get("esp32_configured") is True}
             for alias in app.devices]
    return {"plans":items,"model":model.status(app.work),"tasks":eligible(app),"wechat":wechat,"devices":devices}

def bound_plan(app,sch,plan):
    spec=sch.spec(plan["id"])
    try:
        settings,_,_=wechat_watch.unchanged(app.work,spec)
    except (ScopeChanged,OSError,ValueError,live.DeviceNotConfigured):
        raise RequestError("客服范围、账号或设备已变化，请重新配置计划") from None
    return settings["_binding"]

def ready_plan(app,sch,plan):
    return app.access.ready(plan["device"],original={"mode":"adb","binding":bound_plan(app,sch,plan)})

def launch_worker(app):
    url=getattr(app,"unlock_broker_url",None)
    return launch(app.work,broker_url=url) if url else launch(app.work)

def probe(app,body):
    if not {"configuration","authorized"}<=set(body)<={"configuration","authorized","api_key","use_environment"} or body.get("authorized") is not True:
        raise RequestError("请确认仅发送一条虚构测试请求。")
    try:
        config=model.settings(body["configuration"])
        if config.credential_revision:raise ValueError("密钥版本由程序管理")
        use_env=body.get("use_environment",False)
        if type(use_env) is not bool or use_env and "api_key" in body:raise ValueError("请选择一种密钥方式")
        if config.provider!="openai" and ("api_key" in body or use_env):raise ValueError("本机助手无需 API Key")
        if "api_key" in body:key=model.valid_key(body["api_key"])
        elif use_env:key=os.environ.get(model.KEY_ENV) or ""
        else:
            try:old=model.load_settings(app.work)
            except (ValueError,OSError,model.ModelUnavailable):old=None
            # Only reuse the saved credential for its exact endpoint.
            key=model.configured_key(app.work,old) if old and old.provider==config.provider=="openai" and old.endpoint==config.endpoint else ""
    except (ValueError,model.ModelUnavailable) as exc:raise RequestError(str(exc)) from None
    return model.probe(config,key=key)

def change(app,body):
    op=body.get("op"); sch=Scheduler(app.work)
    try:
        if op=="model":
            model.save_settings(app.work,body.get("configuration"),api_key=body.get("api_key"),clear_key=body.get("clear_key",False),use_environment=body.get("use_environment",False))
            sch.pause_changed_model()
            if hasattr(app,"session_unlocks"):app.session_unlocks.clear()
        elif op=="create":
            if body.get("task") not in {t["id"] for t in eligible(app)}:
                raise RequestError("只能选择当前已保存的公开助手任务")
            sch.create(body)
        elif op=="create-review":
            from ..assistant.public_plan import create
            from ..device.ble_navigation import LinkError
            if (set(body)-{"op","device","app","goal","keyword","posts","rounds","pages","comments","drafts","interval_minutes","codex"}
                    or type(body.get("codex",False)) is not bool
                    or body.get("app") not in ("xhs","douyin") or body.get("device") not in app.devices):
                raise RequestError("请选择原手机和一个公开平台")
            try:
                create(sch,SimpleNamespace(device=body["device"],app=body["app"],goal=body.get("goal"),codex=body.get("codex",False),
                       keyword=body.get("keyword",""),posts=body.get("posts",2),rounds=body.get("rounds",3),
                       pages=body.get("pages",2),comments=body.get("comments",10),drafts=body.get("drafts",2),
                       result_pages=3,interval_minutes=body.get("interval_minutes",15),runs=12,days=1,seconds=720),
                       console=app.access)
            except LinkError:raise RequestError("请先配置这台手机的 ESP32 键鼠和搜索词") from None
        elif op=="create-mobile-goal":
            if set(body)-{"codex"}!={"op","device","platforms","goal"} or type(body.get("codex",False)) is not bool or not isinstance(body["goal"],str) or not body["goal"].strip():raise RequestError("请填写明确设备、平台和目标")
            from ..assistant.mobile_agent import make_spec
            alias=body["device"];config=app.access.binding(alias,read_only=True)["config"]
            spec,resource=make_spec(app.work,config,alias,body["platforms"],goal=body["goal"])
            if body.get("codex"):
                spec["goal_decider"]="codex_session"
            sch.create_spec(spec,resource,{"max_runs":1,"max_calls":8,"max_items":10,"seconds":300})
        elif op=="create-wechat":
            alias=body.get("device")
            config=app.access.binding(alias)["config"]
            spec,resource=wechat_watch.make_spec(app.work,config,alias,body.get("knowledge_scope"),body.get("auto"))
            wake=body.get("wake_on_due",False)
            if type(wake) is not bool:raise ValueError("锁屏恢复开关无效")
            spec["wake_on_due"]=wake
            sch.create_spec(spec,resource,body)
        elif op=="recovery":
            sch.set_recovery(body.get("id"),body.get("enabled"))
        elif op=="recover":
            plan=sch.get(body.get("id"))
            if not plan["enabled"] or plan["kind"]!="wechat" or not plan.get("wake_on_due") or (plan.get("last") or {}).get("status")!="device_wait":
                raise RequestError("请选择已启用锁屏恢复的微信计划")
            if body.get("device")!=plan["device"]:raise RequestError("手机与计划不一致")
            ready_plan(app,sch,plan)
            sch.resume_device_wait(plan["id"])
            launch_worker(app)
        elif op=="cancel":
            sch.cancel(body.get("id"))
            if hasattr(app,"session_unlocks"):app.session_unlocks.revoke(body.get("id"))
        elif op in {"enable","pause"}:
            if op=="enable":
                if not model.status(app.work)["ready"]:
                    raise RequestError("请先配置模型接口与本机模型密钥")
                plan=sch.get(body.get("id"))
                if plan.get("service_plan"):raise RequestError("请从首页 AI 托管开关开启服务")
                if plan["kind"]=="assistant" and not plan["enabled"] and plan["task"] not in {t["id"] for t in eligible(app)}:
                    raise RequestError("原任务已变化，请重新选择")
                if plan.get("auto") and body.get("authorize_auto") is not True:
                    raise RequestError("必须核对指定联系人、自动回复范围与次数后确认")
                if body.get("authorized") is not True:raise RequestError("请先确认启用计划")
                pin=body.pop("unlock_pin",None)
                session=body.get("authorize_unlock") is True
                capable=plan.get("session_capable") or plan["kind"]=="wechat" and plan.get("wake_on_due")
                if session and (not valid_pin(pin) or not capable or plan["enabled"] or not getattr(app,"unlock_broker_url",None)):
                    raise RequestError("请在尚未启用的计划中开启锁屏恢复并明确填写本次数字密码授权")
                if not session and pin is not None:raise RequestError("未授权本次后台解锁")
                original=None
                if (plan["kind"]=="public_review" or plan.get("session_capable") or plan.get("goal")) and not plan["enabled"]:
                    if body.get("device")!=plan["device"]:raise RequestError("手机与计划不一致")
                    spec=sch.spec(plan["id"])
                    original=spec.get("binding") or spec["bound"]["binding"]
                    app.access.ready(plan["device"],original={"mode":"adb","binding":original})
                if plan["kind"]=="wechat" and not plan["enabled"]:
                    if body.get("device") not in (None,plan["device"]):raise RequestError("手机与计划不一致")
                    if not model.load_settings(app.work).allow_private:raise RequestError("请先授权选定微信会话用于拟稿")
                    if session:
                        original=bound_plan(app,sch,plan)
                        # Enrollment validates the bound connection only; the worker's
                        # session broker exclusively owns normal lock preparation and entry.
                        with app.access.target(plan["device"],original={"mode":"adb","binding":original}):
                            pass
                    else:
                        try:ready_plan(app,sch,plan)
                        except AccessError as exc:
                            if exc.status!="call":raise
                enabled=sch.enable(body.get("id"),True,authorized=body.get("authorized") is True,
                                   configuration=model.load_settings(app.work),session_unlock=session)
                if session:
                    try:app.session_unlocks.authorize(plan["id"],enabled["epoch"],plan["device"],original,pin,enabled["end"])
                    except Exception:
                        sch.enable(plan["id"],False)
                        raise
                    finally:pin=None
                elif hasattr(app,"session_unlocks") and not plan["enabled"]:app.session_unlocks.revoke(plan["id"])
                launch_worker(app)
            else:
                sch.enable(body.get("id"),False)
                if hasattr(app,"session_unlocks"):app.session_unlocks.revoke(body.get("id"))
        else:raise RequestError("没有这个计划操作")
        return view(app)
    except ScopeChanged:
        raise RequestError("手机、账号、人设或授权已变化，请核对原计划") from None
    except (model.ModelUnavailable, ValueError, LookupError) as e:
        raise RequestError(str(e) or "计划信息已变化，请刷新") from None
