"""Read newly arrived XHS private messages without visiting user profiles."""
from dataclasses import dataclass
import hashlib
import re

from . import social_private_native as native
from .social_private_view import XHS, inbox_rows, nodes, viewport
from .forward import valid_recipient
from ..device.views import label, bounds, centre
from ..publishing import TargetUnavailable


def token(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class Arrival:
    name:str
    unread:int
    preview:str
    point:tuple

    @property
    def thread(self):
        # Local queue key only, never a platform account ID or a permission.
        return "xhs-inbox-"+token(self.name)

    @property
    def digest(self):
        return token(self.preview)


def arrivals(tree):
    parts=native.inbox_parts(tree,XHS)
    if not parts:raise TargetUnavailable
    container,title,w,h=parts
    if not any(label(n)=="消息" and centre(n)[1]<.18*h for n in nodes(tree,XHS)):
        raise TargetUnavailable
    rows={}
    for row in container.findall("node"):
        n=title(row)
        if n is not None and valid_recipient(label(n)):
            rows.setdefault(label(n),[]).append((row,n))
    if not rows:return []
    selected=inbox_rows(tree,list(rows),XHS)
    result=[]
    for entry in selected:
        if not entry.unread or len(rows[entry.name])!=1:continue
        row,n=rows[entry.name][0]
        if entry.name in {"互动消息","赞和收藏","评论和@","新的关注","系统通知","消息通知",
                          "陌生人消息","群聊","群聊消息","私信请求","消息请求","小红书官方账号"}:continue
        if any(native.cls(v)=="Button" or label(v) in {"群聊","群主","群通知","官方通知","服务通知"}
               for v in row.iter("node")):continue
        preview=[v for v in row.iter("node") if native.cls(v)=="TextView" and label(v)
                 and v.get("package")==XHS.package and native.valid_box(v)
                 and centre(v)[1]>bounds(n)[3] and .12*w<bounds(v)[0]<.38*w]
        if len(preview)!=1:continue
        result.append(Arrival(entry.name,entry.unread,label(preview[0]).strip(),entry.point))
    return result


def baseline(tree):
    return {a.thread:[a.unread,a.digest] for a in arrivals(tree)}


def changed(entry,initial):
    previous=initial.get(entry.thread)
    return previous is None or entry.unread>previous[0] or entry.digest!=previous[1]


def require_direct(tree):
    _,h=viewport(tree)
    if any(centre(n)[1]<.18*h and (label(n) in {"群聊设置","群聊信息","群成员","群公告"}
            or re.search(r"[（(]\d+[）)]$",label(n))) for n in nodes(tree,XHS)):
        raise TargetUnavailable


def verify_turn(tree,entry,*,own_draft=None):
    # A list row nominates a chat. Require its own header, direct conversation
    # structure, and the incoming bubble corresponding to the list preview.
    require_direct(tree)
    rows,editor=native.observed_rows(tree,entry.name,XHS)
    if not rows:raise TargetUnavailable
    if own_draft:
        if editor.get("text")!=own_draft:raise TargetUnavailable
    elif native.editor_busy(editor,XHS):raise TargetUnavailable
    last=rows[-1]
    if last.get("actor")!="customer" or last.get("truncated"):raise TargetUnavailable
    text=last.get("text","").strip()
    def norm(value):return "".join(value.split())
    a,b=norm(entry.preview),norm(text)
    if last.get("kind")=="text":
        prefix=a.removesuffix("…").removesuffix("...")
        if not b or (a!=b and not (len(prefix)>=8 and a!=prefix and b.startswith(prefix))):
            raise TargetUnavailable
    elif last.get("kind")=="image":
        if b=="图片" and not last.get("sticker") and a in {"[表情]","[表情包]"}:
            raise TargetUnavailable
        if not last.get("preview_rect") or a not in {"[图片]","[表情]","[表情包]",b}:raise TargetUnavailable
    elif last.get("kind")=="file":
        # A named native document may only enter the held-attachment path.
        # Don't infer it from a filename, thumbnail or abbreviated preview.
        if (own_draft or not text or entry.preview!=text or text.startswith(("我发送：","我发送:"))
                or "point" in last or "preview_rect" in last):raise TargetUnavailable
    elif last.get("kind")=="post":
        if not b or not (b in a or a in {"[笔记]","[分享笔记]"}):raise TargetUnavailable
    else:raise TargetUnavailable
    return rows
