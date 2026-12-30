"""Recovery options bound to one observation of a public, read-only task."""
import time
from . import public_decisions as ai, visual_interruptions as vision
from ..device import hid_control as hid
from ..device.android import LayoutUnavailable
from ..device.ble_navigation import LinkError
from ..device.hid_progress import digest


def last_read(s):
    """A confirmed business read separates two visits to the list in one round."""
    if s.get("post") or s["stage"] not in ("results","choose","seek","more","return"):return None
    for work in reversed(s.get("works",())):
        if not work.get("failure") and work.get("completed_pages",0)>0:
            return work["post"]["ref"]
    return None


def history(s):
    anchor=last_read(s)
    for row in reversed(s["events"]):
        if (row["event"]=="recovery" and row["stage"]==s["stage"] and row["page"]==s["page"]
                and row.get("after_work",anchor)==anchor
                and row.get("ref")==s.get("post",{}).get("ref") and row.get("round",1)==s.get("round",1)):
            yield row


def options(s,frame):
    """Names are a classification vocabulary, never match rules for screen text."""
    previous=list(history(s))
    used={r.get("action") for r in previous}
    actions=["wait","hold"]
    if "escape" not in used:actions.append("escape")
    if "back" not in used:actions.append("back")
    if (s["stage"] in ("results","choose") and not s.get("post") and not s.get("flight")
            and frame.sheet_edge and frame.fold_query and frame.fold_query==s.get("keyword")
            and len(frame.sample)==384 and "edge_back" not in used):
        actions.append("edge_back")
    for label,point in frame.controls:
        if (not any("point" in r and max(abs(x-y) for x,y in zip(r["point"],point))<=8
                    for r in previous)):
            actions.append(label)
    guidance=("已检测到原搜索词和独立面板下边缘。看图确认面板挡住列表且没有明确关闭按钮时，"
              "优先用 edge_back 做一次系统侧滑返回。正常列表、普通作品或无法确认时不要侧滑。"
              if "edge_back" in actions else "")
    return dict(kinds=["ad","notice","drawn","other"],actions=actions,
        policy="只在意外遮挡时用 ui.obstacle。根据图片判断实际作用，不按广告词或控件名称猜测。"
               "倒计时、加载中或会自行消失优先 wait。清晰可见的关闭符号或纯跳过控件可选对应 action。"
               "没有安全点击目标且仅需退出浮层时可用 escape 或 back，勿退出原作品或评论区。"
               "禁止点广告、下载、购买、授权、更新、发送、跳转或操作底层。需要本人选择或证据不足选 hold。"+guidance)


def record(job,trigger,surface,kind,action,**params):
    job.experience.record(job.state["stage"],trigger,surface,ai.OBSTACLE.name)
    job.trace("recovery",trigger=trigger,surface=surface,choice=ai.OBSTACLE.name,
              kind=kind,action=action,**params)


def handle(job,trigger,surface,frame,args):
    p,s=job.phone,job.state
    action,kind=args["action"],args["kind"]
    allowed=options(s,frame)
    if (s.get("flight") or action not in allowed["actions"] or kind not in allowed["kinds"]
            or getattr(p,"cast_only",False) is not True):raise LinkError("option_not_offered")
    point=dict(frame.controls).get(action)
    record(job,trigger,surface or "unknown",kind,action,**({"point":list(point)} if point else {}))
    if action=="hold":raise LinkError("observe")
    if action=="wait":
        p.pause(1.5)
        return
    try:
        if point:
            vision._act(p,job.platform,frame,dict(intent="close",label=action))
        else:
            fresh=(vision.observe(p,job.platform,fold_query=frame.fold_query)
                   if action=="edge_back" else vision.observe(p,job.platform))
            if not vision.same_layer(frame,fresh):raise LinkError("scene_changed")
            if action=="edge_back":
                if (not fresh.sheet_edge or abs(frame.sheet_edge-fresh.sheet_edge)>6
                        or fresh.fold_query!=frame.fold_query or b"search" not in fresh.scope[1].lower()
                        or p.keyboard_visible() is not False):
                    raise LinkError("scene_changed")
                d=p.hid.display()
                y=int(.47*d.height)
                p.hid.pointer("drag",0,y,end=(int(.65*d.width),y),ms=310)
            elif action=="escape":p.hid.key("ESCAPE")
            elif action=="back":p.hid.key("BACK")
            else:raise LinkError("option_not_offered")
    except LinkError as exc:
        if s.get("flight") or str(exc)!="scene_changed":raise
        job.trace("obstacle_changed")
        return
    except hid.HidUnavailable as exc:
        if str(exc)!="consumer_unavailable" or s.get("flight"):raise
        job.trace("unpressed",trigger=str(exc))
        return
    job.trace("dismiss_issued",kind=kind)
    p.pause(.75)


