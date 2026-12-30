"""M52 finite social Agent plans: draft by default, explicit scoped grants for sends."""
from pathlib import Path
from types import SimpleNamespace
import json
import sqlite3

from . import agent_cycle, model, reply_context
from .scheduler import ScopeChanged,Cancelled,DEVICE_WAIT_REASONS
from .. import live, runtime, social_private_once as social
from ..device.hardware_binding import plan_control_scope

SOCIAL=("douyin","xhs")
PLATFORMS=(*SOCIAL,"wechat")
SCHEDULE=("start","end","duration_seconds","activated_at","interval_seconds","window_start","window_end",
          "offset_minutes","max_runs","max_items","max_calls","seconds","model","session_unlock")


def snapshot(work,config,alias,platforms,*,incoming=False):
    settings,_,_=live.binding(Path(config),alias)
    control_scope=plan_control_scope(settings)
    binding=settings["_binding"]
    if not binding.get("stable"):raise ScopeChanged("physical binding required")
    contacts={}
    wx_spec=None
    for platform in platforms:
        if incoming and platform=="xhs":
            contacts[platform]=[]
            continue
        if platform=="wechat":
            from . import wechat_watch
            wx_spec,_=wechat_watch.make_spec(work,config,alias,None,customer_service=True,agent_mode=True)
            if wx_spec["reply_binding"]!=reply_context.resolve(work,settings):raise ScopeChanged("WeChat persona changed")
            contacts[platform]=[[wx_spec["account"],name,name,0,False] for name in wx_spec["names"]]
            continue
        contacts[platform]=sorted([[c.account,c.contact,c.name,c.epoch,c.test] for c in
            social.contacts(work,platform,binding) if c.enabled and not c.held])
        if not contacts[platform]:raise ScopeChanged("no authorized native contacts")
    from ..device.hid_profile import binding_scope
    from ..device.ble_navigation import LinkError
    try:
        hardware = binding_scope(settings)
    except LinkError as exc:
        raise ScopeChanged("invalid BLE profile") from exc
    return {**hardware,"binding":binding,"physical_key":settings["_lock_key"],"reply_binding":reply_context.resolve(work,settings),
            "contacts":contacts,**control_scope,**({"wechat":wx_spec} if wx_spec is not None else {})}


def make_spec(work,config,alias,platforms,auto=None,*,goal=None):
    if not isinstance(platforms,(list,tuple)) or not platforms or any(not isinstance(p,str) or p not in PLATFORMS for p in platforms):
        raise ValueError("select a supported messaging platform")
    platforms=list(dict.fromkeys(platforms))
    config=str(Path(config).resolve())
    if isinstance(auto,dict) and "xhs_incoming" in auto:
        bound=snapshot(work,config,alias,platforms,incoming=True)
    else:bound=snapshot(work,config,alias,platforms)
    task={"kind":"mobile_agent","task":None,"name":"社交 AI 拟稿","mode":"adb","device":alias,
          "config":config,"identity":bound["binding"]["device_id"],"platforms":platforms,
          "bound":bound}
    if "wechat" in platforms:
        task["wake_on_due"]=True
        task["name"]="手机 AI 拟稿"
    if auto is not None:
        task["auto"]=normalize_auto(bound,auto)
        task["name"]="手机 AI 智能回复" if "wechat" in platforms else "社交 AI 智能回复"
    if goal is not None:
        from .goal_plan import validate
        task["goal"]=goal;task["goal"]=validate(task);task["name"]="手机 AI 目标任务"
    return task,"mobile-agent/"+bound["physical_key"]


def project_wechat(parent):
    """A canonical sub-view, never a second plan or a second allowance."""
    spec=parent["spec"]
    if spec.get("kind")!="mobile_agent" or "wechat" not in spec["platforms"]:raise ScopeChanged()
    wx={**spec["bound"]["wechat"],**{k:spec[k] for k in SCHEDULE if k in spec},"wake_on_due":True}
    auto=spec.get("auto")
    if auto:
        targets=[n for n in wx["names"] if target_key("wechat",wx["account"],n) in auto["targets"]]
        if targets:
            wx["auto"]={"mode":"dynamic","targets":targets,"policy":auto["policy"],"max_sends":auto["max_sends"]}
    return {"id":parent["id"],"plan":parent["plan"],"epoch":parent["epoch"],"spec":wx,"parent_spec":spec}


