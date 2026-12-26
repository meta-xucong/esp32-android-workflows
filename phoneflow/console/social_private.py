"""Minimal, bounded private-reply control for independent social platforms."""
from threading import Event,Thread
import json
from uuid import uuid4
from .. import live, ownership
from .. import social_private_once as once
from .. import social_media_reply as media
from ..assistant import model
from ..adapters.forward import valid_recipient
from ..device.commands import StopRequested,PhoneCallActive,PhoneCallStateUnknown,DeviceOffline,BudgetExpired,PhoneOwnerActive
from .catalog import RequestError
from .access import AccessError
from ..publishing import TargetUnavailable

PLATFORMS={'xhs':'小红书','douyin':'抖音'}


def interrupted_reason(error):
    """Distinguish real device loss from a stop or a finite task budget."""
    status=error.status if isinstance(error,AccessError) else (
        'offline' if isinstance(error,DeviceOffline) else 'call' if isinstance(error,PhoneCallActive)
        else 'unknown' if isinstance(error,PhoneCallStateUnknown) else 'cancelled' if isinstance(error,StopRequested)
        else 'budget' if isinstance(error,BudgetExpired) else 'unknown')
    reasons={
        'offline':'手机连接已断开，请恢复原手机的无线调试或数据线连接。',
        'call':'手机正在通话，通话结束后可继续。',
        'human':'人工使用 · 已暂停。',
        'observe':'短暂停顿 · 正在观察。',
        'locked':'手机已锁屏，请解锁后继续。',
        'manual':'需要在原手机上完成解锁后继续。',
        'cancelled':'本次任务已停止。',
        'budget':'本次任务已达到运行时限。',
        'unknown':'暂时无法确认原手机状态，请检查手机后继续。',
    }
    return {'status':'interrupted','cause':status,'reason':reasons.get(status,reasons['unknown'])+' 原待办保留，未确认的发送不会重发。'}


def scan_notice_with_reconnect(app,platform,alias,*,stop,progress,expected_binding):
    """A read-only notification scan can retry once after an actual temporary disconnect.

    Never apply this retry to sends, binding, or model requests. The same device
    must return ready; a new lock, active call or uncertain state is not bypassed.
    """
    from .. import social_notifications
    try:
        return social_notifications.scan(app,platform,alias,stop=stop,progress=progress,expected_binding=expected_binding)
    except (DeviceOffline,AccessError) as error:
        if isinstance(error,AccessError) and error.status!='offline':raise
        progress('手机断线，短暂等待原手机重连')
        for _ in range(6):
            if stop.wait(2):raise StopRequested
            state=app.access.status(alias)
            if state=='ready':
                if app.access.ready(alias,original=expected_binding,stop=stop)!=expected_binding:
                    raise RequestError('设备已变化，请重新选择。')
                progress('原手机已恢复，重新读取通知')
                return social_notifications.scan(app,platform,alias,stop=stop,progress=progress,expected_binding=expected_binding)
            if state=='changed':raise RequestError('原手机配置已变化，请重新选择。')
            if state in {'call','locked','manual'}:raise AccessError(state,'原手机状态发生变化')
        raise error


def binding(app,alias,platform):
    if platform not in PLATFORMS or not isinstance(alias,str) or alias not in app.devices:raise RequestError('请选择平台与手机。')
    opts=app.access.binding(alias,read_only=True)
    return live.binding(opts['config'],alias)[0]['_binding']


