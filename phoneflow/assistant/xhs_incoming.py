"""XHS inbox plans. New messages create scoped events, never contacts."""
from dataclasses import dataclass
import json
import re
from types import SimpleNamespace
from threading import Event

from . import mobile_agent
from .. import social_media_reply as media, social_private_once as social
from ..adapters import social_identity as native, social_private_native as pn
from ..adapters import xhs_private_inbox as inbox
from ..adapters.social_private_view import XHS,inbox_rows
from ..device import hid_control
from ..device.android import LayoutUnavailable
from ..device.views import label
from ..publishing import TargetUnavailable


def normalize(bound,auto):
    if (set(auto)-{"xhs_media"}!={"xhs_incoming","targets","max_sends","policy","decider"}
            or "xhs_media" in auto and auto["xhs_media"] is not True
            or auto["targets"]!=[] or auto["decider"]!="codex_session" or not bound.get("hid_profile")
            or bound.get("contacts")!={"xhs":[]}
            or not (auto["max_sends"]=="until_stopped" or
                    type(auto["max_sends"]) is int and 1<=auto["max_sends"]<=20)
            or not isinstance(auto["policy"],str)
            or not auto["policy"].strip() or len(auto["policy"])>1000):
        raise ValueError("小红书新私信需要独立的蓝牙手机、回复范围和额度")
    watch=auto["xhs_incoming"]
    if (not isinstance(watch,dict) or set(watch)!={"account","baseline","owner_stamp"}
            or not isinstance(watch["account"],str) or not native.ACCOUNT_ID.fullmatch(watch["account"])
            or type(watch["owner_stamp"]) is not int or not isinstance(watch["baseline"],dict)
            or any(not isinstance(k,str) or not re.fullmatch("xhs-inbox-[0-9a-f]{64}",k)
                   or not isinstance(v,list) or len(v)!=2 or type(v[0]) is not int or v[0]<1
                   or not isinstance(v[1],str) or not re.fullmatch("[0-9a-f]{64}",v[1])
                   for k,v in watch["baseline"].items())):
        raise ValueError("缺少本次小红书消息基线")
    return {**auto,"mode":"social_dynamic"}


def capture(work,access,alias,binding,link):
    app=SimpleNamespace(work=work,access=access)
    with social.session(app,alias,Event(),timeout=95,expected_binding=binding,
                        background_platform="xhs") as (phone,_,_lease):
        hid_control.require_binding(phone,link).target(XHS.package)
        native.open_app(phone,"xhs")
        phone._social_snapshot_fast=True
        account,tree=native.own_inbox(phone,"xhs")
        return dict(account=account,baseline=inbox.baseline(tree),owner_stamp=phone.owner_stamp)


@dataclass(frozen=True)
class Incoming(social.Contact):
    occurrence:object=None
    revision_key:str=""
    count:int=1
    resume_written:bool=False

    def current(self):
        o=self.occurrence
        return bool(o and o.run.get("_arrival") is self and o.active())


def claimed(run,target,revision=None):
    item=run.get("_arrival")
    if not isinstance(item,Incoming) or not item.current() or item.occurrence.run is not run:return False
    spec=run["spec"]
    watch=(spec.get("auto") or {}).get("xhs_incoming")
    return bool(watch and spec["platforms"]==["xhs"] and item.platform=="xhs"
                and item.device==spec["identity"] and item.revision==spec["bound"]["binding"]["revision"]
                and item.account==watch["account"] and item.epoch==run["plan"]
                and target==mobile_agent.target_key("xhs",item.account,item.contact)
                and item.revision_key and (revision is None or item.revision_key==revision))