def authorize_camera_refusal(job):
    """Local operator only, never a model tool, plan field or persistent permission.

    Bind to the just completed HID tap from an expressly authorised camera test.
    A new action, device handover or worker restart consumes the opportunity.
    """
    p=job.phone
    if (getattr(p,"cast_only",False) is not True or not p._handoff_origin
            or p._handoff_origin[1][0]!=job.package or job.state.get("flight")
            or getattr(p,"_handoff_action",None)!="tap"):
        raise LinkError("missing_source")
    job._camera_once=(p,p._handoff_origin,job.state["id"],job.alias,job.package,time.monotonic()+80)


def refusal_current(job,grant,proof):
    p=job.phone
    if not grant or grant[0] is not p or p._handoff_origin is not grant[1]:return False
    return (grant[2:5]==(job.state["id"],job.alias,job.package) and time.monotonic()<grant[5]
            and grant[1][1]==(*proof[:3],*proof[5:10]) and p.owner_stamp==proof[9])


def after_request(job):
    """Try the viewer's local notice proof before an opt-in USB observation."""
    from ..device import usb_return
    p,s=job.phone,job.state
    token=s.get("permission_pending")
    if (not token or s.get("flight") or s.get("post") or getattr(p,"cast_only",False) is not True
            or s["stage"] not in ("field","seek") or s.get("permission_return_attempt")==token):return
    event=next(history(s),{})
    if (event.get("window")!=token or event.get("surface")!="system_request" or
            event.get("action")!="decline_once"):return
    latest=next((e for e in reversed(s["events"]) if e["event"]!="interruption"),{})
    if latest.get("event")!="dismiss_issued" or latest.get("kind")!="request":return
    if "request_return" in p.state():
        before=p.request_notice(job.package,token)
        if not before or vision.SENSITIVE.search(before[-1].encode()):raise LinkError("observe")
        def verify():
            hid.guard(p)
            if not job.active() or p.request_notice(job.package,token,fresh=True)!=before:
                raise LinkError("scene_changed")
        return notice_decision(job,token,verify)
    if not usb_return.enabled() or p.state().get("focus_gap")!="missing_source":return
    import base64
    port=usb_return.bind(p)
    if not port:return
    before=usb_return.scope(p,job.package,port)
    if vision.SENSITIVE.search(before[0][1].encode()):raise LinkError("protected_screen")
    def verify():
        hid.guard(p)
        if not job.active() or usb_return.scope(p,job.package,port)!=before:raise LinkError("scene_changed")
    png=port.run(("exec-out","screencap","-p"),p.control).output
    verify()
    try:size,jpeg,_,_=vision._pixels(png,min(5,p.control.remaining()))
    except TimeoutError:raise LinkError("observe") from None
    if tuple(size)!=before[-2:]:raise LinkError("display_changed")
    frame=vision.Frame(before,"data:image/jpeg;base64,"+base64.b64encode(jpeg).decode("ascii"),size=size)
    return notice_decision(job,token,verify,frame)


