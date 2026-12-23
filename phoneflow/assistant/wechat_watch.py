"""Bounded WeChat watch; drafts by default, exact authorized template sends only."""
from pathlib import Path
from datetime import datetime,UTC
import json,time
from . import model,records,knowledge,wechat_reply

class Stop:
    def __init__(self,current,deadline):self.current=current;self.deadline=deadline
    def is_set(self):return time.monotonic()>=self.deadline or not self.current()
    def wait(self,seconds):
        until=time.monotonic()+seconds
        while not self.is_set() and time.monotonic()<until:
            time.sleep(min(.2,max(0,until-time.monotonic())))
        return self.is_set()

def binding(work,config,alias):
    from .. import live
    from ..adapters import wechat_inbox as wx
    settings,serial,service=live.binding(Path(config),alias)
    source=settings.get("apps",{}).get("wechat",{})
    device=wx.identity(settings["_binding"],source)
    account=source.get("profile","main")
    names=wx.scope(work,device,account)
    return settings,serial,service,device,account,names

def make_spec(work,config,alias,scope,auto=None):
    settings,_,_,device,account,names=binding(work,config,alias)
    if not settings["_binding"]["stable"] or not names:
        raise ValueError("请先配置手机并保存微信客服范围")
    if scope is not None:
        scope=records.text(scope,80)
    spec={"kind":"wechat","task":None,"name":"微信客服值守（仅拟稿）","mode":"adb","device":alias,
          "identity":device,"account":account,"names":list(names),"config":str(Path(config).resolve()),
          "knowledge_scope":scope,"reply_profile":settings.get("device",{}).get("reply_profile")}
    spec["resolved_reply_profile"]=wechat_reply.select_profile(work,spec["reply_profile"]).get("name")
    if auto is not None:
        if not isinstance(auto,dict):raise ValueError("自动发送范围不完整")
        dynamic=auto.get("mode")=="dynamic"
        if set(auto)!=({"mode","targets","policy","max_sends"} if dynamic else {"targets","texts","max_sends"}):
            raise ValueError("自动发送范围不完整")
        targets,limit=auto["targets"],auto["max_sends"]
        allowed=settings.get("apps",{}).get("wechat",{}).get("allowed_recipients",[])
        if (not isinstance(targets,list) or not targets or len(targets)>10 or any(not isinstance(n,str) or n not in names or n not in allowed for n in targets)
                or type(limit) is not int or not 1<=limit<=20):
            raise ValueError("自动发送仅支持已配置允许的客服对象和最多 20 次")
        spec["auto"]={"targets":list(dict.fromkeys(targets)),"max_sends":limit}
        if dynamic:
            policy=auto["policy"]
            if not isinstance(policy,str) or not policy.strip() or len(policy)>1000:
                raise ValueError("请填写允许自动回答的具体业务内容和转人工条件")
            spec["auto"].update({"mode":"dynamic","policy":policy.strip()})
            spec["name"]="微信客服值守（授权智能回复）"
        else:
            texts=auto["texts"]
            if not isinstance(texts,list) or not texts or len(texts)>10 or any(not isinstance(t,str) or not t.strip() or len(t)>500 for t in texts):
                raise ValueError("请逐条填写明确批准的话术原文")
            spec["auto"]["texts"]=list(dict.fromkeys(texts))
            spec["name"]="微信客服值守（授权话术）"
    return spec,device

def unchanged(work,spec):
    settings,serial,service,device,account,names=binding(work,spec["config"],spec["device"])
    allowed=settings.get("apps",{}).get("wechat",{}).get("allowed_recipients",[])
    if device!=spec["identity"] or account!=spec["account"] or list(names)!=spec["names"] or settings.get("device",{}).get("reply_profile")!=spec.get("reply_profile") or any(n not in allowed for n in spec.get("auto",{}).get("targets",[])):
        from .scheduler import ScopeChanged
        raise ScopeChanged("客服范围、账号或设备已变化，请暂停并重建计划")
    if "resolved_reply_profile" in spec:
        try:resolved=wechat_reply.select_profile(work,spec.get("reply_profile")).get("name")
        except LookupError:
            from .scheduler import ScopeChanged
            raise ScopeChanged("客服人设已变化，请重新选择")
        if resolved!=spec["resolved_reply_profile"]:
            from .scheduler import ScopeChanged
            raise ScopeChanged("客服人设已变化，请重新选择")
    return settings,serial,service