def _queue(work,plan,*,entry=None,done=None,hold=None):
    # Store only the native inbox event, with an opaque thread key and
    # preview fingerprint. A disappearing badge does not lose the event.
    with media.state(work,True) as db:
        db.execute("""CREATE TABLE IF NOT EXISTS xhs_arrival(
            plan TEXT,thread TEXT,count INTEGER,preview TEXT,attempts INTEGER,
            PRIMARY KEY(plan,thread))""")
        if done:
            db.execute("DELETE FROM xhs_arrival WHERE plan=? AND thread=?",(plan,done))
        if hold:
            db.execute("UPDATE xhs_arrival SET attempts=3 WHERE plan=? AND thread=?",(plan,hold))
        if entry:
            db.execute("""CREATE TABLE IF NOT EXISTS xhs_turns(
                plan TEXT,thread TEXT,PRIMARY KEY(plan,thread))""")
            db.execute("INSERT OR REPLACE INTO xhs_turns VALUES(?,?)",(plan,entry.thread))
            db.execute("""DELETE FROM xhs_turns WHERE plan=? AND rowid NOT IN (
                SELECT rowid FROM xhs_turns WHERE plan=? ORDER BY rowid DESC LIMIT 128)""",(plan,plan))
            db.execute("""INSERT INTO xhs_arrival VALUES(?,?,?,?,1)
                ON CONFLICT(plan,thread) DO UPDATE SET count=excluded.count,
                preview=excluded.preview,attempts=attempts+1""",
                (plan,entry.thread,entry.unread,entry.digest))
        return {r["thread"]:dict(r) for r in db.execute(
            "SELECT * FROM xhs_arrival WHERE plan=? ORDER BY attempts,rowid",(plan,))}


def order_arrivals(work,plan,queue,arrivals):
    """A busy thread cannot monopolize consecutive inbox scans."""
    fresh=[a for a in arrivals if not (
        (prior:=queue.get(a.thread)) and prior["attempts"]>=3
        and prior["preview"]==a.digest and prior["count"]==a.unread)]
    if len(fresh)<2:return fresh
    with media.state(work,False) as db:
        seen={r["thread"]:r["rowid"] for r in db.execute(
            "SELECT rowid,thread FROM xhs_turns WHERE plan=?",(plan,))} if db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='xhs_turns'").fetchone() else {}
    return sorted(fresh,key=lambda a:(queue.get(a.thread,{}).get("attempts",0),seen.get(a.thread,0)))


def _resume(tree,queue):
    # XHS uses the same RecyclerView id in the conversation and the inbox.
    # A tall conversation grows past 80% of the screen once the IME closes.
    visible=native.nodes(tree,"xhs")
    parts=None if any(pn.cls(n)=="EditText" for n in visible) else pn.inbox_parts(tree,XHS)
    if parts:
        box,title,_,_=parts
        options=[(label(n),False) for row in box.findall("node") if (n:=title(row)) is not None]
    else:
        options=[(label(n),True) for n in visible if pn.cls(n)=="TextView" and label(n)]
    for key,stored in queue.items():
        matches=[(name,opened) for name,opened in options if "xhs-inbox-"+inbox.token(name)==key]
        if not matches:continue
        name,opened=matches[0]
        if opened:
            if not pn.chat_view(tree,name,XHS):continue
            return name,None,stored
        if stored["attempts"]>=3:continue
        rows=inbox_rows(tree,[name],XHS)
        if len(rows)==1:return name,rows[0].point,stored
    return None