def view(app,qs):
    alias,platform=qs.get('device'),qs.get('platform');actual=binding(app,alias,platform)
    records=once.contacts(app.work,platform,actual)
    contacts=[]
    from .. import local_audio_review
    audio_capability=local_audio_review.capability(app.work)
    snapshot=media.pending_snapshot(app.work,[c.scope for c in records])
    from .. import social_followup_receipts as child
    unresolved=child.record_snapshot(app.work,[c.scope for c in records],active_only=False)
    for c in records:
        pending=snapshot.get(c.scope)
        status=pending['status'] if pending else 'idle'
        types=[];choices=[];review_ref=None
        if status=='media_review':
            try:
                found=json.loads(pending['evidence'] or '{}').get('types',[])
                types=[v for v in found if v in {'image','voice','file','video_attachment','quote','unreadable','text'}]
            except (ValueError,TypeError,AttributeError):pass
            try:
                from .. import social_attachment_review
                source=tuple(tuple(row) for row in json.loads(pending['source'] or '[]'))
                choices=social_attachment_review.confirmed_choices(source)
                if choices:review_ref=social_attachment_review.review_ref(source,c.scope,pending['updated'])
            except (ValueError,TypeError,AttributeError,TargetUnavailable):pass
        request=None
        if status in once.UNKNOWN:
            try:
                request=json.loads(pending['evidence'] or '{}').get('request_id')
                if not isinstance(request,str):request=None
            except (ValueError,TypeError,AttributeError):pass
        audio_jobs=local_audio_review.latest(app,c) if choices else {}
        contacts.append({'id':c.contact,'account':c.account,'name':c.name,'enabled':c.enabled,'test':c.test,'held':c.held,'status':status,'review_types':types,'review_choices':choices,'review_ref':review_ref,'local_audio_enabled':bool(audio_capability or audio_jobs),'local_audio_processor':audio_capability,'local_audio_ref':local_audio_review.binding_ref(pending,c) if choices else None,'local_audio':audio_jobs,'resolution_request':request,**({'followup_receipt_state':unresolved[c.scope]['state'],**({'followup_resolution_request':unresolved[c.scope]['request_id']} if unresolved[c.scope]['state'] in child.ACTIVE else {})} if c.scope in unresolved else {})})
    with app.lock:
        job_id=app.social_last.get((alias,platform));job=app.social_jobs.get(job_id)
        job={k:v for k,v in job.items() if k!='stop'} if job else None
        notice=app.social_jobs.get(app.social_last.get((alias,platform,'notice')))
        notice={k:v for k,v in notice.items() if k!='stop'} if notice else None
        preview=app.social_jobs.get(app.social_last.get((alias,platform,'preview')))
        preview={k:v for k,v in preview.items() if k!='stop'} if preview else None
    return {'platform':platform,'device':alias,'contacts':contacts,'job':job,'notice_job':notice,'preview_job':preview}


