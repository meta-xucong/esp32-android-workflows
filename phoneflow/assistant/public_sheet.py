"""An already opened public comment sheet with no Activity reported by casting.

An optional bound observer provides evidence only. The decision here cannot
tap, dismiss, submit, open a different post or grant a permission.
"""
import base64
import time
from types import SimpleNamespace

from . import public_decisions as ai, public_evidence as ev, visual_interruptions as vision
from ..device import hid_control as hid, usb_return
from ..device.ble_navigation import LinkError
from ..device.commands import CommandError
from ..device.hid_progress import digest


def anchor(s, touch):
    return digest([s["post"]["ref"],s["detail_scope"],s["page"],touch])


def scope(job,port):
    if port is None:
        return job.phone.sheet_scope(job.package,job.state.get("panel_window"))
    return usb_return.sheet(job.phone,job.package,port)


def waiting_frame(s):
    """A wait is not a read. Permit one delayed comparison on this same sheet."""
    if s.get("sheet_attempt")!=s["panel_anchor"]:return None
    wait=s.get("sheet_wait")
    if (isinstance(wait,dict) and wait.get("anchor")==s["panel_anchor"]
            and type(wait.get("after")) in (int,float) and time.time()>=wait["after"]
            and isinstance(wait.get("evidence"),str) and isinstance(wait.get("window"),str)):
        return wait
    # Older pending journals recorded only the attempt. Require the exact
    # observation failure after opening a first, still unread sheet. No
    # ambiguous action, successful read or interrupted submit can migrate.
    if ("sheet_wait" not in s and s.get("page")==1 and s.get("completed_pages")==0
            and not s.get("comments") and not s.get("drafts")):
        for i,e in enumerate(reversed(s.get("events",()))):
            if e.get("stage")!="read":break
            if i and e.get("event")=="comment_window":return {}
            if e.get("event")!="interruption" or e.get("reason")!="observe":break
    raise LinkError("observe")


def image_rows(job, port, before, wait=None):
    p,s=job.phone,job.state
    def verify():
        hid.guard(p)
        if not job.active() or scope(job,port)!=before:raise LinkError("observe")
    window=digest(repr(before))
    if wait and wait["window"]!=window:raise LinkError("observe")
    png=(p._read("SHEET "+job.package) if port is None else
         port.run(("exec-out","screencap","-p"),p.control).output)
    verify()
    words,regions=[],{}
    try:
        size,jpeg,_,_=vision._pixels(png,min(5,p.control.remaining()),words=words,regions=regions)
    except TimeoutError:raise LinkError("observe") from None
    if tuple(size)!=before[3:5]:raise LinkError("display_changed")
    d=SimpleNamespace(width=size[0],height=size[1])
    tokens=ev.numbered_images(ev.fragments([],d,words),regions.items())
    evidence=ev.evidence(tokens,d)
    if not evidence or (wait and wait["evidence"]==digest(evidence)):
        if wait is not None:s["sheet_wait"]=None
        raise LinkError("observe")
    frame=vision.Frame(before,"data:image/jpeg;base64,"+base64.b64encode(jpeg).decode("ascii"),size=size)
    post=s["post"]
    choice,_,items=job.ask([ai.READ,ai.WAIT],dict(
        trigger="comment_window",surface="overlay",fragments=evidence,page=s["page"],pages=s["pages"],
        post=dict(title=post["title"][:200],author=post["author_name"]),
        task="只读原作品的公开评论，片段末两列是中心位置的屏幕百分比。昵称不清可填0。"
             "纯表情或图片评论请填[昵称编号,0,对应的photo编号,0,图意简述]，不用虚构文字。"
             "头像、视频、推荐词、面板标题、输入提示、底部快捷表情与操作按钮均不算评论。没有可对应片段或不确定时等待。"),
        frame=frame,tokens=tokens[:len(evidence)])
    s["sheet_wait"]=None
    verify()
    if choice!=ai.READ.name or not items:
        s["sheet_attempt"]=s["panel_anchor"]
        if wait is None:
            s["sheet_wait"]=dict(anchor=s["panel_anchor"],window=window,
                                 evidence=digest(evidence),after=time.time()+6)
        raise LinkError("observe")
    return items


def recover(job):
    p,s=job.phone,job.state
    if (not job.scheduled or getattr(p,"cast_only",False) is not True or s["stage"]!="read"
            or s.get("flight") or s.get("permission_pending") or not s.get("post")
            or not s.get("detail_scope") or not s.get("panel_anchor")):return False
    v=p.state()
    if v.get("focus_gap")!="missing_source" or v["package"]:return False
    # A missing source is neither a handback nor evidence of a human touch.
    # Do not let a generic foreground poll change the owner stamp.
    if s["panel_anchor"]!=anchor(s,v["touch"]):raise LinkError("observe")
    wait=waiting_frame(s)
    try:
        port=None
        if "public_sheet" not in v:
            if not usb_return.comment_view():raise LinkError("observe")
            port=usb_return.bind(p)
            if not port:raise LinkError("observe")
        before=scope(job,port)
        activity=before[0][1]
        if (s["detail_scope"]!=digest(["0",activity,before[2]]) or before[1]!=v["touch"]
                or vision.SENSITIVE.search(activity.encode())):raise LinkError("observe")
        job.trace("comment_window")
        rows=image_rows(job,port,before,wait)
    except CommandError:
        raise LinkError("observe") from None
    s["sheet_attempt"]=s["panel_anchor"]
    job.consume(rows,visible_only=True)
    job.trace("visual_rows",count=len(rows),observer="usb_read_only" if port else "cast_sheet")
    return True