def _followups(work,pending,scope,plan,rows):
    # The app can clear the badge before we leave the chat. Only a customer
    # turn after this plan's actual outgoing bubble is a badge-free event.
    if pending and pending["status"]=="media_review":
        details=social.review_metadata(pending)
        preview=details.get("followup_agent_preview") or {}
        if (details.get("followup_pending") and (preview.get("policy") or {}).get("epoch")==plan):
            prior=details.get("file_checkpoint") or details.get("followup_source")
            visible=media.signature(rows)
            # A separately observed file at exit also lost its badge. Only
            # the file review may advance here, never a mixed-turn draft.
            appended=social.appended_review_text(prior,visible) or social.appended_review_files(prior,visible)
            return len(appended) or None
        return 0
    if not pending or pending["status"] not in {"pending","submitted"}:return 0
    evidence=json.loads(pending.get("evidence") or "{}")
    if not pending.get("source") or not evidence.get("request_id"):
        return None if pending["status"]=="submitted" else 0
    if ((evidence.get("prepared_context") or {}).get("epoch")!=plan or
            evidence["request_id"]!=social.source_request_id(scope,pending["source"])):return None
    previous=tuple(tuple(r) for r in json.loads(pending["source"]))
    index=media.receipt_index(media.signature(rows),previous,evidence.get("outgoing_text"),partial_head=True)
    if pending["status"]=="submitted" and index is not None:
        count=len(rows)-index-1
        media.finish_receipt(work,scope,pending["source"],pending["evidence"],count)
        return count
    # Missing or replaced bubble: never fall back to the old preview,
    # even when the next incoming text happens to be identical.
    return len(rows)-index-1 if index is not None and index<len(rows)-1 else None


def _owned_draft(occurrence,scope,rows,editor,pending,policy_context):
    if scope[0]!="xhs":return None
    return social.resume_written_draft(occurrence,scope,rows,editor,pending,policy_context)


def _recover_open_chat(work,phone,tree,binding,watch,plan,progress):
    """The previous return tap missed. Reuse this scan, never send again."""
    if phone.owner_stamp!=watch["owner_stamp"]:return False
    visible=native.nodes(tree,"xhs")
    if not any(pn.cls(n)=="EditText" for n in visible):return False
    with media.state(work) as db:
        saved={r["conversation"]:dict(r) for r in db.execute(
            """SELECT * FROM pending WHERE platform='xhs' AND device=? AND account=?
               AND status='confirmed' AND conversation LIKE 'xhs-inbox-%'""",
            (binding["device_id"],watch["account"]))}
    match=_resume(tree,saved)
    if not match or match[1] is not None:return False
    name,_,pending=match
    scope=("xhs",binding["device_id"],watch["account"],pending["conversation"])
    rows,editor=pn.observed_rows(tree,name,XHS)
    if pn.editor_busy(editor,XHS) and not pn.focused_placeholder(editor,XHS):return False
    evidence=json.loads(pending["evidence"] or "{}")
    if ((evidence.get("prepared_context") or {}).get("epoch")!=plan or not pending["source"]
            or evidence.get("request_id")!=social.source_request_id(scope,pending["source"])):return False
    previous=tuple(tuple(r) for r in json.loads(pending["source"]))
    text=evidence.get("outgoing_text")
    index=media.receipt_index(media.signature(rows),previous,text,partial_head=True)
    if index is None:return False
    count=len(rows)-index-1
    if count:
        media.retain_followups(work,scope,pending["source"],text,count)
        entry=inbox.Arrival(name,count,rows[-1].get("text",""),None)
        _queue(work,plan,done=entry.thread,entry=entry)
    else:
        _queue(work,plan,done=pending["conversation"])
    native.leave_chat(phone,"xhs",tree)
    progress("上一轮仍在已回复的会话，保留追发并重新返回列表")
    return True


def _appended(previous,visible):
    """Return only a unique retained suffix followed by complete new messages."""
    if not previous or previous[-1][0]!="customer" or not visible:return 0
    start=len(visible)
    while start and visible[start-1][0]=="customer" and not visible[start-1][-1]:start-=1
    ends=[]
    for i in range(max(1,start),len(visible)+1):
        n=min(i,len(previous))
        if visible[i-n:i]==previous[-n:]:ends.append(i)
    return len(visible)-ends[0] if len(ends)==1 else 0


