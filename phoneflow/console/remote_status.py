"""Small read-only remote-control activity view; no message or report payload."""
from .. import tasks
from ..storage import open_store
from ..device.queue import Foreground
from .catalog import RequestError,NAMES,EXTRA


def label_for(workflow,snapshot):
    if workflow=='public_interaction':
        action=next((s.get('action','') for s in snapshot.get('flow',{}).get('steps',[]) if s.get('id')=='submit'),'')
        platform={'douyin':'抖音','xhs':'小红书'}.get(action.split('.')[0],'平台')
        verb={'reply':'回复','comment':'评论','like':'点赞','forward':'分享'}.get(action.split('.')[-1],'互动')
        return platform+verb,action.split('.')[0]
    if workflow.startswith('wechat_') or workflow=='open_primary_wechat':return '微信任务','wechat'
    if workflow.startswith('douyin_'):return NAMES.get(workflow,EXTRA.get(workflow,'抖音任务')),'douyin'
    if workflow.startswith('xhs_'):return NAMES.get(workflow,EXTRA.get(workflow,'小红书任务')),'xhs'
    return NAMES.get(workflow,EXTRA.get(workflow,'手机任务')),''


def view(app):
    from .. import live
    rows=[]
    with open_store(app.work) as store:
        for info,generation in tasks.records(store,app.work,active=True):
            alias=info.get('device')
            if alias not in app.devices:continue
            rid=info['run_id']; snap=store.snapshot(rid)
            if snap.get('mode')!='adb':continue
            workflow=info['workflow']; title,platform=label_for(workflow,snap)
            counts=store.db.execute('SELECT count(*) FROM steps WHERE run_id=? AND status IN (\'completed\',\'submitted\',\'skipped\')',(rid,)).fetchone()[0]
            rows.append({'run_id':rid,'device':alias,'device_label':app.device_labels.get(alias,alias),
                'workflow':workflow,'platform':platform,'title':title,'status':info['status'],'state':info['status'],
                'steps_done':counts,'can_stop':bool(generation),'detail_available': 'permit_digest' not in snap and workflow in {**NAMES,**EXTRA,'wechat_inbox_scan':1,'wechat_inbox_context':1}})
    with app.lock:
        waiting=[dict(b) for b in app.busy.values() if b['run_id'] not in {r['run_id'] for r in rows}]
    for b in waiting:
        if b.get('social_private'):
            state=b.get('status','running')
            rows.append({'run_id':b['run_id'],'device':b['device'],'device_label':b.get('device_label',b['device']),
                         'title':b['title'],'platform':b['platform'],'workflow':b['workflow'],'status':state,'state':state,
                         'steps_done':b.get('steps_done',0),'phase':b.get('phase','准备手机'),'can_stop':state=='running','detail_available':False})
            continue
        rows.append({'run_id':b['run_id'],'device':b['device'],'device_label':b.get('device_label',b['device']),
            'title':'准备设备或收尾','platform':'','workflow':'','status':'running','state':'running',
            'steps_done':0,'can_stop':False,'detail_available':False})
    # The service can be waiting between scans even while it remains enabled.
    # Show one control row instead of claiming the phone is idle or exposing
    # its transient individual read/send steps as separate user tasks.
    from ..assistant.scheduler import Scheduler,database
    sch=Scheduler(app.work)
    for plan in sch.list():
        if plan["kind"] not in {"wechat","mobile_agent"} or plan["device"] not in app.devices:continue
        spec=sch.spec(plan["id"])
        if not (spec.get("customer_service") or spec.get("service_plan")):continue
        unified=bool(spec.get("service_plan"))
        with database(app.work) as db:
            draining=bool(db.execute("SELECT 1 FROM occurrences WHERE plan=? AND status='running' AND lease>?",
                                    (plan["id"],sch.clock())).fetchone())
        if not plan["enabled"] and not draining:continue
        alias=plan["device"]
        rows=[r for r in rows if not (r["device"]==alias and r["workflow"] in {"wechat_inbox_scan","wechat_inbox_context","wechat_inbox_send"})]
        state="running" if plan["enabled"] else "stop_requested"
        phase=("正在停止" if not plan["enabled"] else ((plan.get("last") or {}).get("reason") or "自动处理消息") if plan["state"]=="running" else
               "等待手机恢复" if (plan.get("last") or {}).get("status")=="device_wait" else "等待新消息")
        from ..device.human_priority import current_state
        try:
            owner=current_state(live.binding(app.devices[alias][0],alias)[0]["_lock_key"])
            if plan["enabled"] and owner!="clear":phase="人工使用 · 已暂停" if owner=="human" else "短暂停顿 · 正在观察"
        except Exception:pass
        if plan["enabled"] and (plan.get("last") or {}).get("reason","").startswith("人工使用"):phase="人工使用 · 已暂停"
        rows.append({"run_id":plan["id"],"device":alias,"device_label":app.device_labels.get(alias,alias),
                     "workflow":"mobile_ai_service" if unified else "wechat_ai_service","platform":"" if unified else "wechat","title":"手机 AI 托管" if unified else "微信 AI 客服","status":state,"state":state,
                     "phase":phase,"steps_done":plan["runs"],"can_stop":bool(plan["enabled"]),"detail_available":False})
    # The global per-physical-device lease is shared by different PhoneFlow
    # work directories and entry points. If no local row owns this alias, do
    # not assert idle while another participant actually owns its screen.
    # This is a point-in-time observation, NOT discovery of arbitrary apps.
    known={r['device'] for r in rows}
    for alias, configured in app.devices.items():
        if alias in known or not configured:continue
        try:
            settings=live.binding(configured[0],alias)[0]
            metadata=getattr(app,"device_metadata",{}).get(alias,{})
            if not settings["_binding"]["stable"] or metadata.get("identity",settings["_binding"])!=settings["_binding"]:
                state="unknown"  # do not inspect a possibly reassigned identity
            else:state=Foreground(settings["_lock_key"]).observed_state()
        except (OSError,ValueError,KeyError,TypeError,live.DeviceNotConfigured):
            state="unknown"
        if state=="clear":continue
        rows.append({'run_id':'shared-device/'+alias,'device':alias,'device_label':app.device_labels.get(alias,alias),
                     'workflow':'shared_device_lease','platform':'','title':'其他控制入口占用手机' if state=='occupied' else '手机占用状态暂不可确认',
                     'status':'running','state':'running','external_lease':state,'can_stop':False,'detail_available':False})
    return {'active':rows}