def start(app,body,operation):
    alias,platform=body.get('device'),body.get('platform');actual=binding(app,alias,platform)
    if operation=='bind':
        if set(body)!={'device','platform','name','authorized','test'} or body['authorized'] is not True or type(body['test']) is not bool or not valid_recipient(body['name']):
            raise RequestError('请填写准确的联系人昵称并确认授权本次绑定。')
    elif operation=='once':
        if set(body)!={'device','platform','send'} or type(body['send']) is not bool:raise RequestError('请明确选择本次是否自动回复。')
        if not any(c.enabled and not c.held for c in once.contacts(app.work,platform,actual)):raise RequestError('请先绑定并授权联系人。')
    elif operation=='notice':
        if set(body)!={'device','platform'}:raise RequestError('请选择当前设备和平台。')
    elif operation=='preview':
        fieldset={'device','platform','account','contact'}
        if set(body) not in (fieldset,fieldset|{'supplied','review_ref'},fieldset|{'local_audio_id','review_ref'}) or not any(c.enabled and not c.held and c.account==body['account'] and c.contact==body['contact'] for c in once.contacts(app.work,platform,actual)):
            raise RequestError('请选择当前已授权的附件联系人。')
        if 'local_audio_id' in body and (not isinstance(body['local_audio_id'],str) or not isinstance(body['review_ref'],str) or not body['review_ref']):raise RequestError('请选择本轮本地转写。')
        if 'supplied' in body and (not isinstance(body['supplied'],list) or not 1<=len(body['supplied'])<=8 or not isinstance(body['review_ref'],str) or not body['review_ref']):
            raise RequestError('请补充当前已核对的附件内容。')
    else:raise RequestError('未识别的私信操作。')
    job_key=(alias,platform,operation) if operation in {'notice','preview'} else (alias,platform)
    rid=uuid4().hex;stop=Event();title=PLATFORMS[platform]+('绑定联系人' if operation=='bind' else '原生通知检查' if operation=='notice' else '图片拟稿' if operation=='preview' else '私信处理')
    with app.lock:
        if alias in app.busy:raise RequestError('这台手机正在执行其他任务。')
        if len(app.social_jobs)>=32:
            done=next((k for k,v in app.social_jobs.items() if v['status'] not in {'running','stop_requested'}),None)
            if done:app.social_jobs.pop(done,None)
        job={'run_id':rid,'device':alias,'platform':platform,'title':title,'status':'running','phase':'准备手机','steps_done':0,'stop':stop,'operation':operation}
        app.social_jobs[rid]=job;app.social_last[job_key]=rid
        app.busy[alias]={'run_id':rid,'device':alias,'device_label':app.device_labels.get(alias,alias),'workflow':platform+('_notice' if operation=='notice' else '_image_preview' if operation=='preview' else '_private_once'),'platform':platform,'title':title,'phase':'准备手机','steps_done':0,'social_private':True}
    try:
        verified=app.access.ready(alias)
        if verified!=actual:raise RequestError('设备已变化，请重新选择。')
    except BaseException:
        with app.lock:
            app.busy.pop(alias,None);app.social_jobs.pop(rid,None)
            if app.social_last.get(job_key)==rid:app.social_last.pop(job_key,None)
        raise
    def progress(phase):
        with app.lock:
            job['phase']=phase;job['steps_done']+=1
            if alias in app.busy:
                app.busy[alias].update(steps_done=job['steps_done'],phase=phase)
    def worker():
        status='completed';result=None
        try:
            if operation=='bind':
                progress('核对原生账号')
                c=once.bind(app,platform,alias,body['name'],authorized=True,test=body['test'],stop=stop,expected_binding=verified)
                result={'status':'bound','name':c.name}
            elif operation=='notice':
                result=scan_notice_with_reconnect(app,platform,alias,stop=stop,progress=progress,expected_binding=verified)
                status='partial' if result['status']=='needs_review' else 'completed'
            elif operation=='preview':
                from .. import social_attachment_review
                if 'local_audio_id' in body:
                    result=social_attachment_review.draft_confirmed_attachments(app,platform,alias,body['account'],body['contact'],None,
                        expected_source=body['review_ref'],stop=stop,progress=progress,expected_binding=verified,machine_job=body['local_audio_id'])
                elif 'supplied' in body:
                    result=social_attachment_review.draft_confirmed_attachments(app,platform,alias,body['account'],body['contact'],body['supplied'],
                        expected_source=body['review_ref'],stop=stop,progress=progress,expected_binding=verified)
                else:
                    result=social_attachment_review.draft_image(app,platform,alias,body['account'],body['contact'],stop=stop,progress=progress,expected_binding=verified)
                status='partial' if result.get('status')=='needs_review' or result.get('unresolved_types') or result.get('coverage')=='partial_visible_thumbnail_only' else 'completed'
            else:
                result=once.run(app,platform,alias,send=body['send'],stop=stop,progress=progress,expected_binding=verified)
                status='partial' if result['status']=='partial' else 'completed'
        except model.ModelUnavailable as error:
            status='failed';result={'status':'needs_review','reason':str(error) or '模型暂不可用，请核对所选模型及授权。'}
        except ownership.OwnershipConflict:
            status='failed';result={'status':'needs_review','cause':'ownership_conflict','reason':'此控制台不是原授权工作目录，请在原控制台继续。这不是手机断线，未确认的发送不会重发。'}
        except PermissionError:
            status='failed';result={'status':'needs_review','cause':'local_permission','reason':'本机任务数据无法写入，请检查目录权限。未确认的发送不会重发。'}
        except PhoneOwnerActive:
            status='interrupted';result={'status':'interrupted','reason':'检测到手机正在人工操作，待办已保留，请完成后再启动。'}
        except (StopRequested,BudgetExpired,PhoneCallActive,PhoneCallStateUnknown,DeviceOffline,AccessError) as e:
            status='interrupted';result=interrupted_reason(e)
        except Exception:
            status='failed';result={'status':'needs_review','reason':'暂时未能核实原账号、联系人或内容，请回到平台消息首页重新核对。没有确认结果的提交不会重发。'}
        finally:
            with app.lock:
                job.update(status=status,phase='已结束',result=result)
                if app.busy.get(alias,{}).get('run_id')==rid:app.busy.pop(alias,None)
    Thread(target=worker,name='social-'+rid[:8],daemon=False).start()
    return {'run_id':rid}