def _after_selection(previous,rows,selected):
    """A changed amount of visible history is not a new customer turn."""
    visible=media.signature(rows)
    if not previous or not visible or previous[-1][0]!="customer":return False
    # A platform can show the outgoing object, or return directly to the
    # inbox without it. Both require an actual trailing new customer turn.
    start=len(visible)
    while start and visible[start-1][0]=="customer" and not visible[start-1][-1]:start-=1
    if start==len(visible):return False
    if start and visible[start-1][0]=="operator":
        bubble=rows[start-1]
        same=(bubble.get("sticker") is True if selected["kind"]=="sticker" else
              bubble.get("kind")=="post" and bubble.get("author")==selected["author"]
              and bubble.get("title")==selected["title"])
        span=min(start-1,len(previous))
        if same and span and visible[start-1-span:start-1]==previous[-span:]:
            # Old sticker/text pairs can repeat. Clipping their head must
            # not mint a new turn from a previously visible object.
            pair=visible[start-1-span:start]
            if any(previous[j:j+len(pair)]==pair for j in range(len(previous)-span)):return 0
            return len(visible)-start
    # With no visible outgoing card, require an unambiguous surviving
    # source suffix and at least one appended message (no residual badge).
    return _appended(previous,visible)


def retain_sticker_turn(work,item,source,rows):
    """Closing an open conversation can mark the next message read."""
    if not rows or not isinstance(item,Incoming) or not item.current():return
    run=item.occurrence.run
    pending=media.get_pending(work,item.scope)
    if not pending or pending["status"]!="submitted" or pending["source"]!=source:return
    plan=_media_context(pending,run,item.scope)
    if not plan or plan["selected"]["kind"]!="sticker":return
    previous=tuple(map(tuple,json.loads(source)))
    count=_after_selection(previous,rows,plan["selected"])
    if not count:return
    baseline=run["spec"]["auto"]["xhs_incoming"]["baseline"].get(item.contact,[0])[0]
    event=inbox.Arrival(item.name,baseline+count,rows[-1].get("text",""),None)
    if event.thread!=item.contact:return
    updated=json.dumps(media.signature(rows),ensure_ascii=False,separators=(",",":"))
    revision=social.source_request_id(item.scope,updated)
    _advance_media(work,item.scope,pending,revision,count,rows,arrival=event)


def _advance_media(work,scope,pending,revision,count,rows,*,arrival=None):
    """Only a fresh inbox turn may replace a locally submitted native share.

    A share panel normally returns to a public detail, so there is no chat
    receipt to poll for. Its submission remains in the original send ledger.
    """
    from .private_media import valid_xhs_selection
    from .scheduler import database
    if not pending or pending["status"]!="submitted" or not pending.get("source"):return False
    evidence=json.loads(pending["evidence"] or "{}")
    plan=evidence.get("media_plan")
    if not isinstance(plan,dict) or not valid_xhs_selection(plan):return False
    if not _after_selection(tuple(map(tuple,json.loads(pending["source"]))),rows,plan["selected"]):return False
    auth=(plan.get("policy") or {}).get("auto") or {}
    target=mobile_agent.target_key("xhs",scope[2],scope[3])
    previous=social.source_request_id(scope,pending["source"])
    if (previous==revision or evidence.get("request_id")!=previous or auth.get("target")!=target
            or auth.get("media") is not True):return False
    with database(work) as db:
        if not db.execute("""SELECT 1 FROM send_grants WHERE plan=? AND target=? AND context_revision=?
                    AND status='submitted'""",(auth.get("plan"),target,previous)).fetchone():return False
    with media.state(work,True) as db:
        changed=db.execute("""UPDATE pending SET status='pending',unread=?,source=NULL,evidence=NULL,updated=?
                    WHERE platform=? AND device=? AND account=? AND conversation=?
                    AND status='submitted' AND source=? AND evidence=?""",
                    (count,media.timestamp(),*scope,pending["source"],pending["evidence"]))
        if changed.rowcount!=1:raise TargetUnavailable
        if arrival is not None:
            # Keep the new event and move on from the submitted source atomically.
            if (arrival.thread!=scope[-1] or db.execute("""UPDATE xhs_arrival
                    SET count=?,preview=?,attempts=1 WHERE plan=? AND thread=?""",
                    (arrival.unread,arrival.digest,auth["plan"],arrival.thread)).rowcount!=1):
                raise TargetUnavailable
    return True


