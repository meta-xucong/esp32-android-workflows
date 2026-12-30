"""Clearance for physical targets using the adapter's existing UI observation only."""
import re

from .android import LayoutUnavailable
from .views import bounds,label

INTERACTIVE=re.compile(r"^(?:已|未|取消)?(?:点赞|喜欢|收藏|关注|转发|购买|分享|发送|发布|下单|加购|订阅|私信|打赏|直播|删除|确认|同意|支付)|^(?:like|follow|share|send|buy)\b",re.I)


def margin(pointer,width,height):
    # Previous profiles have no calibration residual. Quantization and normal
    # motion jitter still need clearance even on a perfectly linear display.
    return (max(round(width*.025),pointer.get("error_x",0)+4),
            max(round(height*.018),pointer.get("error_y",0)+4))


def safe_point(phone,tree,package,point):
    from .hid_control import controller
    control=controller(phone)
    if not control or point is None:return point
    d=control.display()
    dx,dy=margin(control.link.get("pointer",{}),d.width,d.height)
    x,y=point
    boxes=[]
    targets=set()
    for node in tree.iter("node"):
        if node.get("package") not in (package,None,"") or node.get("visible-to-user")=="false":continue
        rect=bounds(node)
        if len(rect)!=4:continue
        l,t,r,b=rect
        if l>=r or t>=b:continue
        if any(INTERACTIVE.match((word or "").strip()) for word in (label(node),node.get("content-desc"))):
            boxes.append((l-dx,t-dy,r+dx,b+dy))
        elif ((l+r)//2,(t+b)//2)==point and r-l<=d.width*.4 and b-t<=d.height*.22:
            targets.add(tuple(rect))
    def clear(a,c):
        return (0<=a<d.width and 0<=c<d.height and
                not any(l<=a<=r and t<=c<=b for l,t,r,b in boxes))
    if clear(x,y):return point
    # Never move a click to an arbitrary neighbouring node. Only adjust within
    # the central half of a uniquely identified original control.
    if len(targets)==1:
        l,t,r,b=targets.pop()
        for fx,fy in ((0,-1),(0,1),(-1,0),(1,0),(-1,-1),(1,-1),(-1,1),(1,1)):
            a=x+fx*((r-l)//4)
            c=y+fy*((b-t)//4)
            if clear(a,c):return a,c
    raise LayoutUnavailable
