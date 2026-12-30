"""Read-only cast evidence for a potentially cached native inbox.

An image can invalidate a negative list result. It cannot create a message,
supply a click point, identify a recipient or authorize delivery.
"""
from dataclasses import dataclass
from time import monotonic
import unicodedata

from . import social_private_native as pn
from .social_private_view import DOUYIN, XHS, inbox_rows
from ..device import windows_ocr
from ..device.android import LayoutUnavailable
from ..device.views import bounds, centre, label
from ..publishing import TargetUnavailable


@dataclass(frozen=True)
class Observation:
    tree: object
    reason: str = ""
    # At most one previously registered, visually corroborated row. All
    # identity, history and submission decisions stay with the native agent.
    candidate: str = ""


def _words(value):
    return "".join(c for c in unicodedata.normalize("NFKC",value).casefold() if c.isalnum())


def _badge(data,w,h,box):
    """A compact red region along the unread rail, possibly masked on one side."""
    l,t,r,b=box
    height=b-t
    left=max(l,int(w*.79))
    top=max(0,t+height//12)
    bottom=min(h,b-height//16)
    # Collect horizontal red extents. Gaps in the middle are common with
    # white glyphs. Avoid building a pixel set on high-density displays.
    spans=[]
    for y in range(top,bottom):
        lo,hi,count=w,-1,0
        for x in range(left,min(w,r)):
            i=4*(y*w+x)
            red=data[i+2]
            if red>=160 and red-data[i+1]>=85 and red-data[i]>=52:
                lo=min(lo,x);hi=x;count+=1
        if count:spans.append((y,lo,hi,count))
    start=0
    for k,(y,_,_,_) in enumerate(spans):
        if k+1<len(spans) and spans[k+1][0]==y+1:continue
        cluster=spans[start:k+1]
        start=k+1
        x0=min(s[1] for s in cluster)
        x1=max(s[2] for s in cluster)
        bw=x1-x0+1
        bh=len(cluster)
        if not (.045*height<=bh<=.43*height and .007*w<=bw<=.115*w and bw<=3.3*bh):continue
        if sum(s[3] for s in cluster)<.39*bw*bh:continue
        if bw>=.57*bh:return True
        # Only tolerate a narrow half-badge adjacent to an actual black mask.
        if bw>=.28*bh and x1+2<w and sum(
                max(data[j:j+3])<25 for yy,_,_,_ in cluster
                for j in (4*(yy*w+x1+2),))>=.75*bh:return True
    return False


def _lines(png,box,w,h,deadline):
    l,t,r,b=box
    left=deadline-monotonic()
    if left<=0:return []
    return windows_ocr.locations(png,(l/w,t/h,(r-l)/w,(b-t)/h),min(1.6,left))


def _new_preview(lines,heading,previous,w):
    """OCR corroboration only. Do not expose a name or a preview to a model."""
    l,t,r,b=bounds(heading)
    name=_words(label(heading))
    if not previous or not name:return ""
    if sum(_words(v)==name and t-(b-t)*.35<=y<=b+(b-t)*.35 and l<=x<=r
           for v,(x,y) in lines)!=1:return ""
    text=[_words(v) for v,(x,y) in lines if y>b and max(l-.022*w,.17*w)<=x<.83*w and _words(v)]
    if len(text)!=1:return ""
    before=_words(previous)
    after=text[0]
    # A clipped copy or a native "read" prefix alone is not a new preview.
    if len(before)>=2 and after not in before and before[:min(5,len(before))] not in after:
        return after
    return ""


def _native_preview(row,heading,w):
    """A single preview line below the title, excluding presence and time."""
    left,_,_,bottom=bounds(heading)
    lines=[_words(label(n)) for n in row.iter("node") if pn.cls(n)=="TextView"
           and pn.valid_box(n) and n.get("package")==heading.get("package")
           and bounds(n)[1]>=bottom and abs(bounds(n)[0]-left)<.05*w and _words(label(n))]
    return lines[0] if len(lines)==1 else ""


def _rows(tree,spec,parts):
    container,title,w,h=parts
    for row in container.findall("node"):
        if not pn.valid_box(row) or not pn.full_width(row,w):continue
        l,t,r,b=bounds(row)
        if not (0<=l<r<=w and 0<=t<b<=h and .025*h<=b-t<=.20*h):continue
        heading=title(row)
        if heading is None or not pn.valid_box(heading):continue
        if spec==DOUYIN and pn._suggestion(row,w):continue
        if t<=centre(heading)[1]<=b:yield row,heading


def _signals(png,tree,spec,parts,targets):
    """The list can reorder. A badge elsewhere can trigger a re-read only."""
    _,_,w,h=parts
    width,height,data=windows_ocr.pixels(png,2.0)
    if (width,height)!=(w,h) or len(data)!=4*w*h:raise LayoutUnavailable
    deadline=monotonic()+2.5
    seen_badge=False
    changed=False
    strong={}
    for row,heading in _rows(tree,spec,parts):
        box=bounds(row)
        badge=_badge(data,w,h,box)
        name=label(heading)
        seen_badge|=badge
        if name not in targets or not targets[name]:continue
        # Tapping a real unread row can clear the badge before its chat
        # is understood. The last submitted text remains a durable anchor.
        previous=targets[name]
        try:lines=_lines(png,box,w,h,deadline)
        except (ImportError,OSError,ValueError,RuntimeError,TimeoutError):continue
        preview=_new_preview(lines,heading,previous,w)
        if preview:
            changed=True
            if badge:
                strong[name]=None
            elif _native_preview(row,heading,w)==preview:
                strong[name]=preview
    return ("badge" if seen_badge else "preview" if changed else ""),strong


def _origin(phone,spec):
    s=phone.state()
    phone.check_owner(s)
    if (s["package"]!=spec.package or not s["primary"] or not s["awake"] or s["locked"]
            or s["ime_top"] or getattr(phone,"_hid_modal_hint",False) is True):
        raise LayoutUnavailable
    return (s["activity"],s["rotation"],s["width"],s["height"],s["touch"],phone.owner_stamp)


def refresh_idle(phone,tree,spec,targets,guard,progress):
    """Read one current frame for an otherwise quiet, scoped private-inbox scan."""
    if getattr(phone,"cast_only",False) is not True or spec not in (DOUYIN,XHS):return Observation(tree)
    parts=pn.inbox_parts(tree,spec)
    if not parts or any(pn.cls(n)=="EditText" for n in tree.iter("node")):return Observation(tree)
    origin=_origin(phone,spec)
    if parts[2:]!=origin[2:4]:raise LayoutUnavailable
    try:
        png=phone.capture(spec.package)
        reason,strong=_signals(png,tree,spec,parts,targets)
    except (ImportError,OSError,ValueError,RuntimeError,TimeoutError,LayoutUnavailable):
        # An unavailable frame is not affirmative evidence of an unread badge.
        reason,strong="unavailable",{}
    if not reason:return Observation(tree)
    progress({"badge":"投屏画面发现未读标记，重新读取消息列表",
              "preview":"投屏预览与消息列表不一致，重新读取",
              "unavailable":"本次投屏图像不可用，重新读取消息列表"}[reason])
    guard()
    phone.guard_call(force=True)
    if _origin(phone,spec)!=origin:raise LayoutUnavailable
    phone.renew_window(spec.package)
    fresh=phone.layout()
    if _origin(phone,spec)!=origin:raise LayoutUnavailable
    fresh_parts=pn.inbox_parts(fresh,spec)
    if not fresh_parts or fresh_parts[2:]!=parts[2:] or any(pn.cls(n)=="EditText" for n in fresh.iter("node")):
        raise TargetUnavailable
    candidate=""
    if len(strong)==1 and spec==DOUYIN:
        # A previously verified name must remain unique on both snapshots.
        # A moved row is fine for native unread detection, not for an OCR hint.
        name=next(iter(strong))
        before=inbox_rows(tree,[name],spec)
        after=inbox_rows(fresh,[name],spec)
        if len(before)==len(after)==1 and before[0].point==after[0].point:
            expected=strong[name]
            if expected is None or any(label(heading)==name and centre(heading)==after[0].point
                    and _native_preview(row,heading,parts[2])==expected
                    for row,heading in _rows(fresh,spec,fresh_parts)):
                candidate=name
    return Observation(fresh,reason,candidate)