def _media_context(pending,run,scope):
    """Use only this plan's frozen media proposal for navigation or follow-ups."""
    from . import reply_choice,private_media
    if not pending or not pending.get("source") or not run["spec"]["auto"].get("xhs_media"):return None
    try:
        ev=json.loads(pending.get("evidence") or "{}")
        plan=ev["media_plan"]
        policy=plan["policy"]
        auth=policy["auto"]
        proposal=plan["proposal"]
        current=mobile_agent.authorization_for_target(run,mobile_agent.target_key("xhs",*scope[2:]))
        if (policy["epoch"]!=run["plan"] or type(auth["epoch"]) is not int or auth["epoch"]>run["epoch"]
                or {**auth,"epoch":run["epoch"]}!=current or current.get("media") is not True
                or proposal!=reply_choice.search_plan(proposal["kind"],proposal["query"],proposal["criteria"],
                                                      platform="xhs").get("media_plan")
                or "selected" in plan and not private_media.valid_xhs_selection(plan)):return None
        if pending["status"]=="needs_review" and not ev.get("request_id"):return plan
        if (pending["status"] in {"submitting","submitted","unknown"} and plan.get("selected")
                and ev.get("request_id")==social.source_request_id(scope,pending["source"])):return plan
    except (KeyError,TypeError,ValueError,AttributeError):return None


def _recover_media(work,phone,tree,run,queue,guard,progress):
    """After interruption unwind one identifiable surface, never a send."""
    from ..adapters import xhs_private_media as xm
    watch=run["spec"]["auto"]["xhs_incoming"]
    if not queue or not run["spec"]["auto"].get("xhs_media") or phone.owner_stamp!=watch["owner_stamp"]:
        return tree
    at_inbox=xm.is_inbox(tree)
    matched=[]
    for thread,event in list(queue.items()):
        if event["attempts"]>=3 and not at_inbox:continue
        scope=("xhs",run["spec"]["identity"],watch["account"],thread)
        pending=media.get_pending(work,scope)
        plan=_media_context(pending,run,scope)
        if not plan:continue
        if at_inbox:
            if pending["status"]!="needs_review":
                _queue(work,run["plan"],done=thread)
                queue.pop(thread,None)
            continue
        lib=xm.Library(phone,SimpleNamespace(platform="xhs"),None,None,guard)
        mode=xm.interrupted_view(tree,lib.activity(),plan)
        if mode:matched.append((thread,pending,plan,lib,mode))
    if len(matched)!=1:return tree
    thread,pending,plan,lib,mode=matched[0]
    guard()
    try:
        if mode=="sticker":
            lib.query=plan["proposal"]["query"]
            tree=lib.close_search(tree)
            current=_resume(tree,{thread:queue[thread]})
            if not current or current[1] is not None:raise TargetUnavailable
            name=current[0]
            rows,editor=pn.observed_rows(tree,name,XHS)
            if pn.editor_busy(editor,XHS) and not pn.focused_placeholder(editor,XHS):raise TargetUnavailable
            previous=tuple(tuple(r) for r in json.loads(pending["source"]))
            if pending["status"]=="needs_review":
                media.snapshot_offset(media.signature(rows),previous,own_draft=True,partial_head=True)
            guard()
            native.leave_chat(phone,"xhs",tree)
            phone.pause(.85)
            tree=lib.read()
            if not xm.is_inbox(tree):raise TargetUnavailable
        else:tree=lib.back_to_inbox(tree)
    except (LayoutUnavailable,TargetUnavailable):
        with media.state(work,True) as db:
            db.execute("UPDATE xhs_arrival SET attempts=attempts+1 WHERE plan=? AND thread=? AND attempts<3",
                       (run["plan"],thread))
        raise
    if pending["status"]!="needs_review" and xm.is_inbox(tree):
        queue.pop(thread,None)
        _queue(work,run["plan"],done=thread)
    progress("已退出中断的素材选择，保留原私信和提交记录")
    return tree