def make_resume_spec(sch,previous_id,target):
    """An explicitly requested retry of a proven NOT submitted dynamic draft."""
    from .scheduler import database
    from ..storage import open_store
    from ..console.wechat_inbox import request_id
    from ..adapters import wechat_inbox as wx
    old=sch.get(previous_id);original=sch.spec(previous_id)
    auto=original.get("auto") or {}
    if old["enabled"] or auto.get("mode")!="dynamic" or target not in auto.get("targets",[]):
        raise ValueError("原智能回复计划未终止或对象未获授权")
    with database(sch.work) as db:
        grant=db.execute("SELECT context_revision,status FROM send_grants WHERE plan=? AND target=? ORDER BY rowid DESC LIMIT 1",
                         (previous_id,target)).fetchone()
    if not grant or grant["status"]!="not_submitted":raise ValueError("仅可接续已确认未提交的草稿")
    rev=grant["context_revision"]
    current=wx.get_context(sch.work,original["identity"],original["account"],target)
    if not current or current["revision"]!=rev or current["draft_stale"] or current["refresh_required"] or not current["draft"]:
        raise ValueError("会话或草稿已变化，不可接续")
    with open_store(sch.work) as st:
        if st.dispatched("adb",request_id(original["identity"],original["account"],target,rev)):
            raise ValueError("该消息曾经领取提交，禁止重发")
    # Preserve the exact original policy and bind a new run only to the one
    # explicitly selected pending draft, never to the rest of the scope.
    scope=original.get("knowledge_scope")
    spec,resource=make_spec(sch.work,Path(original["config"]),original["device"],scope,
                            {"mode":"dynamic","targets":[target],"policy":auto["policy"],"max_sends":1})
    unchanged(sch.work,original)
    if spec["identity"]!=original["identity"] or spec["account"]!=original["account"]:raise ValueError("设备或账号已变化")
    spec["wake_on_due"]=original.get("wake_on_due",False)
    spec["resume_context"]={"target":target,"revision":rev,"draft":current["draft"],"previous_plan":previous_id}
    spec["name"]="微信智能回复（明确接续未提交草稿）"
    return spec,resource

def check_ready(work,spec):
    from ..device import screen
    from ..device.commands import PhoneCallActive,PhoneCallStateUnknown
    from ..device.queue import Foreground
    settings,serial,service=unchanged(work,spec)
    lock=Foreground(settings["_lock_key"])
    if not lock.try_acquire():return False
    try:
        phone=screen.connected_phone(settings,serial,service,timeout=5)
        phone.guard_call(force=True)
        return screen.read_screen(phone).status=="ready"
    except (PhoneCallActive,PhoneCallStateUnknown):raise
    except Exception:
        return False
    finally:lock.release()

def recover_ready(work,spec,stop):
    """One bounded wake/dismiss attempt for an opted-in due plan. Never store or guess a PIN."""
    from ..device import screen
    from ..device.commands import DeviceOffline,StopRequested,PhoneCallActive,PhoneCallStateUnknown
    from ..device.queue import Foreground
    settings,serial,service=unchanged(work,spec)
    if stop.is_set():return "cancelled"
    lease=Foreground(settings["_lock_key"])
    if not lease.try_acquire():return "busy"
    try:
        if stop.is_set():return "cancelled"
        remaining=stop.deadline-time.monotonic()
        if remaining<=1:return "cancelled"
        phone=screen.connected_phone(settings,serial,service,timeout=min(8,remaining),stop=stop)
        phone.guard_call(force=True)
        state=screen.read_screen(phone)
        if state.status=="ready":return "ready"
        if stop.is_set():return "cancelled"
        # A known secure or obstructed system screen is not a license to enter digits.
        if state.obstructed:return "locked"
        state=screen.prepare(phone)
        return "cancelled" if stop.is_set() else state.status
    except PhoneCallActive:return "call"
    except PhoneCallStateUnknown:return "unknown"
    except DeviceOffline:return "offline"
    except StopRequested:return "cancelled"
    except Exception:return "unknown"
    finally:lease.release()

def action_ready(work,spec,stop,recovery=None):
    from ..device.commands import PhoneCallActive
    if stop.is_set():return False
    # Between actual device actions the lock is free. A short call may finish
    # within the current bounded run, without rescanning or losing the current draft.
    while not stop.is_set():
        try:
            if recovery is not None:state=recovery()
            elif spec.get("wake_on_due"):state=recover_ready(work,spec,stop)
            else:state="ready" if check_ready(work,spec) else "unknown"
        except PhoneCallActive:state="call"
        if state!="call":return state=="ready"
        if stop.wait(5):break
    raise PhoneCallActive


