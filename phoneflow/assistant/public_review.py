"""M52 finite public research. This host cannot construct a publishing or reply grant."""
from contextlib import contextmanager
from dataclasses import replace
from itertools import islice
import json
from pathlib import Path
import re
import sqlite3
from threading import Event, Thread
import time
from types import SimpleNamespace
from uuid import uuid4

from . import (ble_navigation as navigation, model, orchestrator, public_decisions as ai,
               public_evidence as ev, reply_context, visual_interruptions as vision)
from .. import live, runtime, templates
from ..adapters import hid_navigation
from ..adapters.cards import NoteUnavailable, AmbiguousNote
from ..adapters.douyin_live import Douyin
from ..adapters.xhs_live import Xiaohongshu
from ..console.access import AccessError
from ..device import (ble_observation as obs, hid_control as hid, hid_progress, hid_launcher,
                      human_priority, screen)
from ..device.android import LayoutUnavailable
from ..device.ble_navigation import LinkError, RECOVERABLE
from ..device.commands import (CommandError, BudgetExpired, CommandTimeout,
                               HidUncertain, StopRequested, UserActionRequired)
from ..device.hid_progress import digest
from ..device.queue import Foreground
from ..device.text_input import DraftInUse, DraftUncertain, EditorUnavailable
from ..device.views import bounds, label
from ..publishing import TargetUnavailable
from . import public_batch as batch, public_search, public_obstacles as obstacles, public_sheet, public_relocation, public_continuation

APPS={"douyin":Douyin,"xhs":Xiaohongshu}
RETRY=RECOVERABLE|{"offline","call","unknown","observe","locked","busy","human","manual"}
TERMINAL={"done","empty","partial","cancelled","expired","uncertain"}


def save(path,state):
    path.parent.mkdir(exist_ok=True,parents=True)
    tmp=path.with_name("."+path.name+"."+uuid4().hex+".new")
    try:
        tmp.write_text(json.dumps(state,ensure_ascii=False,indent=2),encoding="utf8")
        # A concurrent Windows reader can briefly hold the destination. Retry
        # only the atomic rename, never the stage or its physical operation.
        for delay in (.025,.075,.16,None):
            try:
                tmp.replace(path)
                break
            except PermissionError:
                if delay is None:raise
                time.sleep(delay)
    finally:
        tmp.unlink(missing_ok=True)


def new_task(alias,platform,goal,keyword,pages,limit,seconds,scope,*,posts=1,rounds=1,result_pages=1,comments=100):
    if (platform not in APPS or not isinstance(goal,str) or not goal.strip() or len(goal)>400
            or not isinstance(keyword,str) or any(type(n) is not int for n in (pages,limit,seconds,comments))
            or not 1<=comments<=200 or not 1<=pages<=6
            or not 1<=limit<=6 or not 60<=seconds<=1800):
        raise ValueError("invalid scope")
    if keyword:keyword=ai.validate("review.search",{"keyword":keyword},{})
    task=dict(version=1,id=uuid4().hex,device=alias,platform=platform,scope=scope,
                goal=goal,keyword=keyword,pages=pages,page=1,limit=limit,comment_limit=comments,
                until=time.time()+seconds,calls=0,stage="launch" if keyword else "plan",
                status="running",comments=[],drafts=[],candidates=[],duplicates=0,
                completed_pages=0,events=[],sent=0,actions=0,flight=None,attempts=0)
    return batch.initialize(task,posts,rounds,result_pages)


class Issue:
    """Fence a power loss between the outbound frame and its receipt."""
    include_launcher=True
    def __init__(self,job):
        self.job=job

    def reserve(self,op):
        if not self.job.active():raise StopRequested
        self.job.state["flight"]=op
        self.job.checkpoint()

    def finish(self,*,refused=False):
        state=self.job.state
        if not refused:state["actions"]+=1
        state["flight"]=None
        # The durable marker remains until the host records the next stage.
        if refused:self.job.checkpoint()


def signature(settings,link,profile,config,platform):
    return digest([settings["_binding"],platform,settings.get("apps",{}).get(platform,{}),link,
                   reply_context.token(profile),config.provider,config.endpoint,config.model,
                   config.credential_revision,config.allow_social_private])