def projection_matches(run,saved):
    """Only an exact derived sub-view of this persisted, live parent is accepted."""
    try:
        if "parent_spec" not in run:return run["spec"]==saved
        if run["parent_spec"]!=saved:return False
        canonical=project_wechat({**run,"spec":saved})
        return run==canonical
    except (KeyError,ValueError,TypeError,ScopeChanged):return False


def ledger_target(run,target):
    if "parent_spec" not in run:return target
    spec=run["spec"]
    if spec.get("kind")!="wechat" or target not in spec["names"]:raise ScopeChanged()
    return target_key("wechat",spec["account"],target)


def target_key(platform,account,contact):
    return json.dumps([platform,account,contact],ensure_ascii=False,separators=(",",":"))


def normalize_auto(bound,auto):
    if isinstance(auto,dict) and "xhs_incoming" in auto:
        from .xhs_incoming import normalize
        return normalize(bound,auto)
    if not isinstance(auto,dict) or set(auto)-{"media_targets","decider"}!={"targets","policy","max_sends"}:
        raise ValueError("explicit automatic scope required")
    targets=auto["targets"];policy=auto["policy"];limit=auto["max_sends"]
    allowed={target_key(platform,row[0],row[1]) for platform,rows in bound["contacts"].items() for row in rows}
    if (not isinstance(targets,list) or not targets or any(not isinstance(t,str) or t not in allowed for t in targets)
            or not isinstance(policy,str) or not policy.strip() or len(policy)>1000
            or type(limit) is not int or not 1<=limit<=20):
        raise ValueError("invalid automatic reply scope")
    result={"mode":"social_dynamic","targets":list(dict.fromkeys(targets)),"policy":policy.strip(),"max_sends":limit}
    if "media_targets" in auto:
        media=auto["media_targets"]
        permitted={target_key("douyin",r[0],r[1]) for r in bound["contacts"].get("douyin",[])}
        if (not bound.get("hid_profile") or not isinstance(media,list) or not media
                or any(not isinstance(t,str) or t not in targets or t not in permitted for t in media)):
            raise ValueError("请为已绑定蓝牙键鼠的抖音联系人单独授权素材回复")
        result["media_targets"]=list(dict.fromkeys(media))
    if "decider" in auto:
        if (auto["decider"]!="codex_session" or set(bound["contacts"])!={"douyin"}
                or not bound.get("hid_profile")):
            raise ValueError("本机 Codex 独立决策需要单独的蓝牙抖音计划")
        result["decider"]="codex_session"
    return result


def authorization(run,item):
    if 'test_card' in run['spec']:return None
    auto=run["spec"].get("auto")
    target=target_key(item.platform,item.account,item.contact)
    if auto and "xhs_incoming" in auto:
        from .xhs_incoming import claimed
        if not claimed(run,target) or run.get("_arrival") is not item:return None
        return authorization_for_target(run,target)
    if not auto or auto.get("mode")!="social_dynamic" or target not in auto["targets"]:
        return None
    return authorization_for_target(run,target)


def authorization_for_target(run,target):
    auto=run["spec"]["auto"]
    auth={"plan":run["plan"],"epoch":run["epoch"],"target":target,"policy":auto["policy"]}
    if target in auto.get("media_targets",[]):auth["media"]=True
    if auto.get("xhs_media") is True and auto.get("xhs_incoming") and run["spec"]["platforms"]==["xhs"]:
        auth["media"]=True
    if auto.get("decider"):auth["decider"]=auto["decider"]
    return auth