def session_recover(sch,run,stop):
    if not run["spec"].get("session_unlock"):return "locked"
    if stop.is_set():return "cancelled"
    if sch.unlock_broker is None:return "authorization_required"
    return sch.unlock_broker(run,stop)

def recovery_for_plan(sch,run,stop):
    spec=run["spec"]
    if spec.get("session_unlock"):
        # The console owns normal screen preparation and credential entry as
        # one path. Do not prepare/dismiss keyguard twice across processes.
        status=session_recover(sch,run,stop)
        if status!="authorization_required":return status
        # Restarted/revoked grant still allows an ordinary no-password wake.
        status=recover_ready(sch.work,spec,stop)
        return "authorization_required" if status=="locked" else status
    return recover_ready(sch.work,spec,stop)

def action_ready_for_plan(sch,run,stop):
    recover=(lambda:recovery_for_plan(sch,run,stop)) if run["spec"].get("wake_on_due") else None
    return action_ready(sch.work,run["spec"],stop,recovery=recover)


def do_phone(work,spec,stop,seconds,*,target=None):
    from .. import live
    from ..storage import open_store
    if stop.is_set():return False
    settings,_,_=unchanged(work,spec)
    args={"account":spec["account"]}
    if target is not None:args["target"]=target
    elif (len(spec["names"])==1 and spec.get("auto") and settings.get("apps",{}).get("wechat",{}).get("search_mode")=="windows_ocr"):
        args.update(watch_target=spec["names"][0],watch_key=str(spec.get("activated_at") or spec["start"]))
    step={"id":"read","action":"wechat.inbox_context" if target is not None else "wechat.inbox_scan","args":args}
    snap={"wechat_inbox_identity":spec["identity"],"flow":{"version":1,
          "name":"wechat_inbox_context" if target is not None else "wechat_inbox_scan",
          "params":{},"budget":{"seconds":max(1,int(seconds))},"steps":[step]}}
    result=live.execute(work,alias=spec["device"],config=Path(spec["config"]),snapshot=snap,
                        expected_binding=settings["_binding"],stop=stop)
    if result.get("reason")=="PhoneCallActive":
        from ..device.commands import PhoneCallActive
        raise PhoneCallActive
    if result.get("reason")=="PhoneOwnerActive":
        from ..device.commands import PhoneOwnerActive
        raise PhoneOwnerActive
    rid=result.get("run_id")
    with open_store(work) as db:
        row=db.db.execute("SELECT status,output FROM steps WHERE run_id=? AND step_id='read'",(rid,)).fetchone()
    if not row or row[0]!="completed" or not row[1]:return None
    data=json.loads(row[1])
    if data.get("unsupported"):return None
    # A completed empty scan is a valid observation, unlike an unreadable UI.
    return data if target is None or data.get("count",0)>0 else None

def send_outcome(row,claimed,reason=None):
    """Only a proven pre-claim UI interruption may use one bounded retry."""
    if row and row[0] in {"submitted","unknown"}:return row[0],False
    if claimed:return "unknown",False
    code=row[1] if row and len(row)>1 else None
    return "not_submitted",code in {"LayoutUnavailable","PhoneCallActive"} or reason=="PhoneCallActive"