class Review(batch.Batch):
    def __init__(self,work,path,state,access,link,settings,profile,config,provider,stop):
        self.work,self.path,self.state=work,path,state
        self.access,self.link,self.settings=access,link,settings
        self.profile,self.config,self.provider=profile,config,provider
        self.platform,self.alias=state["platform"],state["device"]
        self.package=human_priority.APPS[self.platform]
        self.stop=stop
        self.deadline=time.monotonic()+max(0,state["until"]-time.time())
        self.lease=None
        self.phone=None
        self.reserve=None
        self.scheduled=False
        self._resume_read=False
        self.handoff=None
        self.clock=time.time
        self.incoming_turn=self.release_proof=None
        self.launch_deadline=0
        from .recovery_history import History
        self.experience=History(work,link,self.platform)
        self.current=None

    def active(self):
        return not self.stop.is_set() and time.monotonic()<self.deadline

    def checkpoint(self):
        save(self.path,self.state)

    def advance(self,stage,**updates):
        self._back_attempt=None
        self.state.update(stage=stage,attempts=0,**updates)
        self.checkpoint()

    def trace(self,event,**summary):
        s=self.state
        if event=="recovery":summary["after_work"]=obstacles.last_read(s)
        s["events"].append(dict(stage=s["stage"],page=s["page"],round=s.get("round",1),
                                ref=s.get("post",{}).get("ref"),event=event,**summary))
        self.checkpoint()

    def recovery_choice(self,trigger,kind,frame,choice,args):
        option={}
        self.experience.record(self.state["stage"],trigger,kind or "unknown",choice)
        if choice==ai.CLOSE.name:
            option.update(label=args["label"],point=list(dict(frame.controls)[args["label"]]))
        self.trace("recovery",trigger=trigger,choice=choice,surface=kind or "unknown",**option)

    def check_binding(self):
        if self.current and not self.current():raise StopRequested
        current=live.binding(self.access.binding(self.alias)["config"],self.alias)[0]
        if (current["_binding"]!=self.settings["_binding"] or current.get("ble_navigation")!=self.link
                or current.get("apps",{}).get(self.platform)!=self.settings.get("apps",{}).get(self.platform)
                or not reply_context.matches(self.work,current,self.profile)
                or model.load_settings(self.work)!=self.config):
            raise LinkError("scope_changed")

    @contextmanager
    def device(self):
        self.check_binding()
        original={"mode":"adb","binding":self.settings["_binding"]}
        with self.access.target(self.alias,original=original,allow_bound_usb=True,
                                stop=self.stop,timeout=self.deadline-time.monotonic()) as (p,_):
            control=hid.require_binding(p,self.link)
            hid.check_phone(p,self.link)
            key=self.settings["_lock_key"]
            with human_priority.observe(p,key) as owner:
                lock=Foreground(key)
                if not lock.try_acquire():raise LinkError("busy")
                self.lease,self.phone=lock,p
                token=hid_progress.ACTIVE.set(Issue(self))
                try:
                    hid.guard(p)
                    pending=self.state.get("permission_pending")
                    if pending and getattr(p,"cast_only",False) is True:
                        control.target(self.package)
                        p._handoff_expected=pending
                        proof=p.permission_window(self.package,fresh=True)
                        if not proof or digest(proof)!=pending or owner.was_human():
                            p._handoff_expected=pending=None
                            if not proof and not owner.was_human() and obstacles.after_request(self)=="wait":
                                p._handoff_expected=pending=self.state["permission_pending"]
                    else:pending=None
                    if not pending and self._resume_read and public_sheet.recover(self):
                        yield None
                        return
                    if self.scheduled and owner is not None and not pending:
                        from ..social_private_once import prepare_background
                        if self.incoming_turn:
                            ticket,self.incoming_turn=self.incoming_turn,None
                            public_continuation.recover_transfer(self,ticket,self.clock)
                        prepare_background(SimpleNamespace(access=self.access),self.alias,p,
                                           self.settings["_binding"],owner,self.package,self.stop)
                    elif not pending and navigation._prepare(p,self.alias,self.link).status!="ready":raise LinkError("locked")
                    control.target(self.package)
                    p._social_snapshot_fast=True
                    self.app=APPS[self.platform](p,self.settings.get("apps",{}).get(self.platform,{}))
                    yield p
                    if (self.handoff and self.state["stage"] in {"draft","next","done"}
                            and not self.state["flight"] and self.handoff()):
                        self.check_binding()
                        self.identity()
                        if not p._hid_modal_hint and p.keyboard_visible() is False:
                            receipt=public_continuation.evidence(p,self.platform)
                            issued=self.clock()
                            if hid_navigation.park_public(p,self.platform):
                                if receipt:self.release_proof=(*receipt,issued)
                                self.trace("handoff")
                finally:
                    hid_progress.ACTIVE.reset(token)
                    self.lease=self.phone=None
                    lock.release()

    def ask(self,tools,context,*,frame=None,tokens=()):
        """There is no foreground or serial lock during model work."""
        s=self.state
        if context.get("trigger"):
            self.experience.finish(False)
            hints=self.experience.hints(s["stage"],context["trigger"],context.get("surface","unknown"),
                                        {t.name for t in tools})
            if hints:
                context={**context,"device_experience":hints,
                         "meaning":"同机同平台类似情况，advanced 为下一步有进展的次数，仅供参考。现场画面和授权优先。"}
            # An API may be stateless. Give it only this pending step's
            # latest attempts, never the older scene or a recipient's name.
            attempts=list(islice(obstacles.history(s),3))[::-1]
            previous=[{k:r[k] for k in ("trigger","choice","label","surface","kind","action") if k in r}
                      for r in attempts]
            if previous:
                context={**context,"previous":previous,
                         "guidance":"同一待办仍受阻，请比较现场和上次选择。仍是同一遮挡时，优先换一种安全操作，不能重复点击相同关闭控件。"}
        if frame and frame.controls:
            context={**context,"dismiss_candidates":[k for k,_ in frame.controls],
                     "icon_centres_percent":{k:[round(x*100/frame.size[0]),round(100*(y/frame.size[1]-.04)/.92)]
                                             for k,(x,y) in frame.controls if k.startswith("icon-")}}
        p=self.phone
        if p:hid.guard(p)
        if self.lease:self.lease.release()
        for correction in range(2):
            if not self.active():raise StopRequested
            self.check_binding()
            if s["calls"]>=s.get("call_limit",24):raise LinkError("decision_budget")
            if self.reserve:self.reserve()
            s["calls"]+=1
            self.checkpoint()
            try:
                choice,values=ai.decide(self.provider,s,tools,context,self.active,
                                        min(self.deadline,time.monotonic()+150),frame=frame)
                if choice=="hold":raise LinkError("model_deferred")
                if choice==ai.OBSTACLE.name:
                    offer=context.get("obstacle",{})
                    if (values["kind"] not in offer.get("kinds",()) or
                            values["action"] not in offer.get("actions",())):
                        raise orchestrator.Invalid("unavailable obstacle option")
                if choice==ai.CLOSE.name:
                    if values["label"] not in context.get("dismiss_candidates",()):
                        raise orchestrator.Invalid("unknown dismiss control")
                    point=dict(frame.controls)[values["label"]]
                    if any("point" in r and max(abs(x-y) for x,y in zip(r["point"],point))<=8
                           for r in obstacles.history(s)):
                        raise orchestrator.Invalid("same close already attempted")
                value=ai.validate(choice,values,s,tokens)
            except (orchestrator.Invalid,model.ModelInvalid):
                if correction:raise LinkError("invalid_decision") from None
                context={**context,"correction":"上次选择无效或已尝试，请改选本屏可用工具，编号只能来自本轮证据。"}
                continue
            self.check_binding()
            if not self.active():raise StopRequested
            if self.lease:
                self.lease.acquire(p.control)
                hid.guard(p)
                p.guard_call(force=True)
            return choice,values,value

    def identity(self):
        p=self.phone
        hid.guard(p)
        obs.require_target(p,self.package)
        user,activity=p.focused_component(self.package)
        if vision.SENSITIVE.search(activity):raise LinkError("protected_screen")
        return digest([user.decode(),activity.decode(),p.owner_stamp])

    def surface(self,tree):
        p=self.phone
        ns=ev.visible(tree,self.package)
        if not ns:raise LayoutUnavailable
        kind=ev.surface(ns,p._hid_modal_hint or p.hid.interrupted_view(tree,self.package))
        if kind=="protected":raise LinkError("protected_screen")
        if kind=="editor" and self.state["stage"] in ("seek","field","results","choose","open","detail"):
            # A results view may keep our own submitted keyword focused.
            fields=[n for n in ns if n.get("focused")=="true" and
                    n.get("class","").endswith(("EditText","AutoCompleteTextView"))]
            if (len(fields)==1 and self.state["keyword"] and fields[0].get("text")==self.state["keyword"]
                    and bounds(fields[0])[3]<=.25*p.hid.display().height
                    and b"search" in p.focused_component(self.package)[1].lower()
                    and p.keyboard_visible() is False and not p._hid_modal_hint
                    and not p.hid.interrupted_view(tree,self.package)):
                kind="content"
        return ns,kind

    def candidates(self):
        page=self.state.get("result_page",1)
        return [dict(row,keyword=self.state["keyword"],screen=page,search_screens=page)
                for row,_ in self.app.visible.values() if row.get("title") and row.get("author_name")][:10]

    def matches_query(self,tree):
        s=self.state
        if not s["keyword"] or b"search" not in self.phone.focused_component(self.package)[1].lower():return False
        height=self.phone.hid.display().height
        header=[n for n in ev.visible(tree,self.package) if bounds(n)[3]<height*.16
                and n.get("showing-hint-text")!="true"
                and label(n)==s["keyword"] and n.get("class","").endswith(("TextView","EditText"))]
        return len(header)==1

    def existing_results(self,tree):
        s=self.state
        if s["stage"] not in ("seek","field","choose") or s.get("post") or not self.matches_query(tree):return []
        self.app.parse_visible(tree)
        return self.candidates()

    def recover_result_entry(self):
        """A restored app can land on a feed whose cards look like search results."""
        s,p=self.state,self.phone
        entry=s.get("reentries",0)
        resume=s.get("resume_results") is True
        if ((not resume and (not entry or entry==s.get("resolved_entry"))) or s["stage"] not in ("results","choose","more")
                or s.get("post") or not s["keyword"] or getattr(p,"cast_only",False) is not True):return False
        if s.get("flight"):raise LinkError("hid_unknown")
        before=self.identity()
        tree=p.layout()
        _,kind=self.surface(tree)
        if kind=="overlay" or p._hid_modal_hint:raise hid.DialogInterrupted(tree)
        if kind!="content" or p.keyboard_visible() is not False:raise LinkError("protected_editor")
        if self.matches_query(tree):
            if resume:
                self.app.position=s["result_page"]
                if self.platform=="douyin" and self.app.position==1:
                    # A stall before the initial list read can leave the
                    # combined tab selected. Reuse the normal tab adapter.
                    self.app._video_tab_pending=True
                    tree=self.app.require_view(self.app.address_tree(tree))
                self.app.parse_visible(tree)
                s.pop("resume_results",None)
                rows=self.candidates()
                self.trace("resume_query",count=len(rows))
                if not rows:
                    self.interrupt("no_usable_cards",tree=tree)
                    return True
                public_search.remember(self,tree)
                public_relocation.remember(self,tree)
                s["resolved_entry"]=entry
                self.offer(rows)
                return True
            if s["stage"]=="choose":
                self.app.parse_visible(tree)
                rows=self.candidates()
                if not rows:raise LayoutUnavailable
                s["resolved_entry"]=entry
                public_relocation.remember(self,tree)
                self.offer(rows)
                return True
            s["resolved_entry"]=entry
            return False
        # A reconnect can change the owner stamp while Android retains the
        # just-finished work. Rebind only its public return, never a stale
        # tap or any candidate. The next list still has to match the query.
        last=next(obstacles.history(s),{})
        unchanged=(s.get("restored_return_entry")==entry and s.get("return_scope")==before
                   and s.get("restored_alternative_entry")!=entry
                   and last.get("trigger")=="restored_detail" and last.get("choice")==ai.LEAVE.name)
        if (s["stage"]=="results" and s.get("return_scope") and s.get("works")
                and not s.get("new_query") and not s.get("return_needed")
                and not s.get("candidates") and (s.get("restored_return_entry")!=entry or unchanged)
                and p.owner_state is not None and not p.owner_state.was_human()
                and self.finished_detail(tree)):
            if self.identity()!=before:raise LinkError("scene_changed")
            if unchanged:
                s["restored_alternative_entry"]=entry
                self.trace("same_detail_after_leave")
                self.interrupt("unchanged_finished_detail",tree=tree)
                return True
            s.update(return_scope=before,restored_return_entry=entry)
            self.trace("restore_finished_detail")
            self.interrupt("restored_detail",tree=tree)
            return True
        # No unbound feed cards may be offered, scrolled or saved as a query.
        if s.get("restarted_round")==s["round"]:raise LinkError("observe")
        if s.get("attempts",0)>=4:raise LinkError("observe")
        frame=vision.observe(p,self.platform)
        context=dict(trigger="lost_result_list",surface="public_query",pending=s["stage"],keyword=s["keyword"],
            rule="回到应用后没有找到原词的结果列表。请看图判断。若已回到公开首页或其他公开列表，"
                 "可用 review.search_again 重新找原词。加载中或无法确认时等待。不要把推荐流当搜索结果。")
        choice,args,_=self.ask([ai.RESEARCH,ai.WAIT],context,frame=frame)
        p.guard_call(force=True)
        if (self.identity()!=before or p._hid_modal_hint or p.keyboard_visible() is not False
                or s.get("flight")):raise LinkError("scene_changed")
        s["attempts"]+=1
        self.recovery_choice(context["trigger"],context["surface"],frame,choice,args)
        if choice==ai.WAIT.name:
            p.pause(1)
            return True
        s.pop("issued_round",None)
        s.pop("resume_results",None)
        self.advance("seek",result_page=1,candidates=[],new_query=False,restarted_round=s["round"])
        self.trace("restore_query")
        return True

    def retained_results(self,tree):
        """An exact matching query can be reused without another submission."""
        s,p=self.state,self.phone
        if (s["stage"]!="field" or s.get("flight") or s.get("post") or not s.get("keyword")
                or p.keyboard_visible() is not False or p._hid_modal_hint):return []
        nodes,kind=self.surface(tree)
        fields=[n for n in nodes if n.get("class","").endswith(("EditText","AutoCompleteTextView"))]
        if (kind!="content" or len(fields)!=1 or fields[0].get("focused")!="true"
                or fields[0].get("showing-hint-text")!="false"
                or fields[0].get("text")!=s["keyword"]
                or p.hid.interrupted_view(tree,self.package)):return []
        return self.existing_results(tree)

    def query_proposal(self,tree):
        s,p=self.state,self.phone
        if (getattr(p,"cast_only",False) is not True or s["stage"] not in ("field","seek")
                or not s["keyword"] or s.get("post") or s.get("flight") or s["candidates"]
                or s.get("reset_round")==s["round"] or s.get("issued_round")==s["round"]
                or s.get("left_query_round")==s["round"]
                or b"search" not in p.focused_component(self.package)[1].lower()
                or self.surface(tree)[1]!="editor"):return
        controls=hid_navigation.query_controls(p,tree,self.package,back_points=vision._back_points)
        if controls:
            source=public_search.prior(self,controls.word)
            if source:return source,controls

    def recover_query(self,tree,before):
        """Resolve the current public search row without granting general editor access."""
        proposal=self.query_proposal(tree)
        if not proposal:return self.leave_unowned_search(tree,before)
        s,p=self.state,self.phone
        _,controls=proposal
        frame=vision.observe(p,self.platform,toolbar_bottom=controls.bottom)
        context=dict(trigger="occupied_search",surface="public_query",pending=s["stage"],
                     keyword=s["keyword"],previous_query=controls.word,
                     rule="上方是当前搜索栏截图。输入与本机上次已提交的公开搜索词相符。请根据本次目标和画面判断，"
                          "只在本次确实需要新搜索且能看到原词及输入框清除按钮时选 review.reset_query。"
                          "加载中可等待，内容不符、疑似草稿或有其他遮挡时不操作。绝不使用旧结果替代本次搜索。")
        action=ai.RESET_QUERY
        if controls.leave_only:
            action=ai.LEAVE
            context["rule"]=("这是搜索栏裁图。系统朗读标签后的文字与本机上次提交的公开查询完全一致。"
                "若画面确认是旧查询且左侧有返回箭头，本次目标需要新搜索，可选择 ui.leave 只点左侧返回，"
                "随后重新寻找搜索入口。加载中可等。疑似用户草稿或画面不符时不操作。不能点删除、清空、提交或沿用旧结果。")
        choice,args,_=self.ask([action,ai.WAIT],context,frame=frame)
        if self.identity()!=before:raise LinkError("scene_changed")
        self.recovery_choice(context["trigger"],context["surface"],frame,choice,args)
        if choice==ai.WAIT.name:
            p.pause(1)
            return True
        # The phone was released during inference. Do not act on stale geometry,
        # changed ownership, or a new field even in the same Android activity.
        try:
            p.renew_window(self.package)
            fresh=p.layout()
        except (LayoutUnavailable,CommandTimeout):
            self.trace("query_window_lost")
            raise LinkError("observe") from None
        if self.identity()!=before:raise LinkError("scene_changed")
        if self.query_proposal(fresh)!=proposal:
            self.trace("query_changed")
            return True
        p.tap(*controls.point)
        # Issue keeps the durable in-flight fence until this checkpoint.
        if controls.leave_only:
            self.advance("seek",left_query_round=s["round"],result_page=1)
            self.trace("leave_previous_query")
        else:
            self.advance("field",reset_round=s["round"],result_page=1)
            self.trace("query_reset")
        p.pause(.45)
        return True

    def leave_unowned_search(self,tree,before):
        """No deletion, replacement, disclosure or reuse of an unproven query."""
        s,p=self.state,self.phone
        previous=s.get("detour_round")==s["round"]
        count=s.get("detour_count",1) if previous else 0
        if (getattr(p,"cast_only",False) is not True or s["stage"] not in ("seek","field")
                or not s.get("keyword") or s.get("post") or s.get("flight") or s.get("candidates")
                or s.get("unpressed_query") or s.get("issued_round")==s["round"]
                or count>=2 or s.get("reset_round")==s["round"]
                or s.get("left_query_round")==s["round"]
                or b"search" not in p.focused_component(self.package)[1].lower()
                or self.surface(tree)[1]!="editor"):return False
        def exit_target(view):
            return hid_navigation.query_controls(p,view,self.package,back_points=vision._back_points,exit_only=True)
        target=exit_target(tree)
        if not target or previous and getattr(self,"_left_editor",None)==target.stamp:return False
        context=dict(trigger="unknown_search",surface="public_query",pending=s["stage"],keyword=s["keyword"],
            rule="已识别公开搜索栏和独立返回键，栏内文字来源不明，未提供文字或图片。"
                 "如需继续新搜索，可选 ui.leave 只返回上一页寻找空搜索入口。不能清空、覆盖、提交或使用原内容。"
                 "不确定时等待。")
        choice,args,_=self.ask([ai.LEAVE,ai.WAIT],context)
        if self.identity()!=before:raise LinkError("scene_changed")
        self.recovery_choice(context["trigger"],context["surface"],None,choice,args)
        if choice==ai.WAIT.name:
            p.pause(1)
            return True
        p.renew_window(self.package)
        fresh=p.layout()
        if (self.identity()!=before or self.surface(fresh)[1]!="editor"
                or exit_target(fresh)!=target or s["flight"]):raise LinkError("scene_changed")
        p.tap(*target.point)
        self._left_editor=target.stamp
        self.advance("seek",detour_round=s["round"],detour_count=count+1,result_page=1)
        self.trace("leave_unowned_search")
        p.pause(.65)
        return True

    def expanded_panel(self,tree):
        p,s=self.phone,self.state
        if (tree is None or getattr(p,"cast_only",False) is not True
                or not s.get("keyword") or s.get("flight")):return
        if s["stage"] in ("seek","field"):
            if s.get("post") or s["candidates"] or s.get("issued_round")==s["round"]:return
        elif s["stage"] in ("results","choose","open","detail"):
            # Results can remain visible underneath. Only a matching active
            # search may offer the sheet's native, reversible fold action.
            if s["stage"] in ("open","detail") and (
                    not s.get("post") or s["post"].get("keyword")!=s["keyword"]):return
            if s["stage"] in ("results","choose") and s.get("post"):return
            h=p.hid.display().height
            if sum(1 for n in ev.visible(tree,self.package)
                   if 0<=bounds(n)[1]<bounds(n)[3]<.16*h and label(n)==s["keyword"]
                   and "-" not in n.get("bounds","") and n.get("showing-hint-text")!="true"
                   and n.get("class","").endswith(("TextView","EditText")))!=1:return
        else:return
        # A custom-drawn scene may have no usable nodes at all. Preserve
        # the ordinary visual fallback unless a native panel was found.
        panel=hid_navigation.collapse_control(p,tree,self.package)
        if not panel or b"search" not in p.focused_component(self.package)[1].lower():return
        kind=self.surface(tree)[1]
        if kind in ("content","overlay"):return panel
        # Some apps leave the previous search focused under the sheet.
        # Only the last query proven to be ours is eligible, never a draft.
        if kind=="editor" and s["stage"] in ("seek","field"):
            previous=self.query_proposal(tree)
            if previous:return panel+(previous,)

    def recover_panel(self,panel,before):
        """A panel can coexist with a fully readable, but obstructed result list."""
        p,s=self.phone,self.state
        # A bounded, distinct intervention. Never renew the ordinary back
        # budget just because the same list rendered again.
        before_search=s["stage"] in ("seek","field")
        resume="seek" if before_search else s["stage"]
        attempt_key=str(s["round"]) if before_search else f'{s["round"]}/list/{s.get("result_page",1)}'
        if ((s.get("collapsed_round")==s["round"] if before_search else s.get("collapsed_list")==attempt_key)
                or s.get("panel_attempts",{}).get(attempt_key,0)>=2):
            raise LinkError("recovery_limit")
        frame=replace(vision.observe(p,self.platform),controls=(),patches=())
        context=dict(trigger="expanded_panel",surface="public_panel",pending=s["stage"],
                     keyword=s["keyword"],control=panel[0],
                     rule="请看当前画面。确认独立面板挡住原搜索界面，且有收起按钮或面板外专用关闭遮罩时可选 ui.collapse。"
                          "遮罩由应用标明关闭用途，文字可能不显示。结合图中面板和边界判断，不能只凭控件名称操作。"
                          "不要选条件、重置或提交，也不要操作下方的内容。画面过渡中可等待，无法确认时暂不操作。")
        choice,args,_=self.ask([ai.COLLAPSE,ai.WAIT],context,frame=frame)
        if self.identity()!=before:raise LinkError("scene_changed")
        attempts=s.setdefault("panel_attempts",{})
        attempts[attempt_key]=attempts.get(attempt_key,0)+1
        self.recovery_choice(context["trigger"],context["surface"],frame,choice,args)
        if choice==ai.WAIT.name:
            p.pause(1)
            return
        try:
            p.renew_window(self.package)
            fresh=p.layout()
        except (LayoutUnavailable,CommandTimeout):raise LinkError("observe") from None
        if self.identity()!=before:raise LinkError("scene_changed")
        if self.expanded_panel(fresh)!=panel:
            self.trace("panel_changed")
            return
        p.tap(*panel[1])
        if before_search:self.advance(resume,collapsed_round=s["round"])
        else:self.advance(resume,collapsed_list=attempt_key)
        self.trace("collapse_panel")
        p.pause(.65)

    def search_back(self,tree):
        p=self.phone
        d=p.hid.display()
        kind,_=hid_navigation.search_bar(tree,self.package,d)
        if kind not in ("results","related"):return None
        if kind=="results" and b"search" not in p.focused_component(self.package)[1].lower():return None
        points=vision._back_points(tree,self.package,d)
        return (kind,next(iter(points))) if len(points)==1 else None

    def previous_list(self,tree):
        """No screenshot. Require an actual back button and our own last query receipt."""
        p,s=self.phone,self.state
        if (tree is None or getattr(p,"cast_only",False) is not True or s["stage"]!="seek"
                or not s["keyword"] or s.get("flight") or s.get("post") or s.get("candidates")
                or s.get("issued_round")==s["round"] or s.get("left_list_round")==s["round"]
                or getattr(p,"_hid_modal_hint",True) or p.keyboard_visible() is not False):return
        nodes,kind=self.surface(tree)
        if (kind!="content" or p.hid.interrupted_view(tree,self.package)
                or any(n.get("class","").endswith(("EditText","AutoCompleteTextView"))
                       or n.get("password")=="true" for n in nodes)):return
        back=self.search_back(tree)
        d=p.hid.display()
        if (not back or back[0]!="results" or back[1][0]>.20*d.width
                or next(obs.covering_sheets(tree,self.package,d),None)):return
        x,y=back[1]
        words=[label(n) for n in nodes if n.get("class","").endswith("TextView")
               and label(n) and n.get("showing-hint-text")!="true" and len(bounds(n))==4
               and x<bounds(n)[0]<bounds(n)[2]<=.83*d.width and bounds(n)[1]<y<bounds(n)[3]
               and bounds(n)[2]-bounds(n)[0]>.18*d.width]
        if len(words)==1 and public_search.prior(self,words[0]):return words[0],back[1]

    def leave_previous_list(self,tree,before):
        p,s=self.phone,self.state
        proof=self.previous_list(tree)
        if not proof:return False
        choice,_,_=self.ask([ai.LEAVE,ai.WAIT],dict(trigger="previous_list_no_image",surface="content",
            keyword=s["keyword"],previous_query=proof[0],
            rule="本帧截图不可用。当前搜索结果页有唯一返回按钮，搜索栏显示上次本机提交的词，"
                 "没有编辑框或可见遮挡。需要新搜索可用 ui.leave 返回一层，也可以等待。不会清空、提交或采用旧内容。"))
        if choice==ai.WAIT.name:raise LinkError("observe")
        if choice!=ai.LEAVE.name or self.identity()!=before or self.previous_list(p.layout())!=proof:
            raise LinkError("scene_changed")
        s["left_list_round"]=s["round"]
        self.trace("recovery",trigger="previous_list_no_image",surface="content",choice=choice)
        p.tap(*proof[1])
        p.pause(.8)
        return True

    def interrupt(self,trigger,*,tree=None,kind=None):
        """On-demand evidence only. Restore the pending stage, not the original batch."""
        public=getattr(self.phone,"public_read",False) is True
        if public:self.phone.public_read=False
        try:
            return self._resolve_interruption(trigger,tree=tree,kind=kind)
        except hid.HidUnavailable as exc:
            # An unpressed approach can fail in the recovery action itself.
            # Keep its history and budget. The next step can re-observe and
            # select a different operation. Never retry an uncertain press.
            if (self.state.get("flight") or str(exc) not in
                    ("pointer_too_far","pointer_stale","refused")):raise
            self.trace("unpressed",trigger=str(exc))
        finally:
            if public:self.phone.public_read=True

    def returned_search(self,tree,before):
        """A confirmed edge dismissal can also leave the first results page."""
        s,p=self.state,self.phone
        if (s["stage"]!="results" or getattr(p,"cast_only",False) is not True
                or not s["keyword"] or s.get("flight") or s.get("post") or s["candidates"]
                or s.get("issued_round")!=s["round"] or s.get("restarted_round")==s["round"]
                or s.get("result_page",1)!=1):return False
        previous=next((r for r in obstacles.history(s) if r["choice"]!=ai.WAIT.name),{})
        if (previous.get("choice")!=ai.OBSTACLE.name or previous.get("surface")!="visual_only"
                or previous.get("action")!="edge_back"):return False
        events=s["events"]
        i=next(i for i,r in enumerate(events) if r is previous)
        if (i+1>=len(events) or events[i+1]["event"]!="dismiss_issued"
                or any(r["event"]!="recovery" or r.get("trigger")!="returned_search"
                       or r.get("choice")!=ai.WAIT.name for r in events[i+2:])):return False
        bottom=hid_navigation.returned_search_row(p,tree,self.package)
        if not bottom:return False
        frame=vision.observe(p,self.platform,toolbar_bottom=bottom)
        context=dict(trigger="returned_search",surface="public_query",pending=s["stage"],keyword=s["keyword"],
                     rule="侧滑退出遮挡时也离开了本轮结果页。当前是搜索栏裁图，系统确认输入框为空，"
                          "可能显示提示词。画面一致时可选 review.search_again 只重新输入原词并搜索。"
                          "不点击历史、推荐或清空按钮。有疑问选择等待。")
        choice,args,_=self.ask([ai.RESEARCH,ai.WAIT],context,frame=frame)
        if self.identity()!=before:raise LinkError("scene_changed")
        self.recovery_choice(context["trigger"],context["surface"],frame,choice,args)
        if choice==ai.WAIT.name:
            p.pause(1)
            return True
        # No input here. The existing writer must acquire a fresh empty field.
        s.pop("issued_round")
        self.advance("field",restarted_round=s["round"])
        self.trace("restore_empty_search")
        return True

    def _resolve_interruption(self,trigger,*,tree=None,kind=None):
        p=self.phone
        s=self.state
        if s.get("flight"):raise LinkError("hid_unknown")
        before=self.identity()
        if tree is None:
            try:
                if trigger=="retained_results" and getattr(p,"cast_only",False) is True:
                    # A retained search may rerank without changing windows.
                    # Invalidate old tiles before reading this recovery scene.
                    p.renew_window(self.package)
                tree=p.layout(timeout=6)
            except (LayoutUnavailable,CommandTimeout):pass
        panel=self.expanded_panel(tree)
        if panel:return self.recover_panel(panel,before)
        # The previous work is already recorded. Dismissing its comments
        # can uncover a second layer (the old detail) rather than the list.
        return_replan=(s["stage"]=="seek" and s.get("restarted_round")==s.get("round",1))
        returning=((s["stage"]=="results" or return_replan) and s.get("return_scope")==before and bool(before)
                   and bool(s.get("works")) and not s.get("post") and not s.get("return_needed")
                   and not s.get("new_query") and getattr(p,"cast_only",False) is True)
        s["attempts"]+=1
        if s["attempts"]>4:
            # A model hold is not a failed post. Yield until the normal
            # pending read succeeds or the scheduled budget expires.
            last=next(obstacles.history(s),{})
            if last.get("choice")==ai.OBSTACLE.name and last.get("action")=="hold":
                raise LinkError("observe")
            if ((last.get("choice")==ai.OBSTACLE.name and last.get("action")=="wait") or
                    (last.get("choice")==ai.WAIT.name and last.get("surface") in ("overlay","visual_only"))):
                # A countdown may span multiple worker turns. Keep the same
                # post and previous press history. One new decision next turn.
                s["attempts"]=3
                raise LinkError("observe")
            if not (returning and self.return_after_layer(tree,last)):
                raise LinkError("recovery_limit")
        if tree is not None:
            try:_,kind=self.surface(tree)
            except LayoutUnavailable:
                # A custom drawn public layer can have no accessibility nodes.
                # Keep screenshot scoping; never infer a safe editor or recipient.
                if p.keyboard_visible() is not False:raise LinkError("protected_editor") from None
                tree=kind=None
        covered=(getattr(p,"cast_only",False) is True and tree is not None
                 and next(obs.covering_sheets(tree,self.package,p.hid.display()),None) is not None)
        if covered and kind=="editor":raise LinkError("protected_editor")
        opaque=(getattr(p,"cast_only",False) is True and s["stage"] in ("results","choose","open","detail")
                and trigger in ("LayoutUnavailable","DialogInterrupted","CommandTimeout")
                and (tree is None or not any(label(n) for n in ev.visible(tree,self.package))))
        if (getattr(p,"cast_only",False) is True and kind not in ("recipient_sheet","editor") and
                (opaque or covered or kind=="overlay" or p._hid_modal_hint or trigger=="DialogInterrupted")):
            # An OEM may put the requested comments themselves in a dialog.
            # Offer grounded reading there, never parse the covered page.
            same_post=bool(s.get("post") and s.get("detail_scope")==before)
            if same_post and s["stage"]=="read" and kind=="overlay" and tree is not None:
                return self.read(layer_tree=tree)
            frame=(vision.observe(p,self.platform,fold_query=s["keyword"])
                   if opaque and s.get("keyword") else vision.observe(p,self.platform))
            context=dict(trigger=trigger,surface="overlay",pending=s["stage"],page=s["page"],
                         obstacle=obstacles.options(s,frame),
                         rule="独立浮层可能遮住了仍然可读的原页面。仅处理遮挡，保留本次目标和进度。")
            offered=[ai.OBSTACLE,ai.WAIT]
            if opaque:
                context.update(surface="visual_only",rule=(
                    "本次没有可用的界面文字结构，请只看截图。仅当浮层确实遮挡搜索结果或原作品时处理。"
                    "若图中有明确的面板底部收起按钮，可选同名关闭动作。不能点搜索框、正文、重置或确认。"
                    "没有遮挡或正在过渡时等待，不要离开正常页面。"))
            if (same_post and s["stage"]=="scroll" and s["comments"]
                    and s["comments"][-1].get("post_ref")==s["post"]["ref"]
                    and (s["page"]<s["pages"] or s.get("retry_scroll"))):
                offered.append(ai.WHEEL)
                context.update(selected=s["post"]["title"][:200],
                    rule="若画面清楚显示浮层本身就是原作品的评论区且没有另一个遮挡，用 ui.scroll 继续原翻页。"
                         "被其他浮层盖住时只处理最上层，不要关闭原评论区。")
            choice,args,_=self.ask(offered,context,frame=frame)
            if self.identity()!=before:
                self.trace("obstacle_changed")
                return
            if choice==ai.WAIT.name:
                self.recovery_choice(trigger,context["surface"],frame,choice,args)
                p.pause(1)
                return
            if choice==ai.WHEEL.name:
                if not vision.same_layer(frame,vision.observe(p,self.platform)):
                    self.trace("obstacle_changed")
                    return
                self.recovery_choice(trigger,"overlay",frame,choice,args)
                return self.scroll_comments()
            return obstacles.handle(self,trigger,context["surface"],frame,args)
        if trigger=="retained_results":
            if tree is None:
                self.trace("query_window_lost")
                raise LinkError("observe")
            candidates=self.retained_results(tree)
            if not candidates and self.recover_query(tree,before):return
            if not candidates:
                if self.leave_previous_search(tree):return
                raise LinkError("existing_editor")
            frame=vision.observe(p,self.platform)
            context=dict(trigger=trigger,keyword=s["keyword"],visible_candidates=len(candidates),
                         preview=[dict(title=r["title"][:50],author=r["author_name"][:40]) for r in candidates],
                         rule="仅当关键词、画面及候选作品一致时沿用列表。重排或加载中选等待。不能再次输入、清空或提交。")
            choice,_,_=self.ask([ai.RESULTS,ai.WAIT],context,frame=frame)
            if self.identity()!=before:raise LinkError("scene_changed")
            if choice==ai.RESULTS.name:
                self.trace("reuse_matching_results")
                public_relocation.remember(self,tree)
                self.offer(candidates)
            else:p.pause(1)
            return
        if kind=="editor":
            if self.returned_search(tree,before):return
            if self.recover_query(tree,before):return
            if self.leave_previous_search(tree):return
            if s["stage"] not in ("seek","field") or "search" not in self.phone.focused_component(self.package)[1].decode().lower():
                raise LinkError("protected_editor")
            if (s["stage"]=="seek" and s.get("keyword") and not s.get("post") and not s.get("flight")
                    and not p._hid_modal_hint and not p.hid.interrupted_view(tree,self.package)
                    and hid_navigation.search_bar(tree,self.package,p.hid.display())[0]=="ready"):
                # The landing page already focused the empty search bar. The
                # normal writer still owns the fresh editor check and input.
                try:p.hid.require_editor(self.package,search=True,_tree=tree)
                except (EditorUnavailable,DraftInUse):raise LinkError("existing_editor") from None
                self.trace("focused_search")
                self.advance("field")
                return
            raise LinkError("existing_editor")
        if public_relocation.recover(self,tree,before,kind):return
        redacted=kind=="recipient_sheet"
        arrow=None
        missing_field=(s["stage"]=="field" and trigger=="EditorUnavailable" and kind=="content"
                       and not s.get("post") and not s.get("flight"))
        if missing_field:
            # Returning from field to seek resets stage attempts, not the
            # number of failed entrances in this search round.
            misses=[e for e in s["events"] if e["event"]=="recovery" and e["stage"]=="field"
                    and e.get("trigger")==trigger and e.get("round",1)==s.get("round",1)]
            if len(misses)>=4:raise LinkError("recovery_limit")
        searching=kind=="content" and (s["stage"]=="seek" or missing_field or returning) and not s.get("post")
        # Exiting an old work at launch must not consume the return budget
        # of each newly completed work in the same search round.
        navigation_scope=self.navigation_scope(returning)
        if (returning and return_replan and searching and isinstance(navigation_scope,list)
                and s.get("resumed_return")!=navigation_scope and
                (vision.comment_close(ev.visible(tree,self.package),p.hid.display()) or self.finished_detail(tree))):
            # A previously scheduled re-search is still on this task's
            # finished item. Preserve the list intent before closing its layers.
            self.advance("results",resumed_return=navigation_scope)
            self.trace("restore_return")
        back=self.search_back(tree) if searching else None
        panel=None
        if (searching and getattr(p,"cast_only",False) is True and not p._hid_modal_hint
                and not s.get("flight") and p.keyboard_visible() is False):
            panel=vision.comment_close(ev.visible(tree,self.package),p.hid.display())
            if panel and s.get("panel_closed_round")==navigation_scope:
                panel=None
        if kind=="content" and (s["stage"] in ("seek","results","restart") or missing_field) and not s.get("post"):
            arrow=ev.anonymous_up(ev.visible(tree,self.package),p.hid.display())
        try:frame=None if redacted else vision.observe(p,self.platform,up=arrow)
        except LayoutUnavailable:
            if searching and back and not panel and not covered and self.leave_previous_list(tree,before):return
            raise LinkError("observe") from None
        # If a previous Back key did nothing on an auxiliary result page,
        # offer a single OS gesture. Never tap an unlabeled header container.
        previous=getattr(self,"_back_attempt",None)
        self._back_attempt=None
        header=None
        if (searching and not (panel or back or arrow or s.get("flight") or p._hid_modal_hint)
                and getattr(p,"cast_only",False) is True and p.keyboard_visible() is False):
            header=ev.query_header(ev.visible(tree,self.package),p.hid.display(),s.get("keyword"))
        stalled=bool(header and previous and previous[:3]==(before,s.get("round",1),header)
                     and vision.same_layer(previous[3],frame))
        choices=[ai.WAIT,ai.LEAVE]
        context=dict(trigger=trigger,surface=kind or "unknown",pending=s["stage"],page=s["page"],
                     rule="只处理当前遮挡。联系人面板已脱敏，只能退出或等待。不要离开选定的原作品。")
        if frame:
            choices.append(ai.RESUME)
            if s["stage"]=="seek" and not s.get("post"):
                context.update(keyword=s["keyword"],rule=(
                    "还没选作品，正在找本次搜索入口。若画面是上次浏览的笔记、视频或其评论，可退出旧页面。"
                    "旧内容不能当成本次结果，当前不是入口时不要选 ui.continue。不能选择联系人、操作用户草稿或互动。"))
            if missing_field:
                context.update(keyword=s["keyword"],rule=(
                    "尚未输入本次搜索词。上一步没找到可输入的空搜索框。请比较画面与本次搜索词。"
                    "旧结果、关联搜索或旧作品不能当成本次结果。若仍是别的公开页面，可以用 ui.leave 或 ui.up 返回一层，"
                    "程序会重新寻找本次搜索入口。画面没有可输入的搜索框时不要选择 ui.continue。不能清除用户草稿。"))
            if returning:
                context.update(keyword=s["keyword"],rule=(
                    "上一作品的阅读结果已经保存，正在返回原搜索列表，当前没有待保留的选中作品。"
                    "看图区分评论面板、已读详情、独立遮挡和搜索列表。若仍是已读作品或其评论，可用 ui.leave "
                    "只退一层。已离开评论但仍是已读详情时可用提供的边缘返回。勿点视频或关联搜索。"
                    "仅在列表已经出现时继续读取，不重复选择没有进展的等待或继续。"))
            if panel:
                context["navigation"]="当前旧评论面板有独立关闭控件。选择 ui.leave 只退出这一层，再继续原搜索。"
            if (not panel and not back and kind=="content" and s["stage"] in ("seek","field") and not s.get("post")
                    and s.get("search_relocated")!=s.get("round",1) and p.keyboard_visible() is False):
                choices.append(ai.FIND_SEARCH)
            if (s["stage"]=="results" and kind=="content" and not s.get("post")
                    and s.get("restarted_round")!=s.get("round",1)):
                choices.append(ai.RESEARCH)
            if (trigger=="no_usable_cards" and kind=="content" and s["stage"]=="results"
                    and not returning and not s.get("post") and not s.get("flight")
                    and not p._hid_modal_hint and getattr(p,"cast_only",False) is True
                    and s["result_page"]<s["result_pages"] and self.matches_query(tree)
                    and p.keyboard_visible() is False):
                choices=[ai.WAIT,ai.MORE]
                last=next(obstacles.history(s),{})
                if last.get("choice")!=ai.RESUME.name:choices.append(ai.RESUME)
                context.update(keyword=s["keyword"],screen=s["result_page"],visible_candidates=0,
                    rule="本屏没有能安全选择的完整候选。看画面判断。如果是本次搜索的列表，"
                         "只有广告、摘要、被裁切或无法定位的卡片，可选 review.more 只翻一屏。"
                         "有遮挡时先处理遮挡。仍在加载时等待。不要重复没有进展的继续或重新提交搜索。")
            if frame.up:choices.append(ai.UP)
            edge_key="edge_results_round" if back and back[0]=="results" else "edge_detail_round"
            # Projection masks the OEM gesture strip. A clipped anonymous
            # icon never becomes tappable. On an old public detail we can
            # still offer OS edge navigation, once, with the toolbar intact.
            edge_only=(searching and arrow and not frame.up and getattr(p,"cast_only",False) is True
                       and arrow[0]<p.hid.display().width/14
                       and p.focused_component(self.package)[1].lower().endswith(b"detailactivity"))
            previous_detail=(returning and searching and not (arrow or back or panel or stalled)
                             and self.finished_detail(tree))
            if (searching and not panel and (back or arrow and arrow==frame.up or edge_only or stalled or previous_detail)
                    and not s.get("flight") and not p._hid_modal_hint
                    and s.get(edge_key)!=navigation_scope and p.keyboard_visible() is False):
                choices.append(ai.EDGE_BACK)
                context["navigation"]=(
                    "如果画面确认是可丢弃的旧详情页或旧搜索结果且没有遮挡，优先用 ui.edge_back 返回。"
                    "仅限返回，不在媒体查看器、横滑内容或其他不确定页面上使用。")
                if edge_only:
                    context["navigation"]="旧作品详情顶栏在投屏遮罩下。确认是未选中的旧笔记或视频且没有弹窗时，可用 ui.edge_back 从系统边缘返回。不能点击遮罩下的图标。"
                if previous_detail:
                    context["navigation"]=("当前详情与已保存的上一作品身份相符，搜索列表仍未出现。"
                        "若已无评论面板或其他遮挡，优先 ui.edge_back 返回原列表。不要点击视频、作者或关联词。")
                if stalled:
                    choices.remove(ai.LEAVE)
                    context["navigation"]=("上一次返回键没有离开当前页。若画面是本次公开查询打开的附加页面，"
                        "没有草稿、弹窗、可横滑媒体或选定的作品，可选 ui.edge_back 返回一层。"
                        "不能操作输入区或点击被遮挡的图标。无法确定就等待或暂存。")
            if back:
                context["toolbar"]="右上角搜索会提交已有查询或关联词。请退出旧页面，不重复搜索或清空原词。"
            existing=self.existing_results(tree) if kind=="content" else []
            if existing:
                choices.append(ai.RESULTS)
                context.update(keyword=s["keyword"],visible_candidates=len(existing))
            if frame.controls:
                choices.append(ai.CLOSE)
            if s["stage"]=="read":choices.append(ai.OPEN)
            if trigger=="unchanged_finished_detail":
                # Already issued the ordinary Back on this exact item.
                # Only wait or select a different, verified exit mechanism.
                choices=[c for c in choices if c in (ai.EDGE_BACK,ai.WAIT)]
                context["navigation"]="已核对仍是刚读完的同一篇作品，普通返回无效。若无遮挡可选 ui.edge_back 退回列表，否则等待。"
            if (s["stage"]=="detail" and kind=="content" and not s.get("relocated") and not s.get("result_origin")
                    and self.app.alternate_card(tree,s["post"])):
                choices.append(ai.RELOCATE)
                context.update(selected=dict(author=s["post"]["author_name"],title=s["post"]["title"][:200]))
        if s["attempts"]>4:
            # No second dismissal, text, resubmission or alternate target.
            choices=[t for t in choices if t in (ai.WAIT,ai.LEAVE,ai.EDGE_BACK,ai.UP)]
        elif frame and getattr(p,"cast_only",False) is True and trigger!="unchanged_finished_detail":
            choices.append(ai.OBSTACLE)
            context["obstacle"]=obstacles.options(s,frame)
        choice,args,_=self.ask(choices,context,frame=frame)
        if choice==ai.OBSTACLE.name:
            if self.identity()!=before:
                self.trace("obstacle_changed")
                return
            return obstacles.handle(self,trigger,kind,frame,args)
        if self.identity()!=before:raise LinkError("scene_changed")
        self.recovery_choice(trigger,kind,frame,choice,args)
        if choice==ai.WAIT.name:
            p.pause(1)
        elif choice==ai.MORE.name:
            # AI released the device. During this recovery a different search
            # can replace the list in the same activity without changing focus.
            current=p.layout()
            if (trigger!="no_usable_cards" or self.surface(current)[1]!="content"
                    or p.keyboard_visible() is not False or not self.matches_query(current)):
                raise LinkError("scene_changed")
            public_search.remember(self,current)
            self.advance("more",candidates=[])
        elif choice==ai.FIND_SEARCH.name:
            s["search_relocated"]=s.get("round",1)
            self.checkpoint()
            token=hid_navigation.RELOCATE.set((self.platform,"search"))
            try:
                hit=hid_navigation.find(p,self.platform,"search")
                p.tap(hit.x,hit.y)
            except LayoutUnavailable:
                raise LinkError("recovery_limit") from None
            finally:hid_navigation.RELOCATE.reset(token)
            self.advance("field")
            p.pause(.8)
        elif choice==ai.RESEARCH.name:
            self.advance("seek",result_page=1,restarted_round=s.get("round",1))
        elif choice==ai.RESULTS.name:
            public_relocation.remember(self,tree)
            self.offer(existing)
        elif choice in (ai.UP.name,ai.EDGE_BACK.name):
            live_tree=p.layout()
            nodes,surface=self.surface(live_tree)
            expected=arrow if choice==ai.EDGE_BACK.name and edge_only else frame.up
            if surface!="content" or (ev.anonymous_up(nodes,p.hid.display()) or ())!=(expected or ()):
                raise LinkError("scene_changed")
            if back and self.search_back(live_tree)!=back:raise LinkError("scene_changed")
            if (previous_detail or trigger=="unchanged_finished_detail") and not self.finished_detail(live_tree):
                raise LinkError("scene_changed")
            if stalled and ev.query_header(nodes,p.hid.display(),s["keyword"])!=header:
                raise LinkError("scene_changed")
            fresh=vision.observe(p,self.platform,up=frame.up)
            if fresh.scope!=frame.scope or fresh.up!=frame.up:raise LinkError("scene_changed")
            if stalled and not vision.same_layer(frame,fresh):raise LinkError("scene_changed")
            if choice==ai.EDGE_BACK.name:
                if p._hid_modal_hint or p.keyboard_visible() is not False:raise LinkError("scene_changed")
                d=p.hid.display()
                s[edge_key]=navigation_scope
                self.checkpoint()
                y=int(.47*d.height)
                p.hid.pointer("drag",0,y,end=(int(.65*d.width),y),ms=310)
            else:
                l,t,r,b=frame.up
                p.tap((l+r)//2,(t+b)//2)
            p.pause(.9)
        elif choice==ai.OPEN.name:
            self.reopen_panel()
        elif choice==ai.RELOCATE.name:
            now=p.layout()
            if self.surface(now)[1]!="content":raise LinkError("scene_changed")
            point=self.app.alternate_card(now,s["post"])
            if not point:raise LinkError("scene_changed")
            s["relocated"]=True
            p.tap(*point)
            p.pause(1.4)
        elif choice==ai.LEAVE.name:
            if panel:
                live,now=self.surface(p.layout())
                if (now!="content" or p.keyboard_visible() is not False or p._hid_modal_hint
                        or vision.comment_close(live,p.hid.display())!=panel):
                    raise LinkError("scene_changed")
                p.tap(*panel)
                s["panel_closed_round"]=navigation_scope
                self.trace("close_previous_panel")
            elif redacted:
                _,now=self.surface(p.layout())
                if now!="recipient_sheet":raise LinkError("scene_changed")
                p.key("ESCAPE")
            else:
                result=vision._act(p,self.platform,frame,{"intent":"leave"})
                if (header and isinstance(result,tuple) and result[-1:] in (("back",),("escape",))
                        and len(frame.sample)==384):
                    stamp=vision.Frame(frame.scope,"",size=frame.size,source_size=frame.source_size,sample=frame.sample)
                    self._back_attempt=(before,s.get("round",1),header,stamp)
            p.pause(.8)
        elif choice==ai.CLOSE.name:
            vision._act(p,self.platform,frame,dict(intent="close",label=args["label"]))
            p.pause(.8)
        if missing_field and choice in (ai.LEAVE.name,ai.UP.name,ai.EDGE_BACK.name):
            self.advance("seek")
        self.checkpoint()

    def navigation_scope(self,returning):
        s=self.state
        turn=s.get("round",1)
        if returning and s.get("works"):
            post=s["works"][-1].get("post",{})
            if post.get("ref") and post.get("platform")==self.platform and post.get("keyword")==s["keyword"]:
                return [turn,post["ref"]]
        return turn

    def finished_detail(self,tree):
        s,p=self.state,self.phone
        if not s.get("works") or getattr(self,"app",None) is None:return False
        post=s["works"][-1].get("post",{})
        if (not post.get("ref") or post.get("keyword")!=s.get("keyword")
                or post.get("platform")!=s["platform"] or not post.get("title") or not post.get("author_name")
                or p._hid_modal_hint or p.keyboard_visible() is not False or s.get("post")
                or s.get("flight") or p.hid.interrupted_view(tree,self.package)
                or vision.comment_close(ev.visible(tree,self.package),p.hid.display())):return False
        try:
            self.app.public_panel(post,tree)
        except (LayoutUnavailable,NoteUnavailable,TargetUnavailable):return False
        return True

    def return_after_layer(self,tree,last):
        """One decision on exposed content, not a new budget for every popup."""
        s,p=self.state,self.phone
        if (tree is None or p._hid_modal_hint or p.keyboard_visible() is not False
                or s.get("return_decision_round")==self.navigation_scope(True)
                or last.get("action") in ("wait","hold")
                or self.surface(tree)[1]!="content"
                or next(obs.covering_sheets(tree,self.package,p.hid.display()),None) is not None
                or vision.comment_close(ev.visible(tree,self.package),p.hid.display())):
            return False
        issued=next((e for e in reversed(s["events"]) if e["event"] in
                     ("dismiss_issued","close_previous_panel","recovery","unpressed","obstacle_changed")),None)
        if (not issued or issued["event"] not in ("dismiss_issued","close_previous_panel")
                or issued["stage"]!=s["stage"] or issued["page"]!=s["page"]
                or issued.get("round",1)!=s.get("round",1) or issued.get("ref")):
            return False
        s["return_decision_round"]=self.navigation_scope(True)
        self.trace("exposed_return")
        return True

    def reopen_panel(self):
        s=self.state
        ref=s.get("post",{}).get("ref")
        if not ref or s.get("reopened_panel")==[ref,s["page"]]:raise LinkError("recovery_limit")
        self.advance("detail",reopened_panel=[ref,s["page"]])

    def leave_previous_search(self,tree):
        """Only the last query issued by this job may be backed out of after a failed transition."""
        s,p=self.state,self.phone
        previous=s.get("previous_keyword")
        if (s["stage"] not in ("seek","field") or not previous or s.get("post")
                or previous==s["keyword"] or s.get("exited_round")==s["round"]
                or b"search" not in p.focused_component(self.package)[1].lower()):return False
        self.identity()
        nodes=ev.visible(tree,self.package)
        if (ev.surface(nodes)!="editor" or p._hid_modal_hint or p.hid.interrupted_view(tree,self.package)):
            return False
        fields=[n for n in nodes if n.get("focused")=="true"
                and n.get("class","").endswith(("EditText","AutoCompleteTextView"))]
        if (len(fields)!=1 or fields[0].get("text")!=previous or fields[0].get("password")=="true"
                or bounds(fields[0])[3]>.25*p.hid.display().height):return False
        p.key("ESCAPE")
        self.advance("seek",exited_round=s["round"])
        p.pause(.6)
        return True

    def restore_post(self):
        """After an actual takeover, prove the original work again before reading or scrolling."""
        s,p=self.state,self.phone
        if not s.get("post") or s.get("restored_ref") or s["stage"] not in ("scroll","read"):return False
        scope=self.identity()
        tree=self.app.require_view(p.layout())
        if self.surface(tree)[1]!="content":return False
        self.app.public_candidates=s["candidates"]
        self.app.public_displayed=s.get("public_displayed")
        try:self.app.public_panel(s["post"],tree)
        except (LayoutUnavailable,TargetUnavailable):return False
        self.advance(s["stage"],detail_scope=scope,restored_ref=True)
        self.trace("resume_original")
        return True

    def consume(self,rows,*,visible_only=False):
        s=self.state
        merged,n=ev.merge(s["comments"],rows,s["post"],s["page"])
        cap=s.get("comment_limit",100)
        total=s.get("total")
        reached_total=type(total) is int and total>0 and len(merged)>=total
        if (not visible_only and s["page"]>1 and n and n==len(rows) and len(merged)==len(s["comments"])
                and getattr(self.phone,"cast_only",False) is True):
            # The next business read contains only known comments. One
            # wheel at a different anchor, never claim an extra page.
            if n>=2 and not reached_total and not s.get("retry_scroll"):
                self.trace("scroll_stalled",count=n)
                self.advance("scroll",retry_scroll=True)
            else:
                self.advance("draft",retry_scroll=False,duplicates=s["duplicates"]+n)
            return
        stage="draft" if visible_only or reached_total or len(merged)>=cap or s["page"]>=s["pages"] or n==len(rows) and n else "scroll"
        completed=s["completed_pages"]+int(len(merged)>len(s["comments"]))
        self.advance(stage,comments=merged[:cap],duplicates=s["duplicates"]+n,completed_pages=completed,
                     retry_scroll=False)

    def read(self,*,layer_tree=None):
        s=self.state
        p=self.phone
        before=self.identity()
        if before!=s["detail_scope"]:raise LinkError("scene_changed")
        tree=self.app.read_panel() if layer_tree is None else layer_tree
        nodes,kind=self.surface(tree)
        if layer_tree is not None and kind!="overlay":
            self.trace("obstacle_changed")
            return
        if kind not in ("content","overlay") or (layer_tree is None and kind=="overlay" and getattr(p,"cast_only",False) is True):
            return self.interrupt("interrupted_read",tree=tree,kind=kind)
        post=s["post"]
        rows=self.app.public_rows(post,tree) if layer_tree is None else []
        d=p.hid.display()
        tokens=ev.fragments(nodes,d)
        # A native list with complete plain text needs no vision request.
        if (kind=="content" and rows and not any(t.kind=="photo" for t in tokens)
                and not any(r.get("depth") and not r.get("parent_id") for r in rows)):
            self.consume(rows)
            return
        frame=vision.observe(p,self.platform,read_words=True,photos=[t.box for t in tokens if t.kind=="photo"])
        if len(tokens)<3 or not any(t.kind=="text" for t in tokens):
            tokens=ev.fragments(nodes,d,frame.words)
        if frame.photos:
            marks=dict(frame.photos)
            tokens=[replace(t,mark=marks.get(t.box,())) if t.kind=="photo" else t for t in tokens]
            tokens=ev.numbered_images(tokens,frame.photos)
        evidence=ev.evidence(tokens,d)
        offered=[ai.WAIT]
        if evidence:offered.append(ai.READ)
        if layer_tree is None:
            offered.extend([ai.END,ai.OPEN])
            if s["page"]<s["pages"]:offered.append(ai.WHEEL)
            if frame.controls:offered.append(ai.CLOSE)
            offered.append(ai.LEAVE)
        context=dict(trigger="incomplete_comments",surface=kind,page=s["page"],pages=s["pages"],
                     post=dict(title=post["title"][:200],author=post["author_name"]),
                     fragments=evidence,
                     task="结合图片匹配本屏可见评论。纯图片可引用图片编号。rows 的上级行序号指此次返回数组的行，首行为1。"
                          "只读实际看见的内容，侧边评论数不代表评论面板已打开，点赞、收藏和转发都不是评论。"
                          "纯表情或图片评论用第三列 photo 编号和简短图意，正文编号填0。头像、视频画面、按钮和底部表情栏不算。"
                          "不要把评论面板自身当成弹窗关闭。若是其他意外请先选择恢复动作。")
        if s["page"]>1 and s["comments"]:
            context["previous_tail"]=[dict(author=(r.get("commenter_name") or "")[:80],
                text=(r.get("text") or "")[:160],image=(r.get("context") or "")[:100] if r.get("image") else "")
                for r in s["comments"][-5:]]
            context["task"]+=" 对照前屏末尾排除确定重叠的行。新回复依赖旧父行时保留父行，由本机合并。"
        if getattr(p,"cast_only",False) is True:
            offered.append(ai.OBSTACLE)
            context["obstacle"]=obstacles.options(s,frame)
        choice,args,items=self.ask(offered,context,frame=frame,tokens=tokens[:len(evidence)])
        if self.identity()!=before:raise LinkError("scene_changed")
        if choice==ai.READ.name:
            self.trace("visual_rows",count=len(items))
            return self.consume(items)
        if choice==ai.END.name:
            self.advance("draft",end_observed=True,retry_scroll=False)
            return
        if choice==ai.WHEEL.name:
            self.advance("scroll",retry_scroll=False)
            return
        if layer_tree is None:
            s["attempts"]+=1
            if s["attempts"]>3:
                if choice==ai.OBSTACLE.name and args.get("action") in ("hold","wait"):
                    obstacles.record(self,"incomplete_comments",kind,args["kind"],args["action"])
                    s["attempts"]=2
                    raise LinkError("observe")
                raise LinkError("recovery_limit")
        if choice==ai.OBSTACLE.name:
            return obstacles.handle(self,"incomplete_comments",kind,frame,args)
        self.recovery_choice("incomplete_comments",kind,frame,choice,args)
        if choice==ai.OPEN.name:self.reopen_panel()
        elif choice==ai.WAIT.name:p.pause(1)
        else:
            vision._act(p,self.platform,frame,dict(intent="leave" if choice==ai.LEAVE.name else "close",
                                                 label=args.get("label")))
            p.pause(.8)

    def launch(self,*,rejoining=False):
        try:
            return self._launch(rejoining=rejoining)
        except hid.HidUnavailable as exc:
            if str(exc)!="task_switcher":raise
        p=self.phone
        point=hid_launcher.task_switcher(p.hid,self.package)
        tools=[ai.HOME,ai.WAIT]
        if point:tools.append(ai.RECENT)
        choice,_,_=self.ask(tools,dict(trigger="launcher_overlay",surface="task_switcher",
            pending=self.state["stage"],target_card_available=bool(point),
            rule="系统最近任务覆盖桌面，未传其他应用信息。有目标卡片时可选原目标，否则回桌面。"))
        self.trace("recovery",trigger="launcher_overlay",surface="task_switcher",choice=choice)
        if choice==ai.WAIT.name:
            p.pause(1)
            return
        hid_launcher.task_switcher(p.hid,self.package,act=point if choice==ai.RECENT.name else "home")
        if choice==ai.RECENT.name:
            if rejoining:
                self.state["reentries"]=self.state.get("reentries",0)+1
                self.trace("restore_app")
            else:self.advance("seek")
            self.launch_deadline=time.monotonic()+4.5
        self.checkpoint()
        p.pause(1.4)

    def _launch(self,*,rejoining=False):
        p=self.phone
        if rejoining:
            # The OS can briefly have no focused surface on a cold launch.
            # Only after a seek failure, spend the remaining launch budget
            # once, before considering another icon press or leaving an app.
            remaining=self.launch_deadline-time.monotonic()
            self.launch_deadline=0
            if (remaining>0 and self.state["stage"]=="seek" and not self.state.get("post")
                    and not self.state.get("flight")):
                p.pause(min(remaining,3))
            current=obs.foreground(p)
            if not current:
                if getattr(p,"cast_only",False) is True and not self.state.get("flight"):
                    # Release the lease while the paired viewer has no focus
                    # proof. Do not send HOME into an unshared activity.
                    raise LinkError("observe")
                raise LinkError("foreground_changed")
            if current[0]==self.package:
                self.identity()
                return
            if self.state.get("reentries",0)>=3:raise LinkError("recovery_limit")
            # A missed desktop selection may leave the previously open public
            # app in front. Only HOME is available, never a tool in that app.
            if current[0] in (human_priority.APPS["xhs"],human_priority.APPS["douyin"]):
                if (self.state["stage"]!="seek" or self.state.get("post") or
                        vision.SENSITIVE.search(current[1].encode()) or p._hid_modal_hint
                        or p.keyboard_visible() is not False):
                    raise LinkError("foreground_changed")
                decision,_,_=self.ask([ai.HOME,ai.WAIT],dict(trigger="launch_missed",
                    surface="other_public_app",pending="seek",
                    rule="系统仍显示另一个公开应用，未读其内容。只允许回桌面寻找原目标，不能切换本次任务平台。"))
                if obs.foreground(p)!=current or p._hid_modal_hint or p.keyboard_visible() is not False:
                    raise LinkError("scene_changed")
                self.trace("recovery",trigger="launch_missed",surface="other_public_app",choice=decision)
                if decision==ai.WAIT.name:
                    p.pause(1)
                    return
            elif hid_launcher.canonical(current)!=hid_launcher.home(p) and not hid_launcher.external_surface(p,current):
                raise LinkError("foreground_changed")
        try:
            p.launch(self.package)
        except hid.HidUnavailable as exc:
            if str(exc)!="foreground_changed":raise
            origin=obs.foreground(p)
            kind=hid_launcher.external_surface(p,origin)
            if not kind:raise
            decision,_,_=self.ask([ai.HOME,ai.WAIT],dict(trigger="unrelated_foreground",
                surface=kind,pending=self.state["stage"],rule="系统确认前台为网页应用，未读取网页。仅可回桌面启动本次平台或等待。"))
            self.trace("recovery",trigger="unrelated_foreground",surface=kind,choice=decision)
            if decision==ai.WAIT.name:
                p.pause(1)
                return
            hid_launcher.open_app(p.hid,self.package,leave_external=origin)
        if not rejoining:self.advance("seek")
        else:
            self.state["reentries"]=self.state.get("reentries",0)+1
            self.trace("restore_app")
        self.launch_deadline=time.monotonic()+4.5
        p.pause(1.6)

    def unpressed_button(self,prepared=None):
        """Only a unique Search button beside the exact, focused query."""
        p,s=self.phone,self.state
        self.identity()
        # A completed physical edit can leave the observer's cached hint in
        # place indefinitely. Invalidate it before the single recovery read.
        if p._hid_modal_hint or p.keyboard_visible() is not False:
            raise LinkError("search_submission_interrupted")
        p.renew_window(self.package)
        tree=p.layout()
        # The result-list classifier may treat the same word as public content.
        # This path still requires a live editor, never a retained result title.
        nodes=ev.visible(tree,self.package)
        if b"search" not in p.focused_component(self.package)[1].lower() or ev.surface(nodes)!="editor":
            raise LinkError("search_submission_interrupted")
        point=hid_navigation.pending_search_button(p,tree,self.package,s["keyword"],
                                                  prepared=prepared,back_points=vision._back_points)
        if not point:raise LinkError("search_submission_interrupted")
        field=next(n for n in nodes if n.get("class","").endswith(("EditText","AutoCompleteTextView")))
        return point,field

    def reconcile_query(self,loss,buttons):
        """Recover only a completed public edit, never a submitted or partial operation."""
        p,s=self.phone,self.state
        cursor=hid_progress.ACTIVE.get()
        if (not isinstance(cursor,Issue) or cursor.job is not self or s.get("flight")!="frame"
                or s["stage"]!="field" or s.get("post") or s.get("unpressed_query")
                or s.get("issued_round")==s["round"] or not self.active()
                or getattr(p,"cast_only",False) is not True or not p.public_read):
            raise HidUncertain
        try:
            self.check_binding()
            p.guard_call(force=True)
            point,field=self.unpressed_button(buttons[0] if len(buttons)==1 else None)
            p.hid.reconcile_search_frame(loss,s["keyword"],field)
        except (LinkError,LayoutUnavailable,CommandError,UserActionRequired,OSError):
            raise HidUncertain from None
        # A crash before advance() leaves the durable frame fence intact.
        cursor.finish()
        return point

    def reconcile_open(self,loss):
        """A late public detail may prove fulfilment. Never reissue the card tap."""
        p,s=self.phone,self.state
        cursor=hid_progress.ACTIVE.get()
        post=s.get("post")
        if (not isinstance(cursor,Issue) or cursor.job is not self or not post or not self.active()
                or getattr(p,"cast_only",False) is not True or s.get("flight")!="tap" or s["stage"]!="open"
                or not post.get("ref") or not post.get("author_name") or not post.get("title")
                or post.get("keyword")!=s["keyword"] or post.get("platform")!=self.platform
                or [r for r in s["candidates"] if r.get("ref")==post["ref"]]!=[post]):
            raise HidUncertain
        try:
            p.pause(.65)
            before=self.identity()
            p.renew_window(self.package)
            tree=self.app.require_view(p.layout())
            if (self.surface(tree)[1]!="content" or p.keyboard_visible() is not False
                    or p._hid_modal_hint or p.hid.interrupted_view(tree,self.package)
                    or next(obs.covering_sheets(tree,self.package,p.hid.display()),None) is not None):
                raise HidUncertain
            self.app.public_candidates=s["candidates"]
            self.app.public_panel(post,tree)
            activity=p.state()["activity"]
            if self.identity()!=before or not self.active():raise HidUncertain
            p.hid.reconcile_open_tap(loss,activity)
        except (LinkError,CommandError,UserActionRequired,OSError,NoteUnavailable,TargetUnavailable):
            raise HidUncertain from None
        cursor.finish()
        self.advance("detail")
        self.trace("open_destination_matched")

    def step(self):
        p,s=self.phone,self.state
        stage=s["stage"]
        platform=self.platform
        if stage in ("open","detail") and s.get("finding"):
            return self.interrupt("selected_result",tree=p.layout())
        if stage=="launch":self.launch()
        elif stage=="seek":
            self.identity()
            hid_navigation.open_target(p,platform,"search")
            self.advance("field",resolved_entry=s.get("reentries",0))
            p.pause(.8)
        elif stage=="field":
            write,buttons=hid_navigation.search_writer(p,platform,s["keyword"])
            try:write()
            except hid.SearchFrameLost as loss:
                buttons=[self.reconcile_query(loss,buttons)]
                self.advance("submit")
                self.trace("search_frame_reconciled")
            else:self.advance("submit")
            try:
                if buttons:p.tap(*buttons[0])
                else:p.key("ENTER")
            except (hid.DialogInterrupted,hid.HidUnavailable) as exc:
                # Only these pre-dispatch refusals can establish non-issuance.
                if (getattr(p,"cast_only",False) is True and not s["flight"] and
                        (isinstance(exc,hid.DialogInterrupted) or str(exc)=="foreground_changed")):
                    s["unpressed_query"]=digest([s["id"],s["round"],s["keyword"],p.owner_stamp,p.state()["touch"]])
                    self.checkpoint()
                raise
            self.advance("results",issued_round=s["round"])
            p.pause(2.1)
        elif stage=="submit":
            # The editor may already contain text. Never type again or press an
            # unaddressed return key after a lost submission.
            if (getattr(p,"cast_only",False) is not True or s["flight"] or s.get("post") or
                    s.get("issued_round")==s["round"] or s.get("unpressed_query")!=
                    digest([s["id"],s["round"],s["keyword"],p.owner_stamp,p.state()["touch"]])):
                raise LinkError("search_submission_interrupted")
            point,_=self.unpressed_button()
            s.pop("unpressed_query")
            self.trace("resume_unpressed_search")
            p.tap(*point)
            self.advance("results",issued_round=s["round"])
            p.pause(2.1)
        elif stage=="return":
            scope=self.identity()
            if s.get("return_scope") and scope!=s["return_scope"]:
                # After a foreground handover only read the current list. Do not
                # navigate away from an unrelated page using an old back action.
                self.advance("seek" if s.get("new_query") else "results",return_needed=False,new_query=False)
                return
            self.app.back()
            self.advance("restart" if s.get("new_query") else "results",return_needed=False)
        elif stage=="restart":
            self.identity()
            self.app.back()
            self.advance("seek",new_query=False)
        elif stage=="more":
            self.identity()
            p.hid.scroll_content()
            self.advance("results",result_page=s["result_page"]+1)
            p.pause(.85)
        elif stage=="results":
            self.identity()
            self.app.position=s.get("result_page",1)
            if platform=="douyin" and self.app.position==1:self.app._video_tab_pending=True
            tree=self.app.read_list()
            candidates=self.candidates()
            if not candidates:
                if (tree is not None and getattr(p,"cast_only",False) is True
                        and not s.get("post") and not s.get("flight")
                        and s.get("result_page",1)<s.get("result_pages",1) and self.matches_query(tree)):
                    return self.interrupt("no_usable_cards",tree=tree)
                raise LayoutUnavailable
            public_search.remember(self,tree)
            public_relocation.remember(self,tree)
            self.offer(candidates)
        elif stage=="choose":
            scope=self.identity()
            if (getattr(p,"cast_only",False) is True and self.app.visible is None
                    and s.get("result_page",1)>1 and not s.get("post") and not s.get("flight")):
                # A suspended choice owns a query, not a stale set of tile
                # coordinates. Rebuild only an unselected, matching list.
                p.renew_window(self.package)
                tree=p.layout()
                if self.surface(tree)[1]!="content":raise LinkError("scene_changed")
                rows=self.existing_results(tree)
                if not rows:raise LinkError("scene_changed")
                self.trace("resume_results")
                public_relocation.remember(self,tree)
                self.offer(rows)
                return
            data=[dict(number=i,title=row["title"][:300],author=row["author_name"],
                       likes=row.get("likes")) for i,row in enumerate(s["candidates"],1)]
            tools=[ai.PICK,ai.SKIP]
            if s.get("result_page",1)<s.get("result_pages",1):tools.append(ai.MORE)
            name,args,post=self.ask(tools,dict(keyword=s["keyword"],candidates=data,
                round=s.get("round",1),screen=s.get("result_page",1),remaining=s.get("posts",1)-s.get("round_count",0),
                recent=[row["post"]["title"][:100] for row in s.get("works",[])[-6:]]))
            if name==ai.SKIP.name:
                s["selection"]=args["reason"]
                self.end_round(args["reason"])
                return
            if self.identity()!=scope:raise LinkError("scene_changed")
            if name==ai.MORE.name:
                self.advance("more")
                return
            if not self.available([post]):raise LinkError("duplicate_selection")
            if getattr(p,"cast_only",False) is True:
                s["result_origin"]=public_relocation.anchor(s,post,scope)
            self.advance("open",post=post,selection=args["reason"],number=args["number"])
        elif stage=="open":
            self.app.position=s.get("result_page",1)
            # After yielding to AI the card can have moved. Resolve the
            # exact reference again without repeating the search.
            self.app.visible=None
            try:self.app.select(SimpleNamespace(item=s["post"],attempt=1),s["post"]["ref"])
            except hid.OpenTapLost as loss:return self.reconcile_open(loss)
            self.advance("detail")
            p.pause(.65)
        elif stage=="detail":
            scope=self.identity()
            tree=self.app.require_view(p.layout())
            _,kind=self.surface(tree)
            if kind!="content":return self.interrupt("detail_overlay",tree=tree)
            self.app.public_candidates=s["candidates"]
            self.app.public_displayed=s.get("public_displayed")
            point,total=self.app.public_panel(s["post"],tree)
            if total==0:
                self.advance("draft",total=0,detail_scope=scope)
                return
            p.tap(*point)
            if getattr(p,"cast_only",False) is True and type(getattr(p,"_touch",None)) is int:
                s["panel_anchor"]=public_sheet.anchor(dict(s,detail_scope=scope),p._touch)
                origin=getattr(p,"_handoff_origin",None)
                s["panel_window"]=origin[1][2] if origin and origin[1][0]==self.package else None
            self.advance("read",detail_scope=scope,total=total)
            p.pause(1)
        elif stage=="read":self.read()
        elif stage=="scroll":
            if self.identity()!=s["detail_scope"]:raise LinkError("scene_changed")
            if p._hid_modal_hint:return self.interrupt("obstructed_scroll")
            self.scroll_comments()
        else:raise LinkError("invalid_stage")

    def scroll_comments(self):
        p,s=self.phone,self.state
        if s.get("retry_scroll"):
            d=p.hid.display()
            p.hid.scroll_content(at=(round(.42*d.width),round(.76*d.height)))
            self.advance("read")
        else:
            p.hid.scroll_content()
            self.advance("read",page=s["page"]+1)
        p.pause(.85)

    def write_drafts(self):
        s=self.state
        if not s["comments"]:
            self.commit_work([])
            return
        rows=[dict(number=i,author=r.get("commenter_name","")[:90],text=r.get("text","")[:490],
                   image_context=r.get("context",""),parent=next((j for j,v in enumerate(s["comments"],1)
                         if v.get("id")==r.get("parent_id")),None)) for i,r in enumerate(s["comments"],1)]
        # Sample each screen in turn for very long threads. Keep original
        # numbers and full sources in the journal, never truncate a reply.
        if len(json.dumps(rows,ensure_ascii=False).encode())>40000:
            pages={}
            for source,row in zip(s["comments"],rows):
                pages.setdefault(source["screen"],[]).append(row)
            rows=[]
            while any(pages.values()):
                for group in pages.values():
                    if group:
                        row=group.pop(0)
                        if len(json.dumps(rows+[row],ensure_ascii=False).encode())<=40000:rows.append(row)
            present={r["number"] for r in rows}
            for row in rows:
                if row["parent"] not in present:row["parent"]=None
        context=dict(profile=reply_context.request_profile(self.profile),title=s["post"]["title"][:400],
                     author=s["post"]["author_name"],limit=s["limit"],comments=rows)
        _,_,drafts=self.ask([ai.DRAFT],context,tokens={row["number"] for row in rows})
        self.commit_work(drafts)

    def resume_empty_search(self,p):
        """After a stopped pre-input failure accept an explicit handback at HOME only."""
        s=self.state
        receipt=s.get("permission_pending")
        if not receipt and s["stage"]=="field" and s["events"]:
            # Pre-upgrade journals could drop the pending token when a
            # window vanished. A recorded navigation is not proof of exit.
            last=s["events"][-1]
            if last["event"]=="interruption" and last.get("reason")=="observe":
                prior=next(obstacles.history(s),{})
                if (prior.get("surface")=="system_request" and prior.get("action") in
                        ("back","escape","edge_back","decline_once")):
                    receipt=prior.get("window")
        after_request=(receipt and receipt!=s.get("returned_permission")
                       and getattr(p,"cast_only",False) is True and not s.get("candidates"))
        if (s["stage"]!="field" or s.get("flight") or s.get("post")
                or s.get("field_reentry")==s.get("round",1) and not after_request or s.get("unpressed_query")
                or s.get("issued_round")==s.get("round",1)):return
        event=next((r for r in reversed(s["events"]) if r["event"]=="recovery"),{})
        unavailable=(event.get("stage")=="field" and event.get("trigger")=="EditorUnavailable"
                     and event.get("round",1)==s.get("round",1))
        # A retained editor can refuse input before a model request exists.
        # Only on explicit handback to the launcher, reopen the original app.
        # The writer still refuses unowned text. Never grant a clear or submit.
        # A hidden system prompt can suspend the very first field read
        # before there has been any model attempt. Only an actual recorded
        # interruption, with the user yielding at HOME, may bridge this gap.
        last=next(iter(reversed(s["events"])),{})
        interrupted=(last.get("event")=="interruption" and last.get("reason")=="observe"
                     and last.get("stage")=="field" and last.get("round",1)==s.get("round",1)
                     and s.get("actions",0)>0)
        retained=(getattr(p,"cast_only",False) is True and (s.get("attempts",0)>0 or interrupted)
                  and s.get("keyword") and not s.get("candidates"))
        if not (unavailable or retained or after_request):return
        origin=obs.foreground(p)
        if human_priority.launcher_surface(p,origin) and not p._hid_modal_hint and p.keyboard_visible() is False:
            if after_request:
                s["returned_permission"]=receipt
                s.pop("permission_pending",None)
            self.advance("launch",field_reentry=s.get("round",1))
            self.trace("resume_before_input")

    def guarded_step(self):
        p,s=self.phone,self.state
        if getattr(p,"cast_only",False) is not True:return self.step()
        # A failed action opened a proven system window. While it still
        # covers this task do not try to type, tap, or switch apps.
        if s.get("permission_pending") and getattr(p,"_handoff_expected",None):
            if obstacles.permission(self):return
            p._handoff_expected=None
            if obstacles.after_request(self)=="wait":
                p._handoff_expected=s["permission_pending"]
                return
        p.public_read=True
        try:
            try:
                if not self.recover_result_entry():self.step()
            finally:
                p.public_read=False
        except (LinkError,hid.HidUnavailable,LayoutUnavailable,EditorUnavailable,CommandTimeout) as exc:
            if s.get("flight"):raise
            if isinstance(exc,(LinkError,hid.HidUnavailable)) and str(exc) not in (
                    "foreground_changed","observe","scene_changed"):raise
            # A full-screen comment sheet may obscure the detail activity
            # even without a network failure. Use the same read-only recovery.
            if s["stage"]=="read" and s.get("panel_anchor") and public_sheet.recover(self):return
            if not obstacles.permission(self):raise
        else:
            s.pop("permission_pending",None)
            p._handoff_expected=None

    def run(self):
        s=self.state
        if s["stage"]=="done":return
        if s.get("flight"):raise LinkError("hid_unknown")
        if "works" not in s:batch.initialize(s)
        returned=s["stage"]=="field" and s["status"] in ("paused","waiting")
        self._resume_read=s["stage"]=="read" and s["status"] in ("paused","waiting","running")
        s.update(status="running",reason="")
        self.checkpoint()
        completed=len(s["history"])
        attempts=0
        while self.active():
            if s["stage"]=="done":return
            try:
                if s["stage"]=="plan":
                    _,_,word=self.ask([ai.QUERY],{})
                    self.advance("launch",keyword=word)
                    continue
                if s["stage"]=="draft":
                    self.write_drafts()
                    if s["stage"] in ("results","return") and self.handoff and self.handoff(urgent=True):
                        self.trace("yield_private")
                        return
                    continue
                if s["stage"]=="next":
                    if self.scheduled and len(s["history"])>completed:return
                    self.plan_next()
                    continue
                with self.device() as p:
                    self._resume_read=False
                    if p is None:continue
                    if returned:
                        returned=False
                        self.resume_empty_search(p)
                    while self.active() and s["stage"] not in ("done","draft","next"):
                        try:
                            previous=s["stage"]
                            recovery=self.experience.pending
                            self.guarded_step()
                            if recovery is not None and recovery is self.experience.pending and previous!=s["stage"]:
                                self.experience.finish(True)
                        except LinkError as exc:
                            if (str(exc)=="scene_changed" and not s["flight"] and self.scheduled
                                    and self.restore_post()):continue
                            if (str(exc)!="foreground_changed" or s["flight"] or
                                    s["stage"] not in ("seek","results","choose","open","detail","read","scroll","more","return","restart")):
                                raise
                            try:
                                self.launch(rejoining=True)
                            except hid.HidUnavailable as blocked:
                                # Access otherwise condenses the reason to hid_unavailable.
                                raise LinkError(str(blocked)) from None
                        except DraftInUse:
                            if getattr(p,"cast_only",False) is True and s["stage"]=="field" and not s.get("flight"):
                                self.interrupt("retained_results")
                                continue
                            if s.get("previous_keyword") and self.leave_previous_search(p.layout()):continue
                            raise LinkError("existing_editor") from None
                        except DraftUncertain:
                            raise LinkError("hid_unknown") from None
                        except (LayoutUnavailable,CommandTimeout,EditorUnavailable,TargetUnavailable,
                                NoteUnavailable,hid.HidUnavailable) as exc:
                            if isinstance(exc,AmbiguousNote):raise LinkError("ambiguous_post") from None
                            if isinstance(exc,hid.HidUnavailable) and str(exc) in (
                                    "pointer_changed","pointer_outside_display","wrong_board","wrong_phone",
                                    "connection_changed","sequence_changed","missing_owner_guard","wrong_app"):
                                raise LinkError(str(exc)) from None
                            if (s["stage"]=="submit" and s.get("unpressed_query") and
                                    isinstance(exc,hid.DialogInterrupted)):
                                self.interrupt("DialogInterrupted",tree=exc.tree)
                                continue
                            if s["stage"] in ("launch","submit"):
                                raise LinkError(str(exc) if isinstance(exc,hid.HidUnavailable)
                                                else "navigation_not_ready") from None
                            if screen.read_screen(p).status!="ready":raise LinkError("locked") from None
                            trigger=str(exc) if isinstance(exc,hid.HidUnavailable) and str(exc) in (
                                "pointer_stale","pointer_too_far","pointer_unavailable") else type(exc).__name__
                            self.interrupt(trigger,tree=getattr(exc,"tree",None))
                        attempts=0
            except (AccessError,LinkError) as exc:
                reason=exc.status if isinstance(exc,AccessError) else str(exc)
                if s["flight"] or reason=="hid_unknown":raise LinkError("hid_unknown") from None
                if (s.get("post") and (s["posts"]>1 or s["rounds"]>1)
                        and reason in ("ambiguous_post","recovery_limit","invalid_decision","scene_changed")):
                    self.commit_work([],reason)
                    continue
                if reason not in RETRY:raise
                attempts+=1
                if attempts<=3:self.trace("interruption",reason=reason)
                if reason=="offline":
                    navigation._reconnect_observer(self.access,self.alias,self.link,self.stop,self.deadline)
                if self.scheduled:raise
                self.stop.wait(min(max(self.deadline-time.monotonic(),0),min(8,.9*2**min(4,attempts-1))))
            except (model.ModelUnavailable,model.ModelTimeout):
                if not self.active():break
                self.trace("provider_unavailable")
                if self.scheduled:raise
                self.stop.wait(min(6,max(0,self.deadline-time.monotonic())))
        if s["stage"]!="done":raise StopRequested


def summary(path,s):
    return dict(status="completed" if s["status"] in {"done","empty"} else
                s["status"] if s["status"] in {"partial","running","waiting"} else "interrupted",
                result=s["status"],stage=s["stage"],reason=s.get("reason",""),
                device=s["device"],platform=s["platform"],path=str(path),
                candidates=len(s.get("offered") or s["candidates"]),total=s.get("total"),
                **batch.totals(s),sent=0,
                model_calls=s["calls"],hid_actions=s["actions"],events=s["events"][-6:])


def command(args):
    """CLI and Skill select exactly one enrolled phone and one public platform."""
    work=Path(args.work_dir)
    alias,platform=args.device,args.app
    if getattr(args,"plan",False):
        from .public_plan import command as plan_command
        return plan_command(args)
    if getattr(args,"enable_plan",False) or getattr(args,"cancel_plan",False):
        return dict(status="failed",reason="plan_required",sent=0)
    folder=public_search.folder(work,alias,platform)
    active=folder/"current"
    lock=Foreground("review",folder)
    stop=Event()
    closed=Event()
    worker=None
    try:
        if args.stop or getattr(args,"status",False):
            if not active.is_file():raise LinkError("nothing_pending")
            key=active.read_text(encoding="ascii")
            if not re.fullmatch("[0-9a-f]{32}",key):raise LinkError("bad_task")
            if not args.stop:
                path=folder/(key+".json")
                current=json.loads(path.read_text(encoding="utf8"))
                if (current["id"],current["device"],current["platform"])!=(key,alias,platform):
                    raise LinkError("bad_task")
                return summary(path,current)
            (folder/(key+".stop")).touch()
            return dict(status="completed",result="stop_requested",sent=0)
        if not lock.try_acquire():raise LinkError("busy")
        access,link=navigation.route(work,alias)
        settings=live.binding(access.binding(alias)["config"],alias)[0]
        config=model.load_settings(work)
        model.require_social_private(config)
        profile=reply_context.resolve(work,settings)
        scope=signature(settings,link,profile,config,platform)
        local_decision=getattr(args,"codex",False)
        if local_decision:
            from .codex_session import local
            scope=digest([scope,"codex_session",config.allow_private])
            provider=local(work,config,platform,lambda:not stop.is_set() and time.time()<s["until"])
        if args.resume:
            if args.goal or args.keyword or not active.exists():raise LinkError("no_matching_plan")
            key=active.read_text(encoding="ascii")
            if not re.fullmatch("[0-9a-f]{32}",key):raise LinkError("bad_task")
            path=folder/(key+".json")
            s=json.loads(path.read_text(encoding="utf8"))
            if ((s["version"],s["id"],s["device"],s["platform"],s["scope"])!=(1,key,alias,platform,scope)
                    or s["status"] in TERMINAL or s["flight"] or s["until"]<=time.time()):
                raise LinkError("not_resumable")
        else:
            s=new_task(alias,platform,args.goal or "",args.keyword,args.pages,args.drafts,args.seconds,scope,
                       posts=getattr(args,"posts",1),rounds=1 if getattr(args,"rounds",None) is None else args.rounds,
                       result_pages=getattr(args,"result_pages",1),comments=getattr(args,"comments",100))
            key=s["id"]
            path=folder/(key+".json")
            if not (folder/"last-query").exists():
                s["previous_review"]=public_search.current(folder)
            save(path,s)
            active.write_text(key,encoding="ascii")
        signal=folder/(key+".stop")
        def monitor():
            while not closed.wait(.25):
                if signal.exists():stop.set();return
        if signal.exists():stop.set()
        worker=Thread(target=monitor,daemon=True)
        worker.start()
        if not local_decision:
            provider=model.create_provider(work,config,active=lambda:not stop.is_set() and time.time()<s["until"])
        job=Review(work,path,s,access,link,settings,profile,config,provider,stop)
        try:
            job.run()
        except (AccessError,LinkError,StopRequested,orchestrator.Stopped,orchestrator.Invalid,
                model.ModelCancelled,model.ModelInvalid,model.ModelUnavailable,model.ModelTimeout,
                UserActionRequired,CommandError,BudgetExpired,templates.RequestError,
                runtime.DeviceMismatch,OSError,ValueError,KeyboardInterrupt) as exc:
            reason=(exc.status if isinstance(exc,AccessError) else
                    str(exc) if isinstance(exc,LinkError) else type(exc).__name__)
            uncertain=s["flight"] or reason=="hid_unknown" or isinstance(exc,HidUncertain)
            s["status"]=("uncertain" if uncertain else "cancelled" if stop.is_set() or isinstance(exc,KeyboardInterrupt)
                         else "expired" if not job.active() else "paused")
            s["reason"]=reason
        save(path,s)
        return summary(path,s)
    except (LinkError,KeyError,TypeError,OSError,ValueError,sqlite3.Error,templates.RequestError,
            live.DeviceNotConfigured,model.ModelUnavailable,reply_context.ConfigurationError) as exc:
        return dict(status="failed",reason=str(exc) if isinstance(exc,LinkError) else type(exc).__name__,sent=0)
    finally:
        closed.set()
        if worker:worker.join(timeout=.6)
        lock.release()