def _media_followups(pending,run,scope,rows):
    if not pending or pending.get("status")!="needs_review" or not _media_context(pending,run,scope):return 0
    previous=tuple(tuple(r) for r in json.loads(pending["source"]))
    visible=media.signature(rows)
    if not previous or previous[-1][0]!="customer":return 0
    if (len(visible)>len(previous) and visible[:len(previous)]==previous
            and all(r[0]=="customer" and not r[-1] for r in visible[len(previous):])):
        return len(visible)-len(previous)
    return social.thread_overlap(visible,previous) or 0


def retain_changed_turn(work,phone,item,original,tree):
    """Requeue a verified append during reasoning, never an edited/changed chat."""
    if not isinstance(item,Incoming) or not item.current() or not original:return
    run=item.occurrence.run
    watch=run["spec"]["auto"]["xhs_incoming"]
    if phone.owner_stamp!=watch["owner_stamp"] or watch["account"]!=item.account:return
    rows,field=pn.observed_rows(tree,item.name,XHS)
    if pn.editor_busy(field,XHS):return
    current=media.signature(rows)
    extra=_appended(original,current)
    if not extra:return
    baseline=watch["baseline"].get(item.contact,[0])[0]
    entry=inbox.Arrival(item.name,baseline+item.count+extra,rows[-1].get("text",""),None)
    if entry.thread!=item.contact:return
    inbox.verify_turn(tree,entry)
    pending=media.get_pending(work,item.scope)
    if pending and pending["status"]=="pending":
        _queue(work,run["plan"],entry=entry,done=entry.thread)


