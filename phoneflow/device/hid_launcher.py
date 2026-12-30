"""Launch only an exact app from the system's current HOME, using the bound mouse."""
import re

from . import ble_observation as obs, human_priority, hid_progress
from .android import LayoutUnavailable
from .hid_profile import Operation, GUIDED
from .hid_vision import Target, from_tree
from .views import bounds, label

NAMES={human_priority.APPS["xhs"]:("小红书","RedNote"),
       human_priority.APPS["douyin"]:("抖音","Douyin"),
       human_priority.APPS["wechat"]:("微信","WeChat")}

# Package metadata only. No browser receives this intent or a URL.
BROWSER_QUERY=("cmd","package","query-activities","--brief","-a","android.intent.action.VIEW",
               "-c","android.intent.category.BROWSABLE","-d","https://example.invalid/")


def external_surface(phone,origin):
    """Classify a non-task foreground without reading its tree, URL or image."""
    if getattr(phone,"cast_only",False) is True:return None
    if (not origin or phone.owner_package or origin[0] in human_priority.APPS.values()
            or getattr(phone,"_hid_modal_hint",False) or phone.keyboard_visible() is not False
            or re.search("chat|editor|login|message|wallet|payment|camera|account|auth|incognito|password",
                         origin[1],re.I)):
        return None
    raw=phone.shell(*BROWSER_QUERY)
    handlers={pkg.decode("ascii") for pkg in re.findall(rb"(?m)^\s*([\w.]+)/[\w.$]+\s*$",raw)}
    if origin[0] in handlers:return "web_handler"


def canonical(component):
    if not component:return None
    package,activity=component
    return package,package+activity if activity.startswith(".") else activity


def home(phone):
    if getattr(phone,"cast_only",False) is True:return phone.home()
    raw=phone.shell("cmd","package","resolve-activity","--brief","-a",
                    "android.intent.action.MAIN","-c","android.intent.category.HOME")
    parts=re.findall(rb"(?m)^([\w.]+)/([\w.$]+)\s*$",raw)
    return canonical(tuple(v.decode("ascii") for v in parts[0])) if len(parts)==1 else None


def page(tree,package):
    """Use a real pager's position. No blind swipes on launchers without one."""
    numbers=set()
    for node in tree.iter("node"):
        if node.get("package")!=package or node.get("visible-to-user")=="false":continue
        text=label(node)
        m=re.fullmatch(r"(?:第\s*|Page\s*)?(\d+)\s*(?:页[，,]?\s*共|/|of)\s*(\d+)\s*页?",text,re.I)
        if m and ("页" in text or "page" in text.lower() or re.search("indicator|pager",node.get("resource-id",""),re.I)):
            i,n=map(int,m.groups())
            if 1<=i<=n<=30:numbers.add((i,n))
    if len(numbers)==1:return numbers.pop()