def revoke(app,body):
    if set(body)!={'device','platform','account','contact'}:raise RequestError('请选择授权联系人。')
    actual=binding(app,body['device'],body['platform'])
    return {'revoked':once.revoke(app.work,body['platform'],actual,body['account'],body['contact'])}


def hold(app,body):
    if set(body)!={'device','platform','account','contact','held'} or type(body['held']) is not bool:
        raise RequestError('请选择联系人和接管状态。')
    actual=binding(app,body['device'],body['platform'])
    with app.lock:
        if not body['held'] and body['device'] in app.busy:
            raise RequestError('手机正在执行任务，结束后再恢复此联系人。')
        try:return {'held':once.set_hold(app.work,body['platform'],actual,body['account'],body['contact'],body['held'])}
        except TargetUnavailable:raise RequestError('联系人授权已变更，请重新选择。') from None


def resolve(app,body):
    if set(body)!={'device','platform','account','contact','request_id','reviewed'} or body['reviewed'] is not True:
        raise RequestError('请先人工核对当前消息，并确认不再补发这轮。')
    actual=binding(app,body['device'],body['platform'])
    with app.lock:
        if body['device'] in app.busy:raise RequestError('请先结束当前手机任务。')
        try:return once.resolve_unknown(app.work,body['platform'],actual,body['account'],body['contact'],body['request_id'],reviewed=True)
        except (TargetUnavailable,PermissionError):raise RequestError('原提交状态或授权已变化，请刷新核对。') from None


def link_notice(app,body,*,draft=False):
    """Link one explicitly checked original, using the latest verified notice job."""
    required={'device','platform','job_id','title','author_name','commenter_name','text','reviewed','depth'}
    nested={'parent_commenter_name','parent_text'}
    if set(body) not in (required,required|nested) or body['reviewed'] is not True:
        raise RequestError('请填写原作品与原评论并确认已人工核对。')
    alias,platform=body['device'],body['platform'];actual=binding(app,alias,platform)
    with app.lock:
        if alias in app.busy:raise RequestError('请等待当前手机任务结束。')
        if app.social_last.get((alias,platform,'notice'))!=body['job_id']:
            raise RequestError('通知检查已变化，请重新查看。')
        job=app.social_jobs.get(body['job_id']) or {};result=job.get('result') or {}
        if (job.get('status') not in {'completed','partial'} or result.get('status')!='needs_review'
                or result.get('returned_to_inbox') is not True or result.get('requires_original_confirmation') is not True
                or result.get('platform')!=platform or result.get('device')!=alias
                or result.get('binding_revision')!=actual.get('revision') or result.get('device_id')!=actual.get('device_id')):
            raise RequestError('当前通知来源未确认，请重新查看并核对原评论。')
        account=result.get('account_ref')
    request={k:body[k] for k in ('device','platform','title','author_name','commenter_name','text','depth')}
    if nested<=set(body):request.update({k:body[k] for k in nested})
    request.update(account_ref=account,notice_kind='comment',original_confirmed=True,same_account_confirmed=True,
                   binding_revision=actual['revision'],device_id=actual['device_id'])
    from .. import social_notification_link
    if draft:return social_notification_link.draft(app,{**request,'confirmed':True})
    return social_notification_link.associate(app,request)


def stop(app,rid,alias):
    with app.lock:
        job=app.social_jobs.get(rid)
        if not job or job['device']!=alias or job['status'] not in {'running','stop_requested'}:return {'status':'too_late'}
        job['stop'].set();job['status']='stop_requested'
        if app.busy.get(alias,{}).get('run_id')==rid:app.busy[alias]['status']='stop_requested'
    return {'status':'stop_requested','run_id':rid}