def stop(app,body):
    rid,alias=body.get('run_id'),body.get('device')
    if not isinstance(rid,str) or not rid or not isinstance(alias,str) or alias not in app.devices:
        raise RequestError('请选择正在运行的原任务。')
    current=next((r for r in view(app)['active'] if r['run_id']==rid and r['device']==alias and r['can_stop']),None)
    if not current:raise RequestError('任务已结束或尚未开始，请刷新状态。')
    if current["workflow"] in {"mobile_ai_service","wechat_ai_service"}:
        from ..assistant.scheduler import Scheduler
        unified=current["workflow"]=="mobile_ai_service"
        with app.lock:
            stopped=Scheduler(app.work).cancel_managed_service(rid,alias,unified=unified)
            if stopped and hasattr(app,"session_unlocks"):app.session_unlocks.revoke(rid)
        return {"run_id":rid,"status":"stop_requested" if stopped else "too_late"}
    # All three social job kinds are in-memory workers registered in app.busy,
    # not runs in the task store. Route the same exact live device/run to the
    # worker cancellation Event advertised by view(), including read-only jobs.
    if current['workflow'] in {f'{platform}_{kind}' for platform in ('xhs','douyin')
                               for kind in ('private_once','notice','image_preview')}:
        from .social_private import stop as social_stop
        return social_stop(app,rid,alias)
    out=tasks.stop(app.work,rid,device=alias)
    if out['status'] not in {'stop_requested','too_late','not_running'}:raise RequestError('暂时未能停止，请刷新状态。')
    return out