def handle(app,phone,binding,foreground,occurrence,provider,profile,policy_context,guard,progress,options):
    run=occurrence.run
    watch=run["spec"]["auto"]["xhs_incoming"]
    plan=run["plan"]
    guard()
    native.open_app(phone,"xhs")
    phone._social_snapshot_fast=True
    queue=_queue(app.work,plan)
    try:tree=phone.layout()
    except LayoutUnavailable:
        if not queue or not run["spec"]["auto"].get("xhs_media"):raise
        phone._social_snapshot_fast=False
        tree=phone.layout()
    from ..adapters.xhs_private_media import home
    if home(tree) and phone.owner_stamp==watch["owner_stamp"]:
        guard()
        phone.tap(*native.nav(tree,"xhs","消息"))
        phone.pause(.85)
        tree=phone.layout()
    tree=_recover_media(app.work,phone,tree,run,queue,guard,progress)
    resumed=_resume(tree,queue) if queue else None
    if (not resumed or resumed[1] is None) and _recover_open_chat(app.work,phone,tree,binding,watch,plan,progress):
        return {"results":[],"status":"completed"}
    if phone.owner_stamp!=watch["owner_stamp"] or (not resumed and not pn.inbox_parts(tree,XHS)):
        opened=resumed[0] if resumed and resumed[1] is None else None
        try:account,tree=native.own_inbox(phone,"xhs",opened)
        except (LayoutUnavailable,TargetUnavailable) as exc:
            from .screen_recovery import ScreenRecovery
            recover=ScreenRecovery(phone,app.work,provider=provider,agent=True,private_dialog=True,guard=guard)
            if not recover("xhs.private_inbox",exc):raise
            guard()
            account,tree=native.own_inbox(phone,"xhs",opened)
        if account!=watch["account"]:return {"results":[],"status":"account_changed"}
        resumed=_resume(tree,queue) if queue else None
    candidates=[] if resumed and resumed[1] is None else [
        a for a in inbox.arrivals(tree) if inbox.changed(a,watch["baseline"])]
    if not candidates and not resumed and getattr(phone,"cast_only",False) is True:
        # A stale negative list must not hide a real arrival. No name, point
        # or count from the image can nominate an unregistered XHS contact.
        from ..adapters.social_inbox_visual import refresh_idle
        frame=refresh_idle(phone,tree,XHS,{},guard,progress)
        if frame.reason:
            tree=frame.tree
            candidates=[a for a in inbox.arrivals(tree) if inbox.changed(a,watch["baseline"])]
            if not candidates and frame.reason=="unavailable":
                return {"results":[],"status":"partial"}
    candidates=order_arrivals(app.work,plan,queue,candidates)
    followups=0
    owned=None
    fresh=False
    if resumed and (resumed[1] is None or not candidates):
        name,point,stored=resumed
        if point is not None:phone.tap(*point);phone.pause(.8);tree=phone.layout()
        rows,editor=pn.observed_rows(tree,name,XHS)
        if not rows:raise TargetUnavailable
        scope=("xhs",binding["device_id"],watch["account"],stored["thread"])
        pending=media.get_pending(app.work,scope)
        if pending and pending["status"]=="media_review":
            from .. import social_followup_receipts as child
            held=child.active(app.work,scope)
            if held and held["state"] in child.UNCERTAIN:
                # The new text had its own publisher. Only its original
                # sender, source and spent grant can confirm a late bubble.
                if (held["consent_epoch"]!=plan or pn.editor_busy(editor,XHS)
                        and not pn.focused_placeholder(editor,XHS)):raise TargetUnavailable
                index=media.receipt_index(media.signature(rows),child.canonical(held["source"]),held["reply_text"])
                if index is None:raise TargetUnavailable
                run["_arrival"]=Incoming("xhs",scope[1],binding["revision"],scope[2],scope[3],name,
                    run["spec"]["device"],test=True,epoch=plan,occurrence=occurrence,revision_key=held["request_id"])
                try:
                    result=social.reconcile_review_agent(app.work,run["_arrival"],phone,binding,tree,
                        held,occurrence,guard,progress,0,provider,profile,policy_context,None,opened=True)
                finally:
                    run.pop("_arrival",None)
                latest=media.get_pending(app.work,scope)
                if result["status"]=="confirmed" and not social.review_metadata(latest).get("followup_pending"):
                    _queue(app.work,plan,done=stored["thread"])
                return {"results":[result],"status":"completed"}
        followups=_followups(app.work,pending,scope,plan,rows)
        if followups==0:
            extra=_media_followups(pending,run,scope,rows)
            if extra:followups=stored["count"]+extra
        if pending and pending["status"]=="submitted" and followups==0:
            if pn.editor_busy(editor,XHS) and not pn.focused_placeholder(editor,XHS):raise TargetUnavailable
            native.leave_chat(phone,"xhs",tree)
            _queue(app.work,plan,done=stored["thread"])
            progress("识别到之前已提交的回复，已执行返回，不重复发送")
            return {"results":[],"status":"completed"}
        entry=inbox.Arrival(name,followups or stored["count"],rows[-1].get("text",""),point)
        if (point is None and entry.digest==stored["preview"] and pn.editor_busy(editor,XHS)
                and phone.owner_stamp==watch["owner_stamp"]):
            owned=_owned_draft(occurrence,scope,rows,editor,pending,policy_context)
        if (followups is None or not followups and
                (stored["attempts"]>=3 and not owned or entry.digest!=stored["preview"])):
            _queue(app.work,plan,hold=entry.thread)
            if not pn.editor_busy(editor,XHS):native.leave_chat(phone,"xhs",tree)
            progress("原私信需要核对，未发送")
            return {"results":[],"status":"partial"}
        _queue(app.work,plan,entry=entry,done=entry.thread if followups else None)
    elif candidates:
        fresh=True
        entry=candidates[0]
        progress("发现新私信，进入原会话")
        _queue(app.work,plan,entry=entry)
        guard()
        phone.tap(*entry.point);phone.pause(.85)
        tree=phone.layout()
    else:
        progress("小红书消息列表暂无新私信")
        return {"results":[],"status":"no_unread"}
    guard()
    rows=inbox.verify_turn(tree,entry,own_draft=owned)
    # The accepted list preview can be shortened or say [图片] while
    # the real bubble has a different label. Resume by the verified bubble.
    if fresh and entry.preview!=rows[-1].get("text",""):
        canonical=inbox.Arrival(entry.name,entry.unread,rows[-1].get("text",""),entry.point)
        _queue(app.work,plan,entry=canonical,done=entry.thread)
    old_count=watch["baseline"].get(entry.thread,[0])[0]
    count=followups or max(1,entry.unread-old_count)
    scope=("xhs",binding["device_id"],watch["account"],entry.thread)
    prior=media.get_pending(app.work,scope)
    source=prior["source"] if owned else json.dumps(media.signature(rows),ensure_ascii=False,separators=(",",":"))
    revision=social.source_request_id(scope,source)
    if prior and prior["status"] in {"confirmed","manual_closed","manual_handled"} and prior.get("source"):
        old=social._visible_start(tuple(map(tuple,json.loads(prior["source"]))))
        visible=social._visible_start(media.signature(rows))
        n=min(len(old),len(visible))
        reply=social.review_metadata(prior).get("outgoing_text")
        position=media.receipt_index(visible,old,reply,partial_head=True)
        if n and old[-n:]==visible[-n:] and position is None:
            _queue(app.work,plan,done=entry.thread)
            native.leave_chat(phone,"xhs",tree)
            return {"results":[],"status":"partial"}
    if fresh and prior and prior["status"] in {"submitted","pending"} and json.loads(prior["evidence"] or "{}").get("outgoing_text"):
        # Earlier versions could return to the inbox before the bubble
        # arrived. A real same-plan receipt anchors the whole new turn.
        late=_followups(app.work,prior,scope,plan,rows)
        if late:
            count=late
            prior=media.get_pending(app.work,scope)
        elif prior["status"]=="pending" and (json.loads(prior["evidence"]).get("prepared_context") or {}).get("epoch")==plan:
            _queue(app.work,plan,hold=entry.thread)
            native.leave_chat(phone,"xhs",tree)
            return {"results":[],"status":"partial"}
    if fresh and _advance_media(app.work,scope,prior,revision,count,rows):
        prior=media.get_pending(app.work,scope)
    if (prior and (prior["status"] in social.UNKNOWN or
            (prior.get("source")==source and prior["status"] in {"manual_closed","confirmed","manual_handled"}))):
        _queue(app.work,plan,done=entry.thread)
        native.leave_chat(phone,"xhs",tree)
        return {"results":[],"status":"partial"}
    if not prior or prior["status"] in {"confirmed","manual_closed","manual_handled","revoked"}:
        media.remember_unread(app.work,scope,count,identity_verified=True)
    item=Incoming("xhs",binding["device_id"],binding["revision"],watch["account"],entry.thread,
                  entry.name,run["spec"]["device"],test=True,epoch=plan,occurrence=occurrence,
                  revision_key=revision,count=count,resume_written=bool(owned))
    run["_arrival"]=item
    try:
        result=social.one(app,phone,binding,foreground,item,tree,provider,profile,send=False,
                          progress=progress,check_policy=guard,policy_context=policy_context,
                          open_view=tree,**options())
        latest=media.get_pending(app.work,scope) if result.get("status") in {"submitted","confirmed"} else None
        awaiting_text=(latest and latest["status"]=="submitted"
                       and json.loads(latest["evidence"] or "{}").get("outgoing_text"))
        held_later=(latest and latest["status"]=="media_review" and result.get("media_review_pending")
                    and (social.review_metadata(latest).get("followup_pending") or result["status"]=="submitted"))
        if (not held_later and not awaiting_text and run.get("_xhs_pending_exit")!=entry.thread
                and (not latest or latest["status"]!="pending")):
            _queue(app.work,plan,done=entry.thread)
        return {"results":[result],"status":"completed"}
    finally:
        run.pop("_arrival",None)
        run.pop("_xhs_pending_exit",None)
