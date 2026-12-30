"""A selected native reply uses the same turn, budget and ledger as text."""
import base64
import hashlib
import json
import time

from . import media_selection, mobile_agent, model, reply_choice
from .. import ownership, social_media_reply as media, social_private_once as social
from ..adapters.douyin_private_media import Library
from ..publishing import Permit,TargetUnavailable


def valid_xhs_selection(plan):
    """No model-provided recipient, click point, or incompatible selection."""
    selected=plan.get("selected")
    proposal=plan.get("proposal")
    if not isinstance(selected,dict) or not isinstance(proposal,dict):return False
    kind=proposal.get("kind")
    if selected.get("kind")!=kind or proposal!=reply_choice.search_plan(
            kind,proposal.get("query"),proposal.get("criteria"),platform="xhs").get("media_plan"):return False
    if kind=="sticker":
        import re
        return set(selected)=={"kind","preview"} and isinstance(selected["preview"],str) and bool(
            re.fullmatch("[0-9a-f]{64}",selected["preview"]))
    return (kind in ("video","note") and set(selected)=={"kind","work_ref","title","author"}
            and all(isinstance(v,str) and v.strip() for v in selected.values()))


def selection_key(plan):
    payload=json.dumps(plan,ensure_ascii=False,sort_keys=True,separators=(',',':'))
    return "native:"+hashlib.sha256(payload.encode()).hexdigest()


def resume_sheet(phone,item,tree,pending,run,guard):
    """Recover navigation after interruption without renewing any submission."""
    if not pending or pending.get("status") not in {"needs_review","submitting","submitted","unknown"}:
        return tree
    auth=mobile_agent.authorization(run,item)
    if not auth or not auth.get("media") or item.platform!="douyin":return tree
    try:
        plan=json.loads(pending["evidence"])["media_plan"]
        policy=plan["policy"]
        saved=policy["auto"]
        proposal=plan["proposal"]
        if (policy["epoch"]!=item.epoch or {**saved,"epoch":auth["epoch"]}!=auth
                or proposal["kind"]!="sticker" or not pending["source"]
                or proposal!=reply_choice.search_plan("sticker",proposal["query"],proposal["criteria"]).get("media_plan")):
            return tree
    except (KeyError,TypeError,ValueError):return tree
    from ..adapters.douyin_private_media import resume_sticker_sheet
    return resume_sticker_sheet(phone,item,tree,proposal["query"],guard)


def sticker_receipt(visible,previous):
    """Only a new native outgoing sticker immediately after the exact source."""
    from ..adapters.social_private_native import sticker_label
    if not previous or previous[-1][0]!="customer":return None
    indices=[]
    for i,row in enumerate(visible):
        if not i or row[:2]!=("operator","image") or not sticker_label(row[2]) or row[-1]:continue
        n=min(i,len(previous))
        if (visible[i-n:i]==previous[-n:] and any(r[0]=="operator" for r in previous[-n:])
                and all(r[0]=="customer" for r in visible[i+1:])
                and not any(previous[j:j+n+1]==previous[-n:]+(row,) for j in range(len(previous)-n))):
            indices.append(i)
    return indices[0] if len(indices)==1 else None


class Preview:
    """Attach only cropped customer images, never a contact list or a chat screenshot."""
    def __init__(self,provider,phone,tree,turn,*,platform="douyin"):
        from ..social_attachment_review import crop_visible
        package=media.SPECS[platform].package
        self.provider=provider
        self.images=[]
        for i,row in enumerate(turn):
            if row["kind"]!="image":continue
            if not row.get("preview_rect") or len(self.images)>=3:raise TargetUnavailable
            raw=crop_visible(phone,package,tree,row["preview_rect"])
            self.images.append(dict(tool="ui.inspect",id="incoming-"+str(i),decision_id="current-turn",
                               image="data:image/jpeg;base64,"+base64.b64encode(raw).decode("ascii")))
    def complete(self,request,deadline):
        if request.get("phase")=="agent" and request.get("last_result") is None:
            request={**request,"last_result":self.images,
                     "goal":request["goal"]+" 附图为本轮对方按顺序发来的图片或表情的可见预览，结合语气判断。"}
        return self.provider.complete(request,deadline)