def validate_preview(work,run,target,revision,text,reply_kind,refs,eligible):
    from . import knowledge
    from .. import social_media_reply as media
    from ..publishing import TargetUnavailable
    spec=run["spec"]
    if (spec["kind"]!="mobile_agent" or eligible is not True or reply_kind not in {"general","grounded","native_media"}
            or not isinstance(refs,list) or (reply_kind=="grounded" and not refs)
            or not isinstance(text,str) or not text.strip() or len(text)>500):return False
    bound=unchanged(work,spec)
    if 'test_card' in spec:
        from .private_card import authorized
        return authorized(run,target,revision,text,reply_kind,refs)
    try:platform,account,contact=json.loads(target)
    except (TypeError,ValueError):return False
    if platform not in SOCIAL:return False
    row=next((x for x in bound["contacts"].get(platform,[]) if x[:2]==[account,contact]),None)
    if "xhs_incoming" in (spec.get("auto") or {}):
        from .xhs_incoming import claimed
        if platform!="xhs" or not claimed(run,target,revision):return False
        item=run["_arrival"]
        row=[item.account,item.contact,item.name,item.epoch,item.test]
    if row is None:return False
    key=(platform,spec["identity"],account,contact)
    pending=media.get_pending(work,key)
    if not pending or not pending.get("source"):return False
    try:
        evidence=json.loads(pending["evidence"] or "{}")
        if pending["status"]=="media_review":
            if reply_kind=="native_media":return False
            from .. import social_followup_receipts as child
            source=evidence.get("followup_source")
            if ("file_checkpoint" in evidence or evidence.get("followup_pending") is not False
                    or evidence.get("followup_draft")!=text or child.active(work,key) is not None
                    or not social.appended_review_text(evidence.get("followup_anchor") or pending["source"],child.canonical(source))):return False
            preview=evidence.get("followup_agent_preview",{})
            if not isinstance(preview,dict) or preview.get("request_id")!=revision:return False
        elif pending["status"] in {"needs_review","understood"}:
            source=pending["source"];preview=evidence.get("agent_preview",{})
        else:return False
        if social.source_request_id(key,source)!=revision:return False
    except (ValueError,TypeError,AttributeError,TargetUnavailable):return False
    if not isinstance(evidence,dict):return False
    auth=authorization_for_target(run,target)
    is_media=reply_kind=="native_media"
    if is_media:
        from .private_media import selection_key
        preview=evidence.get("media_plan",{})
        if (not auth.get("media") or refs or not isinstance(preview,dict)
                or evidence.get("agent_preview") or evidence.get("prepared_text")
                or not preview.get("selected") or selection_key(preview)!=text):return False
        if platform=="xhs":
            from .private_media import valid_xhs_selection
            if not spec["auto"].get("xhs_media") or not valid_xhs_selection(preview):return False
    else:
        if "media_plan" in evidence:return False
    if not isinstance(preview,dict):return False
    policy=preview.get("policy") or {}
    if not isinstance(policy,dict):return False
    expected=policy.get("policy")
    if not isinstance(expected,dict):return False
    if (expected.get("model")!=spec["model"] or expected.get("binding_ai")!=bound["reply_binding"]
            or expected.get("profile")!=bound["reply_binding"]["profile"]
            or policy.get("auto")!=auth or policy.get("epoch")!=row[3]):
        return False
    if is_media:return True
    if (preview.get("auto_eligible") is not True or preview.get("reply_kind")!=reply_kind
            or preview.get("text")!=text or preview.get("refs")!=refs):return False
    return knowledge.references_valid(work,refs,scope=bound["reply_binding"].get("knowledge_scope"),audience="private")


def fence_available(work,binding,revision):
    # Existing native publisher fence, never an extra dispatch registry.
    from .. import ownership
    from ..publishing import Permit
    try:
        permit=Permit(revision,"social-agent-check",{},scope=ownership.enroll(work,binding))
        return ownership.Fence(work,binding,permit).available()
    except (PermissionError,OSError,sqlite3.Error):return False


def reconcile_grant(scheduler,item):
    """A real native receipt promotes the matching earlier grant, never a guess."""
    from .scheduler import database
    from .. import social_media_reply as media
    pending=media.get_pending(scheduler.work,item.scope)
    if not pending or pending["status"] not in {"confirmed","pending"} or not pending.get("source"):return
    evidence=json.loads(pending["evidence"] or "{}")
    native_media=evidence.get("outgoing_kind") in {"video_attachment","sticker"}
    preview=evidence.get("media_plan" if native_media else "agent_preview") or {}
    auth=(preview.get("policy") or {}).get("auto")
    target=target_key(item.platform,item.account,item.contact)
    rev=social.source_request_id(item.scope,pending["source"])
    if native_media and (not isinstance(auth,dict) or auth.get("media") is not True or not preview.get("selected")):return
    if (not isinstance(auth,dict) or auth.get("target")!=target or not isinstance(auth.get("plan"),str)
            or evidence.get("request_id")!=rev or evidence.get("outgoing_text")!=preview.get("text")):
        return
    with database(scheduler.work,True) as db:
        db.execute("UPDATE send_grants SET status='submitted' WHERE plan=? AND target=? AND context_revision=? "
                   "AND status IN ('reserved','unknown')",(auth["plan"],target,rev))