def notice_decision(job,token,verify,frame=None):
    p,s=job.phone,job.state
    evidence=("投屏检测到原应用唯一前台窗口有相机权限未开启提示，仍无相机权限，没有输入框。"
              "无系统框，不提供页面文字或图片。可以选择 edge_back 返回文字搜索。"
              if frame is None else
              "已拒绝系统相机权限，当前是原应用自己的页面。若画面明确显示功能因权限未开而不可用，"
              "且有返回入口、没有草稿，可用 edge_back 退出这一层以继续原来的文字搜索。")
    _,args,_=job.ask([ai.OBSTACLE],dict(trigger="app_after_request",surface="permission_return",
        pending=s["stage"],obstacle=dict(kinds=["notice"],actions=["edge_back","hold","wait"],
        policy=evidence+"不能点开启、授权、拍摄或相册。已经回到搜索页时等待，其他页面或不确定时暂存。")),frame=frame)
    verify()
    action=args["action"]
    if action=="wait":
        if s.get("permission_return_wait")==token:raise LinkError("observe")
        s["permission_return_wait"]=token
        job.checkpoint()
        p.pause(1)
        return "wait"
    s["permission_return_attempt"]=token
    record(job,"app_after_request","permission_return","notice",action,
           evidence="cast_notice" if frame is None else "usb_view")
    if action!="edge_back":raise LinkError("observe")
    p.hid.leave_request_notice(verify)
    job.trace("leave_request_notice")
    p.pause(1)


def permission(job):
    """Only non-accepting navigation on one proven system window."""
    p,s=job.phone,job.state
    if (getattr(p,"cast_only",False) is not True or s.get("flight") or not s.get("actions")
            or s["stage"] in ("plan","launch","draft","done","next")):return False
    proof=p.permission_window(job.package,fresh=True)
    if not proof:return False
    if vision.SENSITIVE.search(proof[1].encode()):raise LinkError("protected_screen")
    key=digest(proof)
    prior=[e for e in history(s) if e["surface"]=="system_request"]
    used={e.get("action") for e in prior if e.get("window")==key}
    grant=getattr(job,"_camera_once",None)
    rect=p.plain_negative(proof) if refusal_current(job,grant,proof) else None
    if (len(prior)>=3 and not rect or used.intersection(("hold","edge_back","decline_once"))):
        raise LinkError("observe")
    settings=len(proof)==11 and proof[-1]=="settings"
    kind="settings" if settings else "request"
    trigger="app_settings" if settings else "permission_window"
    message=("本次应用操作跳到系统应用设置页。不要更改设置。" if settings else
             "投屏确认所选应用触发了系统运行时权限请求。不要授予权限。")
    if rect:
        leave="decline_once"
    elif len(proof)==10:
        if "escape" in used:raise LinkError("observe")
        leave="escape"
    elif "back" in used:
        if settings:raise LinkError("observe")
        leave="edge_back"
    else:leave="back"
    method={"escape":"键盘退出","back":"系统返回键","edge_back":"仍是同一授权框，系统返回键未能退出。可用系统边缘返回手势",
            "decline_once":"用户已单独授权本次相机测试。手机本机区分了普通拒绝和永久拒绝，只能选择普通拒绝一次"}[leave]
    opts=dict(kinds=[kind],actions=["wait",leave,"hold"],
              policy=message+"未提供系统页面图文。公开浏览不需要额外权限，可选择 "+leave+"（"+method+"）退出并接续原任务。"
                     "需要用户决定时 hold，正在切换时 wait。")
    s["permission_pending"]=key
    p._handoff_expected=key
    job.checkpoint()
    _,args,_=job.ask([ai.OBSTACLE],dict(trigger=trigger,surface="system_request",
                                         pending=s["stage"],obstacle=opts))
    if p.permission_window(job.package,fresh=True)!=proof:
        job.trace("obstacle_changed")
        return True
    action=args["action"]
    record(job,trigger,"system_request",kind,action,window=key)
    if action=="hold":raise LinkError("observe")
    if action=="wait":p.pause(1.5)
    elif action==leave:
        try:
            if leave=="decline_once":
                job._camera_once=None
                p.hid.decline_camera(proof,rect,lambda:refusal_current(job,grant,proof) and job.active())
            elif leave=="escape":p.hid.dismiss_request(proof)
            else:p.hid.dismiss_request(proof,method=leave)
        except hid.HidUnavailable as exc:
            if str(exc)!="consumer_unavailable" or s.get("flight") or leave!="back":raise
            job.trace("unpressed",trigger="consumer_unavailable")
            return True
        except LayoutUnavailable:
            if s.get("flight"):raise
            job.trace("obstacle_changed")
            return True
        job.trace("dismiss_issued",kind=kind)
        p.pause(.8)
    else:raise LinkError("option_not_offered")
    return True