def overview(tree,launcher,package,d):
    """Distinguish the OS task switcher from the desktop behind its cards."""
    parents={child:parent for parent in tree.iter() for child in parent}
    shown=False
    targets=set()
    for n in tree.iter("node"):
        if n.get("package")!=launcher or n.get("visible-to-user")=="false":continue
        rid=n.get("resource-id","").split("/")[-1].lower()
        if rid in ("recents_view","overview_panel","recent_tasks","recents_container"):
            shown=True
        if rid not in ("task_description","task_header","task_view_header","recent_task_header"):continue
        shown=True
        card=parents.get(n)
        if (card is None or card.get("package")!=launcher or card.get("clickable")!="true"
                or card.get("enabled")=="false" or card.get("visible-to-user")=="false"
                or len(bounds(card))!=4 or len(bounds(n))!=4):continue
        l,t,r,b=bounds(card)
        hl,ht,hr,hb=bounds(n)
        if not (0<=l<=hl<hr<=r<=d.width and 0<=t<=ht<hb<b<=d.height
                and .45*d.width<=r-l<=.97*d.width and b-hb>=.30*d.height
                and hb-t<.17*d.height and l<d.width*.5<r):continue
        for title in n.iter("node"):
            if (title.get("package")==launcher and title.get("visible-to-user")!="false"
                    and title.get("enabled")!="false" and label(title) in NAMES[package]
                    and len(bounds(title))==4 and bounds(title)[2]-bounds(title)[0]>.06*d.width):
                targets.add(((l+r)//2,(hb+b)//2))
    return shown,next(iter(targets)) if len(targets)==1 else None


def task_switcher(control,package,*,act=None):
    """No screenshot or unrelated recent-app titles leave the local resolver."""
    from .hid_control import HidUnavailable
    p=control.phone
    launcher=home(p)
    origin=obs.foreground(p)
    if (not launcher or canonical(origin)!=launcher or p.owner_package or p._hid_modal_hint or
            p.keyboard_visible() is not False):raise HidUnavailable("foreground_changed")
    d=control.display()
    old=getattr(p,"_social_snapshot_package",None)
    p._social_snapshot_package=None
    try:tree=p.layout(timeout=6)
    finally:p._social_snapshot_package=old
    shown,point=overview(tree,launcher[0],package,d)
    if not shown:raise HidUnavailable("foreground_changed")
    if act is None:return point
    if act!="home" and (not point or act!=point):raise HidUnavailable("foreground_changed")
    _leave_overview(control,d,origin,None if act=="home" else point)


def _leave_overview(control,d,origin,point):
    if point is None:
        x=d.width//2
        op=d.gesture("drag",x,d.height-1,end=(x,int(d.height*.68)),ms=150)
    else:op=d.gesture("tap",*point)
    return control.run((op,),_origin=origin)


def _swipe_home(control,current):
    p=control.phone
    if (not control.link.get("pointer") or p.owner_package or getattr(p,"_social_private",False)
            or current[0]==human_priority.APPS["wechat"] or getattr(p,"_hid_modal_hint",False)
            or p.keyboard_visible() is not False
            or re.search("chat|editor|publish|login|message|wallet|payment|camera|password|permission|authactivity",current[1],re.I)):
        return False
    d=control.display()
    x=d.width//2
    control.run((d.gesture("drag",x,d.height-1,end=(x,int(d.height*.53)),ms=305),),_origin=current)
    p.control.metrics["hid_home_gestures"]+=1
    return True


def find(control,package,launcher,*,after_home=None):
    from .hid_control import HidUnavailable,PointerMiss
    p=control.phone
    d=control.display()
    target=Target("icon",NAMES[package],ocr=False)
    previous=None
    direction=1
    reversed_once=False
    retried=False
    missed_icon=False
    seen=set()
    for _ in range(8):
        origin=obs.foreground(p)
        # A phone can advertise HOME and silently ignore the media key.
        # Reuse the first desktop lookup. Never replay a tap or a page turn.
        if (_==0 and after_home is not None and origin==after_home
                and origin[0] in (human_priority.APPS["xhs"],human_priority.APPS["douyin"])
                and _swipe_home(control,origin)):
            p.pause(1)
            origin=obs.foreground(p)
        if canonical(origin)!=launcher or getattr(p,"_hid_modal_hint",False):
            raise HidUnavailable("foreground_changed")
        tree=p.layout(timeout=5)
        root=tree.find("node")
        if root is None or root.get("package")!=launcher[0]:raise LayoutUnavailable
        shown,point=overview(tree,launcher[0],package,d)
        if shown:
            # On some launchers HOME from a private inbox leaves Recents
            # over the icons. Reuse the foreground card only for this lease.
            if (not getattr(p,"_social_private",False) or _!=0 or p.owner_package!=package
                    or package not in (human_priority.APPS["xhs"],human_priority.APPS["douyin"])
                    or control.package!=package or p.keyboard_visible() is not False):
                raise HidUnavailable("task_switcher")
            if point:return _leave_overview(control,d,origin,point)
            _leave_overview(control,d,origin,None)
            p.pause(.8)
            continue
        if any(n.get("focused")=="true" and n.get("class","").endswith("EditText")
               and n.get("text") and n.get("showing-hint-text")!="true"
               for n in tree.iter("node")):raise HidUnavailable("foreground_changed")
        hit=from_tree(tree,launcher[0],d,target)
        if hit:
            try:return control.run((d.gesture("tap",hit.x,hit.y),),_origin=origin)
            except PointerMiss:
                if missed_icon or _==7:raise
                missed_icon=True
                p.pause(.12)
                if control.display()!=d:raise HidUnavailable("display_changed")
                continue
        if missed_icon:raise HidUnavailable("launcher_icon_unavailable")
        pos=page(tree,launcher[0])
        if not pos or _==7:break
        stalled=pos==previous
        if stalled:
            if retried or d.step!=GUIDED or getattr(p,"cast_only",False) is not True:break
            retried=True
        index,count=pos
        seen.add(index)
        if len(seen)==count:break
        if index==count and not stalled:
            if reversed_once:break
            reversed_once=True
            direction=-1
        if index==1 and direction<0:break
        # Legacy high-gain pointers can move across the whole panel with
        # fewer than half as many counts as pixels. Dragging has lower gain
        # than free movement. Use a longer single stroke on these profiles.
        short_travel=stalled or (12<=d.step<=96 and 2*d.travel_x<d.width)
        start,end=(.78,.05 if short_travel else .21) if direction>0 else (.21,.94 if short_travel else .78)
        x=int(start*d.width)
        avoid=[bounds(n) for n in tree.iter("node") if n.get("clickable")=="true"
               and len(bounds(n))==4 and bounds(n)[3]-bounds(n)[1]<d.height*.26]
        y=next((v for v in range(int(.72*d.height),int(.32*d.height),-10)
                if not any(l<x<r and t-14<v<b+14 for l,t,r,b in avoid)),int(d.height*.61))
        control.run((d.gesture("drag",x,y,end=(int(d.width*end),y),ms=189 if short_travel else 240),),_origin=origin)
        previous=pos
        p.pause(.78)
    raise HidUnavailable("launcher_icon_unavailable")


def open_app(control,package,*,launcher_only=False,leave_external=None):
    from .hid_control import HidUnavailable,guard,APPS
    control.target(package)
    p=control.phone
    guard(p)
    current=obs.foreground(p)
    if not current:raise HidUnavailable("unknown_foreground")
    if leave_external is not None and (current!=leave_external or not external_surface(p,current)):
        raise HidUnavailable("foreground_changed")
    if human_priority.classify(current,package,during=True)=="target":return
    launcher=home(p)
    if not launcher:raise HidUnavailable("launcher_unavailable")
    # M53's navigation cursor counts user motions only. A full research
    # journal also needs to fence HOME, page changes and the icon press.
    current_cursor=hid_progress.ACTIVE.get()
    token=hid_progress.ACTIVE.set(current_cursor if getattr(current_cursor,"include_launcher",False) else None)
    try:
        after_home=None
        if canonical(current)!=launcher:
            if (launcher_only or p.owner_package or current[0] not in APPS and leave_external is None
                    or human_priority.classify(current,current[0],during=True)!="target"):
                raise HidUnavailable("foreground_changed")
            try:
                control.run((Operation("key","HOME"),),_origin=current)
            except HidUnavailable as exc:
                if str(exc)!="consumer_unavailable" or not _swipe_home(control,current):raise
            else:
                if getattr(p,"cast_only",False) is True:after_home=current
            p.pause(1)
        old=getattr(p,"_social_snapshot_package",None)
        p._social_snapshot_package=None
        try:return find(control,package,launcher,after_home=after_home)
        finally:p._social_snapshot_package=old
    finally:
        hid_progress.ACTIVE.reset(token)
