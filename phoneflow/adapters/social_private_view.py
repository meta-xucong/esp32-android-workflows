"""Read-only candidate contracts for independent social platform messages.

No publish action or registry entry until real message-list and conversation
view structures have been observed. A semantic badge is not a message body.
Never infer a sender from left/right position alone, or open a fuzzy match.
"""
from dataclasses import dataclass
import re

from ..device.views import bounds, centre, label, size
from ..publishing import TargetUnavailable, unique
from .forward import clickable, valid_recipient

@dataclass(frozen=True)
class ViewSpec:
    package: str
    heading: str
    sender_markers: tuple[tuple[str,str], ...]

DOUYIN=ViewSpec("com.ss.android.ugc.aweme","消息",(("对方发送：","customer"),("我发送：","operator")))
# A hypothesis for validation, not proven XHS layout. No live registered action.
XHS=ViewSpec("com.xingin.xhs","消息",(("对方发送：","customer"),("我发送：","operator")))
_BADGE = re.compile(r"(?:有)?([1-9][0-9]{0,3})条未读(?:消息)?")


def nodes(root,spec):
    return [n for n in root.iter("node") if n.get("package") == spec.package and len(bounds(n)) == 4]


def viewport(root):
    try:w,h=size(root)
    except (AttributeError,ValueError,TypeError):raise TargetUnavailable from None
    if not (w > 0 and h > 0):
        raise TargetUnavailable
    return w, h


def unread_count(row,spec):
    # A standalone numeric badge could be a timestamp, a group size, or a
    # like count. Only an explicit unread-message accessibility description
    # is a candidate; absence is unknown, not zero.
    values = set()
    for n in nodes(row,spec):
        if m := _BADGE.fullmatch(n.get("content-desc", "").strip()):
            values.add(int(m[1]))
    if len(values) > 1:raise TargetUnavailable
    return next(iter(values)) if values else None


@dataclass(frozen=True)
class InboxRow:
    name: str
    unread: int | None
    point: tuple[int, int]


def inbox_rows(root, allowed,spec):
    """Read candidate rows only on a positively identified message tab.

    A private share-picker, notification panel, public comments, duplicate
    nickname, and non-allowlisted contact must never become a send target.
    """
    if not isinstance(allowed,(set,list,tuple)) or not allowed or not all(valid_recipient(n) for n in allowed):
        raise TargetUnavailable
    w,h=viewport(root); visible=nodes(root,spec)
    # Real Douyin keeps its inbox accessibility tree behind the chat overlay.
    # Never classify the hidden inbox as visible when a composer exists.
    if any(n.get("class", "").endswith("EditText") and bounds(n)[1] > .36*h for n in visible):
        raise TargetUnavailable
    if any(label(n) in {"分享给","分享链接","确认分享"} for n in visible):raise TargetUnavailable
    unique(n for n in visible if label(n)==spec.heading and centre(n)[1]<.18*h)
    # Deliberately recognize only a bounded native conversation list, never an
    # arbitrary aggregate of visible screen labels. Real app variants require
    # captured fixtures before the action is opened to users.
    from .social_private_native import inbox as native_inbox
    real = native_inbox(root, allowed, spec)
    if real is not None:
        return real
    container=unique(n for n in visible if n.get("class","").endswith("RecyclerView")
        and bounds(n)[1]>.08*h and bounds(n)[3]<.98*h and bounds(n)[2]-bounds(n)[0]>.8*w)
    candidates={name:[] for name in set(allowed)}
    for n in container.findall("node"):
        if not clickable(n,spec.package):continue
        l,t,r,b=bounds(n)
        if not(l<.15*w and r>.85*w and .025*h<=b-t<=.20*h):continue
        labels={label(child) for child in nodes(n,spec) if child.get("class","").endswith("TextView")}
        # Exact title must be the first visible textual element. A preview
        # containing another allowed nickname is not a conversation identity.
        first=next((child for child in nodes(n,spec) if child.get("class","").endswith("TextView") and label(child)),None)
        if first is None or label(first) not in candidates:continue
        name=label(first)
        if labels & set(allowed)!={name}:continue
        try:count=unread_count(n,spec)
        except TargetUnavailable:
            # Retain ambiguity for this title; avoid failing independent rows.
            candidates[name].extend((None,None));continue
        candidates[name].append(InboxRow(name,count,centre(n)))
    return sorted((rows[0] for rows in candidates.values() if len(rows)==1),key=lambda row: row.point[1])


def inbox_scroll_region(root,allowed,spec):
    """A native list geometry and in-memory page marker, never preview text.

    The generic diagnostic layout is readable only. Only the exact supported
    main RecyclerView with explicit scrollable=true enables a gesture.
    """
    inbox_rows(root,allowed,spec)
    from .social_private_native import inbox_parts,valid_box
    parts=inbox_parts(root,spec)
    if parts is None:return None
    pool,title,w,h=parts
    if not valid_box(pool):return None
    l,t,r,b=bounds(pool)
    if pool.get('scrollable')!='true' or not (.08*h<t<b<.98*h and b-t>.4*h):return None
    labels=[]
    for row in pool.findall('node'):
        if not valid_box(row):continue
        item=title(row)
        if item is not None and len(bounds(row))==4:
            labels.append((label(item),tuple(bounds(row))))
    # Empty/virtual lists cannot prove movement. Do not swipe on guesswork.
    if not labels:return None
    return (l,t,r,b),tuple(labels)


def conversation(root,recipient,spec):
    """Return only explicitly attributed message text in a uniquely bound chat.

    Missing/ambiguous sender semantics are a visible context gap, not a guess.
    No text is read outside the chosen list; no links or media are opened.
    """
    if not valid_recipient(recipient):raise TargetUnavailable
    w,h=viewport(root); visible=nodes(root,spec)
    from .social_private_native import conversation as native_conversation
    real = native_conversation(root, recipient, spec)
    if real is not None:
        return real
    unique(n for n in visible if n.get("class","").endswith("TextView") and label(n)==recipient
        and centre(n)[1]<.15*h and .1*w<centre(n)[0]<.9*w)
    editor=unique(n for n in visible if n.get("class","").endswith("EditText") and bounds(n)[1]>.36*h)
    # Expose only whether there is a pre-existing user draft, never its contents.
    editor_busy=bool(editor.get("text", "").strip())
    # Do not read or replace a pre-existing user draft. Any unknown composer
    # markup is a boundary requiring a real-device adapter correction.
    container=unique(n for n in visible if n.get("class","").endswith("RecyclerView")
        and bounds(n)[1]>.07*h and bounds(n)[3]<=bounds(editor)[1] and bounds(n)[2]-bounds(n)[0]>.8*w)
    messages=[]; gaps=0
    for row in container.findall("node"):
        candidates=[]
        for n in nodes(row,spec):
            desc=n.get("content-desc","").strip()
            for marker,actor in spec.sender_markers:
                if desc.startswith(marker) and desc[len(marker):].strip():
                    candidates.append((actor,desc[len(marker):].strip()))
        if len(set(candidates))!=1:
            gaps+=1;continue
        actor,text=candidates[0]
        messages.append({"actor":actor,"text":text[:2000],"truncated":len(text)>2000})
    return {"recipient":recipient,"messages":messages[-20:],"unclassified_rows":gaps,
            "earlier_visible_omitted":max(0,len(messages)-20),"coverage":"visible_only","editor_busy":editor_busy}