def send_approved(sch,run,name,revision,text,stop,seconds):
    """Existing phone action and durable dispatch permit, not a new sending implementation."""
    from .. import live,ownership
    from ..adapters import wechat_inbox as wx
    from ..console.wechat_inbox import request_id
    from ..publishing import Permit
    from ..storage import open_store
    spec=run["spec"]
    if not action_ready_for_plan(sch,run,stop):return "not_submitted"
    settings,_,_=unchanged(sch.work,spec)
    req=request_id(spec["identity"],spec["account"],name,revision)
    with open_store(sch.work) as db:
        if db.dispatched("adb",req):return "unknown"
    permit=Permit(req,"wechat.inbox_send",{"account":spec["account"],"target":name,"revision":revision,"text":text},
                  scope=ownership.enroll(sch.work,settings["_binding"]))
    snap={"wechat_inbox_identity":spec["identity"],"flow":{"version":1,"name":"wechat_inbox_send","params":{},
          "budget":{"seconds":max(1,int(seconds))},"steps":[{"id":"submit","action":permit.action,
                    "args":{k:"$permit."+k for k in permit.args}}]}}
    def check():
        if stop.is_set():return False
        try:unchanged(sch.work,spec)
        except Exception:return False
        cur=wx.get_context(sch.work,spec["identity"],spec["account"],name)
        return bool(cur and cur.get("handling_state") not in {"send_unknown","handoff","no_reply","handled","reopened"} and cur["revision"]==revision and cur["draft"]==text and not cur["draft_stale"])
    state="not_submitted"
    for attempt in range(2):
        if not check():break
        snap["flow"]["budget"]["seconds"]=max(1,int(min(seconds,stop.deadline-time.monotonic())))
        result=live.execute(sch.work,alias=spec["device"],config=Path(spec["config"]),snapshot=snap,
                            expected_binding=settings["_binding"],permit=permit,stop=stop,reference_check=check)
        with open_store(sch.work) as db:
            row=db.db.execute("SELECT status,error_code FROM steps WHERE run_id=? AND step_id='submit'",(result.get("run_id"),)).fetchone()
            claimed=db.dispatched("adb",req)
        state,retry=send_outcome(row,claimed,result.get("reason"))
        if state in {"submitted","unknown"} or not retry or attempt:break
        # No dispatch record means no irreversible send was attempted; repeat
        # preparation once with the SAME durable permit and original revision.
        if stop.is_set() or not check() or not action_ready_for_plan(sch,run,stop):break
    if state in {"submitted","unknown"}:wx.finish(sch.work,spec["identity"],spec["account"],name,revision,state)
    return state

