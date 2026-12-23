"""Small read-only remote-control activity view; no message or report payload."""
from .. import tasks
from ..storage import open_store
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
        rows.append({'run_id':b['run_id'],'device':b['device'],'device_label':b.get('device_label',b['device']),
            'title':'准备设备或收尾','platform':'','workflow':'','status':'running','state':'running',
            'steps_done':0,'can_stop':False,'detail_available':False})
    return {'active':rows}


def stop(app,body):
    rid,alias=body.get('run_id'),body.get('device')
    if not isinstance(rid,str) or not rid or not isinstance(alias,str) or alias not in app.devices:
        raise RequestError('请选择正在运行的原任务。')
    current=next((r for r in view(app)['active'] if r['run_id']==rid and r['device']==alias and r['can_stop']),None)
    if not current:raise RequestError('任务已结束或尚未开始，请刷新状态。')
    out=tasks.stop(app.work,rid,device=alias)
    if out['status'] not in {'stop_requested','too_late','not_running'}:raise RequestError('暂时未能停止，请刷新状态。')
    return out