def _arm(work,item,pending,attempt):
    # Compare and swap the exact preview. Never overwrite a newer turn or hold.
    with media.state(work,True) as db:
        count=db.execute("UPDATE pending SET status='submitting',evidence=?,updated=? "
                         "WHERE platform=? AND device=? AND account=? AND conversation=? "
                         "AND status='needs_review' AND source=? AND evidence=?",
                         (attempt,media.timestamp(),*item.scope,pending["source"],pending["evidence"])).rowcount
        if count!=1:raise TargetUnavailable


def commit(work,item,phone,binding,occurrence,auth,source,plan,ready,guard):
    run=occurrence.run
    scheduler=occurrence.scheduler
    revision=social.source_request_id(item.scope,source)
    if (not auth.get("media") or mobile_agent.authorization(run,item)!=auth or item.platform not in ("douyin","xhs")
            or item.device!=binding.get("device_id") or item.revision!=binding.get("revision")
            or not binding.get("stable") or not run["spec"]["bound"].get("hid_profile")
            or ready.details["kind"]!=plan["proposal"]["kind"] or plan["policy"]["auto"]!=auth):
        raise TargetUnavailable
    current=media.get_pending(work,item.scope)
    if not current or current["status"]!="needs_review" or current["source"]!=source:raise TargetUnavailable
    content=json.loads(current["evidence"])
    if content.get("media_plan")!=plan or content.get("request_id") or content.get("prepared_text"):raise TargetUnavailable
    final={**plan,"selected":ready.details}
    if item.platform=="xhs" and not valid_xhs_selection(final):raise TargetUnavailable
    content["media_plan"]=final
    guard()
    media.save_agent_preview(work,item.scope,current,source,content)
    pending=media.get_pending(work,item.scope)
    if pending["source"]!=source or json.loads(pending["evidence"])!=content:raise TargetUnavailable
    key=selection_key(final)
    action=item.platform+(".sticker_reply" if ready.details["kind"]=="sticker" else ".forward")
    args=dict(account=item.account,conversation_ref=item.contact,recipient=item.name,selection=key,original_request=revision)
    permit=Permit(revision,action,args,scope=ownership.enroll(work,binding))
    fence=ownership.Fence(work,binding,permit)
    if not fence.available():raise TargetUnavailable
    send=ready.prepare()
    guard()
    if not callable(send) or not permit.allows(action,args):raise TargetUnavailable
    ticket=scheduler.reserve_send(run,auth["target"],revision,key,reply_kind="native_media",
                                  refs=[],auto_eligible=True,retry=True)
    if not ticket:raise TargetUnavailable
    state="not_submitted"
    try:
        guard()
        phone.guard_call(force=True)
        phone.require_focus(media.SPECS[item.platform].package)
        details=ready.details
        attempt=json.dumps({**content,"request_id":revision,"outgoing_kind":{
                           "video":"video_attachment","note":"post","sticker":"sticker"}[details["kind"]],
                           **{k:v for k,v in details.items() if k in ("work_ref","title","author")}},ensure_ascii=False)
        _arm(work,item,pending,attempt)
        state="unknown"
        if not fence.available(reserve=True):raise TargetUnavailable
        # Another plan cannot retry this turn, even with a different reply form.
        try:
            guard()
            send()
        except BaseException:
            media.mark(work,item.scope,"unknown",source,attempt)
            raise
        state="submitted"
        media.mark(work,item.scope,state,source,attempt)
        return state
    finally:
        scheduler.record_send(ticket,state)