def drive(sch,run,provider):
    from ..adapters import wechat_inbox as wx
    from .scheduler import Cancelled
    spec=run["spec"];deadline=time.monotonic()+min(spec["seconds"],max(0,spec["end"]-sch.clock()))
    stop=Stop(lambda:sch.current(run),deadline)
    if stop.is_set():raise Cancelled()
    if spec.get("wake_on_due"):
        state=recovery_for_plan(sch,run,stop)
        if state=="cancelled":raise Cancelled()
        if state!="ready":
            reason={"locked":"手机需要解锁，等待处理；尚未读取消息。",
                    "sleeping":"手机仍在熄屏，等待恢复；尚未读取消息。",
                    "offline":"手机未连接，等待重连；尚未读取消息。",
                    "busy":"手机正忙，等待空闲；尚未读取消息。",
                    "call":"手机通话中，等待电话结束；尚未读取消息。",
                    "authorization_required":"当前后台锁屏授权不存在或已失效；尚未读取消息。",
                      "lock_screen_unavailable":"系统锁屏界面暂无法确认；未输入密码，保留本次授权等待恢复。",
                      "unlock_binding_changed":"手机身份已变化，后台解锁授权已撤销；未读取消息。",
                      "unlock_failed":"正常解锁未成功确认；本次授权已撤销，不会再次输入密码。",
                      "unlock_internal_error":"后台解锁检查发生异常，授权已撤销；未读取消息。"}.get(state,"暂无法确认手机状态，等待恢复；尚未读取消息。")
            return "device_wait",reason
    elif not check_ready(sch.work,spec):return "partial","手机未连接、锁定或正忙，本轮未读取。"
    resume=spec.get("resume_context")
    since=None
    if resume:
        cur=wx.get_context(sch.work,spec["identity"],spec["account"],resume["target"])
        if (not cur or cur["revision"]!=resume["revision"] or cur["draft"]!=resume["draft"]
                or cur["draft_stale"] or cur["refresh_required"]):
            return "partial","原未提交草稿已改变，请人工核对。"
        candidates=wx.pending(sch.work,spec["identity"],spec["account"],{resume["target"]})
    else:
        scan_started=datetime.now(UTC).isoformat(timespec="seconds")
        since=sch.call_wait_since(run)
        seen_since=min(scan_started,datetime.fromtimestamp(since,UTC).isoformat(timespec="seconds")) if since is not None else scan_started
        scan_found=do_phone(sch.work,spec,stop,deadline-time.monotonic())
        # The current plan's discoveries survive reading the unread badge,
        # model timeout and process restart. Do not adopt pre-plan history.
        activated=datetime.fromtimestamp(spec.get("activated_at") or spec["start"],UTC).isoformat(timespec="seconds")
        candidates=[]
        for item in wx.pending(sch.work,spec["identity"],spec["account"],set(spec["names"])):
            if item["state"] in {"send_unknown","handoff","reopened"} or item["seen"]<activated:continue
            if item["seen"]<seen_since:
                prior=wx.get_context(sch.work,spec["identity"],spec["account"],item["name"])
                if prior and prior.get("draft") and not prior.get("draft_stale") and not prior.get("refresh_required"):
                    if not wx.automatic_intent(sch.work,spec["identity"],spec["account"],item["name"],prior["revision"],run["plan"],run["epoch"]):continue
                    retry_state=sch.retry_state(run,item["name"],prior["revision"])
                    if retry_state in {"submitted","unknown"}:
                        wx.finish(sch.work,spec["identity"],spec["account"],item["name"],prior["revision"],retry_state)
                        continue
                    if retry_state=="exhausted":
                        wx.review_reason(sch.work,spec["identity"],spec["account"],item["name"],prior["revision"],"自动补发次数或本次发送总量已达上限，请核对后处理")
                        continue
                if prior and prior.get("review_reason"):
                    reason=prior["review_reason"];prefix="待核实事实："
                    if not (reason.startswith(prefix) and spec.get("knowledge_scope") and knowledge.operation(
                            sch.work,"lookup",{"scope":spec["knowledge_scope"],"question":reason[len(prefix):]})["status"]=="confirmed"):continue
            candidates.append(item)
        # Oldest admitted unfinished items go first; fresh flags are still
        # re-read in the original verified conversation.
        candidates.sort(key=lambda item:(item["seen"],item["name"]))
        if not candidates:
            if not scan_found:return "partial","本轮扫描未完成或界面无法读取，保留原待办。"
            if isinstance(scan_found,dict) and scan_found.get("watch_state"):
                reason={"baseline":"已建立指定联系人最新消息基线，不回复历史消息。","uncertain":"指定联系人已定位，但新旧消息无法可靠比对，保留待办。","manual":"指定联系人出现新消息，当前人工/未知提交状态阻止自动回复。"}.get(scan_found["watch_state"],"已核对指定联系人最新会话，没有新增待回复消息。")
                return "partial",reason
            if isinstance(scan_found,dict) and scan_found.get("partial"):
                return "partial","已完成有限范围扫描，未发现指定会话的新未读；未扫区域不作判断。"
            return "partial","本轮扫描已完成，没有新增待处理会话。"
    profile=wechat_reply.select_profile(sch.work,spec.get("reply_profile"))
    used=0; drafted=0; resumed=0; review=0; commits={"submitted":0,"unknown":0,"not_submitted":0}
    def submit_candidate(name,current,answer,refs,*,retry=False):
        if stop.is_set():return False
        if spec.get("wake_on_due") and not action_ready_for_plan(sch,run,stop):return False
        grant=sch.reserve_send(run,name,current["revision"],answer["text"],reply_kind=answer.get("reply_kind"),refs=refs,
                               auto_eligible=answer.get("auto_eligible") is True,**({"retry":True} if retry else {}))
        if not grant:return False
        state="unknown"
        try:state=send_approved(sch,run,name,current["revision"],answer["text"],stop,deadline-time.monotonic())
        finally:
            sch.record_send(grant,state)
            if state=="unknown":wx.finish(sch.work,spec["identity"],spec["account"],name,current["revision"],state)
            commits[state]+=1
        return True
    for item in candidates[:spec["max_items"]]:
        if stop.is_set():raise Cancelled()
        if item["state"] in {"send_unknown","handoff","reopened"}:continue
        # Visual unread candidates are always provisional. The context reader
        # independently opens only the exact name and verifies the chat title.
        name=item["name"]
        if not action_ready_for_plan(sch,run,stop):break
        before=wx.get_context(sch.work,spec["identity"],spec["account"],name)
        if not do_phone(sch.work,spec,stop,deadline-time.monotonic(),target=name):continue
        current=wx.get_context(sch.work,spec["identity"],spec["account"],name)
        if resume and (not current or current["revision"]!=resume["revision"] or current["draft"]!=resume["draft"]
                       or current["draft_stale"] or current["refresh_required"]):
            return "partial","复核后原上下文已变化，不能自动提交旧稿。"
        if not current or current.get("handling_state") in {"send_unknown","handoff","no_reply","handled","reopened"} or current.get("refresh_required"):continue
        if current.get("messages") and current["messages"][-1].get("speaker")=="operator":
            wx.review_reason(sch.work,spec["identity"],spec["account"],name,current["revision"],"末条是己方发言，未发现新的客户发言")
            continue
        if not resume and current.get("draft") and not current.get("draft_stale"):
            intent=wx.automatic_intent(sch.work,spec["identity"],spec["account"],name,current["revision"],run["plan"],run["epoch"])
            if intent and wechat_reply.customer_text_ready(current):
                answer={"text":current["draft"],"reply_kind":intent.get("reply_kind"),"auto_eligible":True}
                if submit_candidate(name,current,answer,current["knowledge_refs"],retry=True):resumed+=1
            continue
        if used>=spec["max_calls"]:continue
        reason=current.get("review_reason","")
        if reason:
            prefix="待核实事实："
            if not reason.startswith(prefix) or not spec.get("knowledge_scope") or knowledge.operation(
                    sch.work,"lookup",{"scope":spec["knowledge_scope"],"question":reason[len(prefix):]})["status"]!="confirmed":
                continue
        auto=spec.get("auto") if name in (spec.get("auto") or {}).get("targets",[]) else None
        approved=auto.get("texts") if auto else None
        policy=auto.get("policy") if auto and auto.get("mode")=="dynamic" else None
        request,messages=wechat_reply.build_request(current,profile,approved,policy)
        def charge(items):
            nonlocal used
            sch.reserve_call(run,items);used+=1
        answer,refs=wechat_reply.decide(sch.work,request,provider,deadline,spec.get("knowledge_scope"),
                                         lambda:used<spec["max_calls"],charge,lambda:not stop.is_set())
        if stop.is_set():raise Cancelled()
        if "text" not in answer:
            why=next((answer[k] for k in ("fact","question","skip") if k in answer),"请核对会话")
            if "fact" in answer:why="待核实事实："+why
            sch.commit(run,lambda:wx.review_reason(sch.work,spec["identity"],spec["account"],name,current["revision"],why))
            review+=1
            continue
        fresh=bool(resume) or not before or before["revision"]!=current["revision"]
        if not fresh and not resume and (since is not None or (before and not before.get("draft") and activated<=item["seen"]<scan_started)) and sch.unclaimed_context(run,name,current["revision"]):
            from ..storage import open_store
            from ..console.wechat_inbox import request_id
            with open_store(sch.work) as db:
                fresh=not db.dispatched("adb",request_id(spec["identity"],spec["account"],name,current["revision"]))
        eligible=bool(auto and fresh and wechat_reply.customer_text_ready(current) and not answer.get("unconfirmed_facts")
                      and ((auto.get("mode")=="dynamic" and answer.get("auto_eligible") is True and answer.get("reply_kind") in wechat_reply.REPLY_KINDS)
                           or (auto.get("mode")!="dynamic" and answer["text"] in auto.get("texts",[]))))
        # Persist authorization intent *with* the original AI draft. A temporary
        # lock, device disconnect or pre-dispatch failure must not turn it into
        # an ordinary forever-pending draft. Manual edits clear this intent.
        intent={"plan":run["plan"],"epoch":run["epoch"],"reply_kind":answer.get("reply_kind")} if eligible else None
        def save():
            unchanged(sch.work,spec)
            latest=wx.get_context(sch.work,spec["identity"],spec["account"],name)
            if not latest or latest["revision"]!=current["revision"] or latest.get("draft")!=current.get("draft"):
                raise records.StaleRevision
            wx.save_draft(sch.work,spec["identity"],spec["account"],name,current["revision"],answer["text"],refs,expected_draft=current["draft"],auto_intent=intent)
            if answer.get("unconfirmed_facts"):
                keys=answer["unconfirmed_facts"]
                wx.review_reason(sch.work,spec["identity"],spec["account"],name,current["revision"],"待核实事实："+ "、".join(keys))
        sch.commit(run,save)
        drafted+=1
        if eligible:submit_candidate(name,current,answer,refs)
    remaining=max(0,drafted+resumed-sum(commits.values()))
    reason=f"本轮拟稿 {drafted} 条，需补充或核对 {review} 条"
    if resumed:reason+=f"，接续未提交草稿 {resumed} 条"
    if spec.get("auto"):
        reason+=f"；已提交 {commits['submitted']} 条，结果未知 {commits['unknown']} 条，未提交 {commits['not_submitted']} 条，未自动提交的草稿 {remaining} 条。"
    else:reason+="；草稿留待人工查看，不自动发送。"
    return "partial",reason