def unchanged(work,spec):
    try:
        if (spec.get("kind")!="mobile_agent"
                or not isinstance(spec.get("platforms"),list)
                or not spec["platforms"] or any(x not in PLATFORMS for x in spec["platforms"])):
            raise ScopeChanged()
        if "test_card" in spec:
            from .private_card import validate
            return validate(work,spec)
        if "goal" in spec:
            from .goal_plan import validate
            validate(spec)
        auto=spec.get("auto")
        if isinstance(auto,dict) and "xhs_incoming" in auto:
            found=snapshot(work,spec["config"],spec["device"],spec["platforms"],incoming=True)
        else:found=snapshot(work,spec["config"],spec["device"],spec["platforms"])
        if auto is not None and (not isinstance(auto,dict) or auto.get("mode")!="social_dynamic"
                or normalize_auto(found,{k:v for k,v in auto.items() if k!="mode"})!=auto):
            raise ScopeChanged("automatic reply scope changed")
        if found!=spec["bound"] or found["binding"]["device_id"]!=spec["identity"]:
            raise ScopeChanged("device, consent or persona changed")
        return found
    except (LookupError,ValueError,OSError,KeyError,live.DeviceNotConfigured) as exc:
        raise ScopeChanged("mobile plan scope changed") from exc


def conflicting(work,spec,existing):
    if "mobile_agent" not in {spec.get("kind"),existing.get("kind")}:
        return False
    if {spec.get("kind"),existing.get("kind")}-{"mobile_agent","wechat"}:
        return False
    def physical(s):
        if s.get("kind")=="mobile_agent":return s["bound"]["physical_key"]
        return live.binding(Path(s["config"]),s["device"])[0]["_lock_key"]
    try:
        if physical(spec)!=physical(existing):return False
        if spec["kind"]==existing["kind"]=="mobile_agent":
            from .dispatch import independent
            if independent(spec,existing):return False
        return True
    except (KeyError,ValueError,OSError,live.DeviceNotConfigured):
        # Legacy synthetic or unavailable configuration cannot be treated as
        # an independent physical device if the same alias is selected.
        return spec.get("device")==existing.get("device")


def application(work,spec):
    from ..console.access import Access
    from ..console.device_unlock import DeviceUnlocks
    alias=spec["device"]
    access=Access({alias:(Path(spec["config"]),None)},identities={alias:spec["bound"]["binding"]})
    if spec.get("esp32_board"):
        from ..device.hid_profile import binding_scope
        from ..device.ble_navigation import LinkError
        settings=live.binding(Path(spec["config"]),alias)[0]
        try:
            if (binding_scope(settings).get("hid_profile")!=spec["bound"]["hid_profile"]
                    or settings["ble_navigation"]["board_sha256"]!=spec["esp32_board"]):raise ScopeChanged()
        except (KeyError,LinkError):raise ScopeChanged() from None
        access.hid_routes={alias:settings["ble_navigation"]}
    access.device_unlocks=None if spec.get("session_unlock") else DeviceUnlocks(work)
    return SimpleNamespace(work=work,access=access)


