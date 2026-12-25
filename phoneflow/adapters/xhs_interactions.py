"""Positive-only XHS like preparation; only a separately granted action taps."""
import re
from ..device.views import label,bounds,centre,size
from ..publishing import TargetUnavailable,unique
from ..runner import Action

PACKAGE="com.xingin.xhs"


def candidate(tree):
    w,h=size(tree)
    matches=[]
    for n in tree.iter("node"):
        if (n.get("package")!=PACKAGE or n.get("clickable")!="true" or n.get("enabled")=="false"
                or len(bounds(n))!=4 or not n.get("class","").endswith("Button")):
            continue
        x,y=centre(n)
        if not (.40*w<x<.78*w and .87*h<y<h):
            continue
        desc=n.get("content-desc","")
        if re.fullmatch(r"(?:未点赞[，, ]*)?点赞(?:\s*[0-9.]+[万千]?)?",desc):
            matches.append(n)
    n=unique(matches)
    if n.get("selected")=="true" or n.get("checked")=="true":
        raise TargetUnavailable
    if not label(n).startswith("未点赞") and not (n.get("selected")=="false" and n.get("checked")=="false"):
        raise TargetUnavailable
    return n


def hollow(w,h,data,box):
    left,top,right,bottom=box
    # The icon is the left part of the identified metric button. Require
    # sufficient area for a neutral outline and a dark/light empty center.
    if not (0<=left<right<=w and 0<=top<bottom<=h):
        return False
    bw,bh=right-left,bottom-top
    iw=min(round(bw*.55),round(bh*.80))
    if iw<16:
        return False
    cx=left+round(iw*.48)
    cy=(top+bottom)//2
    xs=range(max(left,cx-iw//2),min(right,cx+iw//2))
    ys=range(max(top,cy-iw//2),min(bottom,cy+iw//2))
    neutral=[];core=[];edge=[];red=0
    for y in ys:
        for x in xs:
            i=(y*w+x)*4;b,g,r=data[i:i+3]
            if r>=100 and r-g>=35 and r-b>=25:
                red+=1
            v=(r+g+b)//3
            if abs(x-cx)<=iw*.13 and abs(y-cy)<=iw*.13:
                core.append(v)
            else:
                edge.append(v)
            if max(b,g,r)-min(b,g,r)<=18:
                neutral.append(v)
    if not core or not edge or not neutral or red>len(core+edge)*.008:
        return False
    base=sorted(core)[len(core)//2]
    if sum(abs(v-base)<=22 for v in core)<len(core)*.88:
        return False
    contrast=sum(abs(v-base)>=55 for v in edge)/len(edge)
    return .035<=contrast<=.47


class Likes:
    def __init__(self,app):
        self.app,self.phone=app,app.phone

    def registry(self):
        return {"xhs.like":Action(self.prepare,device=True,publish=True)}

    def prepare(self,ctx,*,target):
        if not isinstance(target,dict) or target.get("platform")!="xhs" or not all(
                target.get(k) for k in ("ref","keyword","author_name","title","search_screens")):
            raise TargetUnavailable
        self.app.address_post(target)
        tree,_=self.app.verified_detail(target)
        def verify(tree):
            node=candidate(tree)
            if not label(node).startswith("未点赞"):
                from ..device.windows_ocr import pixels
                png=self.phone.capture(PACKAGE)
                w,h,data=pixels(png,min(4,ctx.control.remaining()))
                if not hollow(w,h,data,bounds(node)):
                    raise TargetUnavailable
            return centre(node)
        verify(tree)
        def dispatch():
            self.phone.require_focus(PACKAGE)
            # Re-check the original post and positive-only state at commit.
            current,_=self.app.verified_detail(target)
            self.phone.tap(*verify(current))
        return dispatch