def execute(work,item,phone,binding,proof,selected,provider,occurrence,plan,guard_policy,progress,chat,context):
    """No model may select a recipient, switch an account or invoke the commit."""
    auth=mobile_agent.authorization(occurrence.run,item)
    if not auth or not auth.get("media") or plan["policy"]["auto"]!=auth:raise TargetUnavailable
    proposal=plan["proposal"]
    if (not isinstance(proposal,dict) or proposal!=reply_choice.search_plan(
            proposal.get("kind"),proposal.get("query"),proposal.get("criteria"),platform=item.platform).get("media_plan")):
        raise TargetUnavailable
    source=social.pending_source(selected)
    revision=social.source_request_id(item.scope,source)
    def guard():
        occurrence.check()
        guard_policy()
        if not social.still_allowed(work,item) or phone.control.stop.is_set():raise TargetUnavailable
    guard()
    target=auth["target"]
    if occurrence.scheduler.retry_state(occurrence.run,target,revision)!="ready":raise TargetUnavailable
    if not mobile_agent.fence_available(work,binding,revision):raise TargetUnavailable
    if item.platform=="xhs":
        from ..adapters.xhs_private_media import Library as XhsLibrary
        library=XhsLibrary(phone,item,proof,selected,guard)
    else:library=Library(phone,item,proof,selected,guard)
    public=proposal["kind"] in ("note","video")
    def choose(stage,candidates,images=()):
        guard()
        progress({"notes":"AI 比较图文笔记","post":"AI 查看笔记正文和图片","videos":"AI 比较公开视频",
                  "frames":"AI 查看视频片段","stickers":"AI 比较表情预览"}[stage])
        index=media_selection.select(provider,revision,occurrence.run["epoch"],
                    min(occurrence.deadline,time.monotonic()+110),stage,proposal,candidates,images=images,context=context,
                    platform=item.platform)
        guard()
        return index
    progress({"note":"搜索公开图文笔记","video":"搜索公开视频","sticker":"在当前对话挑选表情包"}[proposal["kind"]])
    try:
        ready=library.resolve(chat,proposal,choose,set())
        if ready is None:
            if public:return None,library.reopen()
            return None,library.restore_sticker_chat()
        status=commit(work,item,phone,binding,occurrence,auth,source,plan,ready,guard)
        progress("已提交一条原生"+{"video":"视频","note":"图文笔记","sticker":"表情包"}[proposal["kind"]])
        phone.pause(.85)
        try:
            if public:library.back_to_inbox()
            else:
                rows=library.leave_sticker()
                if item.platform=="xhs" and rows:
                    from .xhs_incoming import retain_sticker_turn
                    retain_sticker_turn(work,item,source,rows)
        except TargetUnavailable:
            if item.platform!="xhs":raise
            occurrence.run["_xhs_pending_exit"]=item.contact
            progress("已提交，待恢复消息列表，不重复发送")
        return status,None
    except (TargetUnavailable,model.ModelInvalid,model.ModelUnavailable,model.ModelTimeout):
        if item.platform=="xhs":
            # Falling back is allowed only before submission on an unchanged
            # turn, after restoring the original conversation and consent.
            pending=media.get_pending(work,item.scope)
            if (not pending or pending["status"]!="needs_review" or pending["source"]!=source
                    or occurrence.scheduler.retry_state(occurrence.run,target,revision)!="ready"
                    or not mobile_agent.fence_available(work,binding,revision)):raise
            guard()
            restored=library.reopen() if public else library.restore_sticker_chat()
            progress("未找到可确认的素材，已返回原对话交给 AI 判断文字回复")
            return None,restored
        # Only recover from a positively identified native sheet. A phone
        # interruption or lost authorization is handled by the existing host.
        if proposal["kind"]=="video":
            try:library.back_to_inbox()
            except TargetUnavailable:pass
        else:
            try:library.leave_sticker()
            except TargetUnavailable:pass
        raise
    finally:
        phone._social_private=True