def drive(scheduler,run,provider,*,app=None):
    from ..console.access import AccessError
    spec=run["spec"]
    frozen=unchanged(scheduler.work,spec)
    o=agent_cycle.Occurrence(scheduler,run,provider)
    app=app if app is not None else application(scheduler.work,spec)
    from . import dispatch
    if dispatch.board(spec) and len(spec["platforms"])==1:
        app=SimpleNamespace(work=app.work,access=app.access,share_device=lambda:dispatch.peer(scheduler,run))
    platforms=spec["platforms"]
    # Rotate by actually claimed occurrences. A long-running device or missed
    # wall-clock slot must not repeatedly choose the same first platform.
    order=scheduler.platform_order(run)
    goal=None
    if "goal" in spec:
        from .goal_plan import GoalOrder
        goal=GoalOrder(o)
        # Do not spend model budget before the original device is available.
        status=app.access.status(spec["device"])
        if status=="changed":raise ScopeChanged("physical phone changed")
        if status not in {"ready","locked","sleeping"}:return "device_wait",DEVICE_WAIT_REASONS.get(status,DEVICE_WAIT_REASONS["unknown"])
    processed=0;drafted=0;holds=0;sent=0
    try:
        if "test_card" in spec:
            from . import private_card
            return private_card.drive(app,o)
        def goal_provider(platform):
            # The planning envelope and the platform inbox have independent
            # scopes. Never carry the previous platform's provider forward.
            from . import codex_session
            return codex_session.local(scheduler.work,model.settings(spec["model"]),platform,o.active)
        for position in range(len(order)):
            remaining=min(o.remaining_items,spec['max_items']-processed,social.MAX_CONTACTS)
            if remaining<=0:break
            if goal:
                unchanged(scheduler.work,spec)
                if spec.get("goal_decider")=="codex_session":
                    o.provider=goal_provider(platforms[0])
            platform=goal.next() if goal else order[position]
            if platform is None:break
            before=(processed,drafted,holds)
            o.check()
            if goal:
                unchanged(scheduler.work,spec)
                if spec.get("goal_decider")=="codex_session":
                    o.provider=goal_provider(platform)
            if spec.get("service_decider")=="codex_session":
                from . import codex_session
                if (not spec.get("service_plan") or not frozen.get("hid_profile")
                        or any(p not in SOCIAL for p in platforms)):raise ScopeChanged()
                o.provider=codex_session.local(scheduler.work,model.settings(spec["model"]),platform,o.active)
            scheduler.platform_progress(run,platform)
            if platform=="wechat":
                from . import wechat_watch
                wx_run=project_wechat(run)
                stats={}
                outcome,reason=wechat_watch.drive(scheduler,wx_run,provider,occurrence=o,limit=remaining,stats=stats)
                processed+=stats.get("processed",0);drafted+=stats.get("drafted",0)
                sent+=stats.get("sent",0);holds+=stats.get("review",0)
                if outcome=="device_wait":return outcome,reason
                o.check();unchanged(scheduler.work,spec)
                parked=(wechat_watch.park_for_other_platform(scheduler,wx_run,o.deadline,verify_home=True) is True if goal else
                        len(platforms)==1 or wechat_watch.park_for_other_platform(scheduler,wx_run,o.deadline))
                if goal:goal.receipt(platform,processed=processed-before[0],drafted=drafted-before[1],holds=holds-before[2],parked=bool(parked),coverage=stats.get("scan_coverage","unavailable"))
                if not parked:
                    return "partial",(goal.summary()+reason if goal else reason+("；当前界面未确认空闲，剩余平台留待后续。" if position+1<len(order) else "；本轮结果已保留，当前界面未确认空闲，后续轮次先核对设备。"))
                continue
            result=social.run(app,platform,spec["device"],send=False,agent_draft=True,limit=remaining,
                expected_binding=frozen["binding"],occurrence=o,
                progress=getattr(scheduler,"native_progress",lambda _:None),
                scope_guard=lambda:unchanged(scheduler.work,spec))
            processed+=len(result["results"])
            drafted+=sum(x.get("status")=="drafted" for x in result["results"])
            sent+=sum(x.get("status") in {"confirmed","submitted"} for x in result["results"])
            # The batch can retain held reviews outside its selected results.
            # Count that durable summary without double-counting rows returned.
            visible_holds=sum(x.get("media_review_pending") is True or x.get("status") in {"needs_review","media_review","submitted"} for x in result["results"])
            holds+=max(visible_holds,result.get("remaining_review",0))+sum(x.get("status")=="not_visible" for x in result["results"])
            if result["status"] in {"account_changed","no_contacts"}:
                # The actual native account is outside the frozen scope. Halt
                # this plan instead of silently looping on the wrong account.
                raise ScopeChanged("native account or authorization changed")
            o.check()
            parked=(result.get("parked") is True) if goal else not (len(platforms)>1 and result.get("parked") is False)
            if goal:
                coverage="verified" if result.get("coverage")=="all_registered" and not result.get("continuation") and not result.get("scan_limit_reached") and not result.get("remaining_count") and not result.get("remaining_unseen") and not result.get("remaining_review") else "limited" if result.get("coverage") in {"all_registered","bounded_visible"} else "unavailable"
                goal.receipt(platform,processed=processed-before[0],drafted=drafted-before[1],holds=holds-before[2],parked=parked,coverage=coverage)
            if not parked:break
    except agent_cycle.BudgetExhausted:
        return "partial",(goal.summary()+"模型或条目预算已用完，保留已有结果。" if goal else "Agent model or event budget exhausted; remaining work retained")
    except runtime.DeviceMismatch as exc:
        raise ScopeChanged("physical phone changed") from exc
    except AccessError as exc:
        if exc.status=="cancelled":raise Cancelled() from exc
        if exc.status=="unlock_binding_changed":raise ScopeChanged("physical phone changed") from exc
        if exc.status in DEVICE_WAIT_REASONS:return "device_wait",DEVICE_WAIT_REASONS[exc.status]
        raise
    report=f"本轮处理 {processed} 项，拟稿 {drafted} 项，已提交 {sent} 项，待核实 {holds} 项，模型调用 {o.model_calls} 次。"
    if goal:return "partial",goal.summary()+f"处理 {processed} 项，拟稿 {drafted} 项，待核实 {holds} 项；不授权发送，模型调用 {o.model_calls} 次。"
    return "partial",report
