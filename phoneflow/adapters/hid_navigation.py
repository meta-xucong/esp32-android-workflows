"""Physical navigation capabilities for the two public browsing adapters."""
from contextvars import ContextVar
from dataclasses import dataclass, replace
import re
from ..device.android import LayoutUnavailable
from ..device.ble_observation import covering_sheets
from ..device.hid_control import controller, HidUnavailable, PointerMiss
from ..device.views import bounds, centre, label
from ..device.hid_vision import Ambiguous, Hit, Target, locate
from ..device.human_priority import APPS
from ..device.hid_clearance import INTERACTIVE,safe_point

RELOCATE=ContextVar("public_toolbar_retry",default=None)

# Only public navigation affordances. Never turn a model-supplied label or
# screen text into an arbitrary press, editor operation or final submission.
TARGETS = {
    "xhs": {
        "search": Target("search", ("搜索", "搜索按钮", "Search"), (.45, 0., .55, .22),
                         ids=("search_icon", "search_btn", "iv_search")),
        "feed": Target("feed", ("发现",), (.15, 0., .7, .22)),
        "comments": Target("comments", ("评论", "打开评论"), (.45, .4, .55, .6)),
    },
    "douyin": {
        "search": Target("search", ("搜索", "搜索按钮", "Search"), (.50, 0., .5, .22),
                         ids=("search_button", "search_icon")),
        "feed": Target("feed", ("推荐",), (.25, 0., .7, .22)),
        "comments": Target("comments", ("评论", "打开评论"), (.68, .18, .32, .75)),
    },
}


def search_bar(tree,package,display):
    """Classify only a row with an explicit Search action. Never clear input."""
    w,h=display.width,display.height
    visible=[n for n in tree.iter("node") if n.get("package")==package and
             n.get("visible-to-user")!="false" and n.get("enabled")=="true" and
             n.get("password")!="true" and len(bounds(n))==4
             and 0<=bounds(n)[1]<bounds(n)[3]<=.22*h]
    submits=[n for n in visible if label(n) in ("搜索","Search") and
             n.get("clickable")=="true" and centre(n)[0]>=.65*w]
    if not submits and package==APPS["douyin"] and any(
            n.get("resource-id","").endswith("/et_search_kw") and
            n.get("class")=="android.widget.EditText" for n in visible):
        # The native text label is sometimes not itself clickable. It
        # still identifies this row. Never submit a suggested query by
        # treating the label as the entry button after navigating back.
        submits=[n for n in visible if label(n) in ("搜索","Search") and centre(n)[0]>=.65*w]
    if len(submits)!=1:return None,None
    x,y=centre(submits[0])
    row=[n for n in visible if bounds(n)[1]<y<bounds(n)[3] and 0<=bounds(n)[0]<bounds(n)[2]<x]
    fields=[n for n in row if n.get("class","").endswith(("EditText","AutoCompleteTextView"))]
    if fields:
        f=fields[0]
        # Older snapshots sometimes omit clickable on a focused, empty
        # native search field. Focus the field itself, never the submit label.
        if (len(fields)==1 and f.get("clickable") is None and f.get("focused")=="true"
                and f.get("text")=="" and not f.get("content-desc")
                and f.get("resource-id","").endswith(("/et_search_kw","/search_box"))
                and "-" not in f.get("bounds","") and bounds(f)[2]-bounds(f)[0]>.18*w
                and bounds(f)[2]<=bounds(submits[0])[0]):
            return "empty",centre(f)
        if (len(fields)==1 and f.get("clickable")=="true" and
                (not f.get("text") or f.get("showing-hint-text")=="true") and
                bounds(f)[2]-bounds(f)[0]>.18*w):
            if f.get("focused")=="false":return "empty",centre(f)
            if f.get("focused")=="true":return "ready",None
        return "occupied",None
    words=[n for n in row if n.get("class","").endswith("TextView") and label(n)
           and bounds(n)[2]-bounds(n)[0]>.18*w]
    if not words:return None,None
    if any(label(n) in ("全部删除","清空","清除","Clear","Clear all") and
           n.get("clickable")=="true" and .38*w<bounds(n)[0] and
           any(bounds(q)[2]<=bounds(n)[0] for q in words) for n in row):
        return "results",None
    if any(label(n) in ("返回","返回上一级","Back","Navigate up") and
           n.get("clickable")=="true" and bounds(n)[2]<.24*w for n in row):
        return "related",None
    return None,None


def search_entry(tree,package,display):
    kind,point=search_bar(tree,package,display)
    if kind=="empty":return Hit("search",*point,"ui")
    # Some versions expose a text-only submit label. Do not fall through
    # to a generic search icon tap while that editor contains other text.
    if not kind and any(n.get("package")==package and n.get("visible-to-user")!="false"
                        and n.get("focused")=="true" and n.get("text")
                        and n.get("showing-hint-text")!="true"
                        and n.get("class")=="android.widget.EditText"
                        and n.get("resource-id","").endswith(("/et_search_kw","/search_box"))
                        for n in tree.iter("node")):
        kind="occupied"
    if kind:
        blocked=LayoutUnavailable()
        blocked.tree=tree
        raise blocked


@dataclass(frozen=True,repr=False)
class QueryControls:
    word: str
    point: tuple
    bottom: float
    stamp: tuple
    leave_only: bool=False


def query_controls(phone,tree,package,*,back_points=None,exit_only=False):
    """Return a native search-row proposal, never a general-purpose erase action."""
    control=controller(phone)
    if not control or getattr(phone,"_hid_modal_hint",False) or phone.keyboard_visible() is not False:return
    display=control.display()
    if control.interrupted_view(tree,package):return
    w,h=display.width,display.height
    nodes=[n for n in tree.iter("node") if n.get("package")==package and n.get("visible-to-user")!="false"]
    fields=[n for n in nodes if n.get("class","").endswith(("EditText","AutoCompleteTextView"))]
    if len(fields)!=1:return
    field=fields[0]
    def usable(n):
        return (n.get("enabled")=="true" and n.get("password")!="true" and
                "-" not in n.get("bounds","") and len(bounds(n))==4)
    if (not usable(field) or field.get("focused")!="true" or not field.get("text") or
            field.get("showing-hint-text")!="false"):return
    left,top,right,bottom=bounds(field)
    if not (0<=left<right<=w and right-left>.18*w and 0<=top<bottom<=.22*h):return
    row=[n for n in nodes if usable(n) and top<centre(n)[1]<bottom and
         right<=bounds(n)[0]<bounds(n)[2]<=w and 0<=bounds(n)[1]<bounds(n)[3]<=.25*h]
    submit=[n for n in row if label(n) in ("搜索","Search") and centre(n)[0]>=.65*w]
    if len(submit)!=1:return
    action=submit[0]
    if any(v and v!=label(action) for v in (action.get("text"),action.get("content-desc"))):return
    # Some accessible editors announce the search action before the value.
    # That representation is never evidence for deleting text. It can only
    # nominate the native Back button, subject to a separate exact receipt.
    raw=field.get("text")
    prefix=next((label(action)+sep for sep in (", ","，") if raw.startswith(label(action)+sep)),None)
    if exit_only:
        # App-specific search field, not a generic editor. A standalone
        # accessible Back control is the only target. Even the visible text
        # stays local. Its fingerprint guards reflow during model inference.
        suffix={APPS["douyin"]:"/et_search_kw",APPS["xhs"]:"/search_box"}.get(package)
        if (not suffix or not field.get("resource-id","").endswith(suffix) or not back_points
                or field.get("class")!="android.widget.EditText" or "\n" in raw or "\r" in raw):
            return
        if action.get("clickable")!="true" and package!=APPS["douyin"]:return
        if any(n.get("password")=="true" for n in nodes):return
    if prefix or exit_only:
        word=raw[len(prefix):] if prefix else raw
        if not exit_only and (not word or word.strip()!=word or not back_points or
                action.get("clickable")!="true" or search_bar(tree,package,display)[0]!="occupied"):return
        points=back_points(tree,package,display)
        if len(points)!=1:return
        point=next(iter(points))
        x,y=point
        if not (x<left and top<y<bottom):return
        owners=[n for n in nodes if usable(n) and n.get("clickable")=="true" and
                bounds(n)[0]<=x<bounds(n)[2] and bounds(n)[1]<=y<bounds(n)[3]
                and bounds(n)[2]<=left]
        if len(owners)!=1:return
        back=owners[0]
        if exit_only and (x>.16*w or y>.17*h or
                not any(label(n) in ("返回","返回上一级","Back","Navigate up") for n in back.iter("node"))):return
        if any(v and v not in ("返回","返回上一级","Back","Navigate up")
               for n in back.iter("node") for v in (n.get("text"),n.get("content-desc"))):return
        try:
            if safe_point(phone,tree,package,point)!=point:return
        except LayoutUnavailable:return
        stamp=tuple((n.get("resource-id"),n.get("class"),label(n),bounds(n)) for n in (field,back,action))
        if exit_only:
            from ..device.hid_progress import digest
            return QueryControls("",point,max(bottom,bounds(back)[3],bounds(action)[3])/h,
                                 (digest([raw,stamp]),),leave_only=True)
        return QueryControls(word,point,max(bottom,bounds(back)[3],bounds(action)[3])/h,stamp,leave_only=True)
    clear=[n for n in row if label(n) in ("清空","清除","清空输入","清除输入","Clear","Clear text")
           and n.get("clickable")=="true" and n.get("class","").split(".")[-1] in ("ImageView","ImageButton","Button")]
    if len(clear)!=1:return
    icon=clear[0]
    l,t,r,b=bounds(icon)
    if r>bounds(submit[0])[0] or r-l>.18*w or b-t>.12*h or len(icon):return
    if any(v and v!=label(icon) for v in (icon.get("text"),icon.get("content-desc"))):return
    x,y=centre(icon)
    if any(n is not icon and n.get("clickable")=="true" and len(bounds(n))==4 and
           bounds(n)[0]<=x<bounds(n)[2] and bounds(n)[1]<=y<bounds(n)[3] and label(n)
           for n in nodes):return
    try:point=safe_point(phone,tree,package,(x,y))
    except LayoutUnavailable:return
    # Keep ephemeral field identity for re-resolution after the model releases the phone.
    stamp=tuple((n.get("resource-id"),n.get("class"),label(n),bounds(n)) for n in (field,icon,submit[0]))
    return QueryControls(field.get("text"),point,max(bottom,b,bounds(submit[0])[3])/h,stamp)


def _outside_close(phone,tree,package,display,layer,shade,panel):
    """Bind a named dismissal region to its matching toolbar toggle.

    Never use an arbitrary dark patch. The only eligible area is the part
    of the dedicated accessibility control strictly outside the panel.
    """
    name=label(shade)
    match=re.fullmatch(r"(?:关闭|收起)([一-鿿]{1,8})|(?:Close|Dismiss) ([a-z ]{1,20})",name,re.I)
    if not match:return
    subject=match[1] or match[2]
    if INTERACTIVE.match(subject) or re.search(r"并|授权|支付|权限|保护|安全|账号|设置|通知|\band\b",subject,re.I):return
    w,h=display.width,display.height
    l,t,r,b=bounds(layer)
    if not .04*h<t<.32*h:return
    roles={subject,subject+"，按钮",subject+", 按钮",subject+", button"}
    toggles=[n for n in tree.iter("node") if n.get("package")==package
             and n.get("visible-to-user")!="false" and n.get("enabled")=="true"
             and n.get("clickable")=="true" and not n.get("password")=="true"
             and label(n) in roles and all(not v or v in roles for v in (n.get("text"),n.get("content-desc")))
             and "-" not in n.get("bounds","") and len(bounds(n))==4
             and 0<=bounds(n)[0]<bounds(n)[2]<=w and bounds(n)[2]-bounds(n)[0]<=w*.35
             and 0<=bounds(n)[1]<bounds(n)[3]<=t and t-bounds(n)[3]<h*.04]
    if len(toggles)!=1:return
    end=bounds(panel)[3]
    point=((l+r)//2,(end+b)//2)
    if any(n is not shade and n.get("clickable")=="true" and len(bounds(n))==4
           and bounds(n)[3]>end for n in layer.iter("node")):return
    try:
        if safe_point(phone,tree,package,point)!=point:return
    except LayoutUnavailable:return
    return name,point,tuple(bounds(n) for n in (layer,panel,shade,toggles[0]))


def collapse_control(phone,tree,package):
    """Find a labelled fold action on a separate overlaid panel.

    A label in a result card, a comment expander or an action under the
    panel must not confer a press. Do not expose the other footer choices.
    """
    control=controller(phone)
    if not control or getattr(phone,"_hid_modal_hint",False) or phone.keyboard_visible() is not False:return
    display=control.display()
    w,h=display.width,display.height
    def visible(n):
        return (n.get("package")==package and n.get("visible-to-user")!="false" and
                n.get("enabled")=="true" and n.get("password")!="true"
                and "-" not in n.get("bounds","") and len(bounds(n))==4)
    # The foreground layer is a sibling of the underlying results, with
    # a backdrop behind a narrower vertical extent of actual controls.
    layers=list(covering_sheets(tree,package,display))
    if len(layers)!=1:return
    layer,shade,panel=layers[0]
    if label(shade):return _outside_close(phone,tree,package,display,layer,shade,panel)
    if search_bar(tree,package,display)[0] not in ("results","related"):return
    l,t,r,b=bounds(panel)
    sl,st,sr,sb=bounds(shade)
    if not (bounds(layer)[2]-bounds(layer)[0]>=.85*w and 0<=sl<=l<r<=sr<=w
            and r-l>=.8*w and .04*h<=st<=t<.5*h and b-t>=.16*h and b<sb<=h and sb>=.9*h):return
    names=("收起","折叠","Collapse","Collapse panel")
    targets=[n for n in panel.iter("node") if visible(n) and label(n) in names]
    if len(targets)!=1:return
    target=targets[0]
    x,y=centre(target)
    buttons=[n for n in panel.iter("node") if visible(n) and n.get("clickable")=="true"
             and bounds(n)[0]<=x<bounds(n)[2] and bounds(n)[1]<=y<bounds(n)[3]]
    if len(buttons)!=1:return
    button=buttons[0]
    a,u,c,v=bounds(button)
    if not (l<=a<x<c<=r and t<u<y<v<=b and b-v<=.03*h and v-u<=.14*h
            and target in button.iter("node") and c-a<=.7*w):return
    if any(value and value!=label(target) for n in button.iter("node")
           for value in (n.get("text"),n.get("content-desc"))):return
    try:
        if safe_point(phone,tree,package,(x,y))!=(x,y):return
    except LayoutUnavailable:return
    return label(target),(x,y),tuple(bounds(n) for n in (layer,panel,button,target))


def find(phone, platform, name):
    hid = controller(phone)
    if hid is None or name not in TARGETS.get(platform, {}):
        raise HidUnavailable("target_not_granted")
    package = APPS[platform]
    hid.target(package)
    target=TARGETS[platform][name]
    options={"resolve":search_entry} if name=="search" else {}
    if RELOCATE.get()==(platform,name) and name in ("search","feed"):
        # No model coordinates. Require a unique live, enabled native affordance.
        target=replace(target,region=(.02,.04,.96,.20),ocr=False)
        tree=phone.layout()
        hit=locate(phone,package,hid.display(),target,tree=tree,**options)
        live=[n for n in tree.iter("node") if n.get("package")==package and
              n.get("clickable")=="true" and n.get("enabled")=="true" and
              label(n) in target.labels and len(bounds(n))==4 and centre(n)==(hit.x,hit.y)]
        if len(live)!=1 or getattr(phone,"_hid_modal_hint",False):raise LayoutUnavailable
        x,y=safe_point(phone,tree,package,(hit.x,hit.y))
        return replace(hit,x=x,y=y)
    return locate(phone, package, hid.display(), target,**options)


def open_target(phone, platform, name):
    def locate_and_open():
        point = find(phone, platform, name)
        return phone.tap(point.x, point.y)
    return browsing_step(phone,platform+"."+name,locate_and_open)


def browsing_step(phone,action,operation):
    """Retry only the local, not-yet-issued navigation. Never restart a feed."""
    hid=controller(phone)
    if not hid:
        return operation()
    def run():
        previous=hid.browsing
        hid.browsing=True
        try:return operation()
        finally:hid.browsing=previous
    try:
        return run()
    except (LayoutUnavailable,PointerMiss) as exc:
        if not hid.recover_screen:raise
        # Scope the toolbar offer to this one missing public navigation.
        # Neither an ambiguous match nor a nested task inherits permission.
        requested=(not isinstance(exc,(Ambiguous,PointerMiss)) and action in
                   ("xhs.search","douyin.search","xhs.feed","douyin.feed"))
        token=RELOCATE.set(("request",action) if requested else None)
        try:
            if not hid.recover_screen(action,exc):raise
            return run()
        finally:RELOCATE.reset(token)


def advance(phone,swipe):
    control=controller(phone)
    if control and tuple(swipe)==(500,1450,500,480) and control.link.get("pointer"):
        # The old unconfigured fallback used one fixed screen. Retain explicit
        # per-phone swipes while keeping the default inside the new viewport.
        d=control.display()
        x=round(d.width*.46)
        swipe=(x,round(d.height*.70),x,round(d.height*.23))
    return browsing_step(phone,"douyin.browse",lambda:phone.swipe(*swipe,duration_ms=300))


def media_pause(phone,package):
    """Without Consumer reports use the moving-view reader, never toggle by tapping video."""
    try:
        phone.key("MEDIA_PAUSE")
        return True
    except HidUnavailable as exc:
        if str(exc)!="consumer_unavailable" or not controller(phone):raise
        phone._social_snapshot_package=package
        phone._social_snapshot_fast=True
        return False


def scroll_list(phone,swipe,direction=1,*,at=None):
    control=controller(phone)
    if control:
        return control.scroll_content(direction,at=at)
    return phone.swipe(*swipe)


def park_public(phone,platform):
    """Release a public page to a queued peer, once. The peer owns admission."""
    if platform not in TARGETS or getattr(phone,"_social_private",False):
        return False
    if getattr(phone,"cast_only",False) is not True:
        park_inbox(phone,platform)
        return True
    # A HID consumer HOME acknowledgement can leave the same activity in
    # front. The calibrated cast pointer has a dedicated system-edge stroke.
    from ..device.hid_launcher import _swipe_home
    control=controller(phone)
    if not control or control.package!=APPS[platform]:return False
    origin=phone.foreground()
    if not origin or origin[0]!=control.package:return False
    return _swipe_home(control,origin)


def park_inbox(phone,platform,*,idle_private=False):
    """Caller has already identified an idle native inbox, with no draft or keyboard."""
    # Some phones acknowledge HOME without leaving the inbox. A private
    # cast handoff can choose the calibrated edge stroke instead, once.
    if idle_private and getattr(phone,"cast_only",False) is True:
        control=controller(phone)
        if (not control or platform not in TARGETS or control.package!=APPS[platform]
                or not control.link.get("pointer") or getattr(phone,"_hid_modal_hint",False)):
            raise HidUnavailable("wrong_app")
    else:
        try:return phone.key("HOME")
        except HidUnavailable as exc:
            control=controller(phone)
            if (str(exc)!="consumer_unavailable" or not control or platform not in TARGETS
                    or control.package!=APPS[platform] or not control.link.get("pointer")
                    or getattr(phone,"_hid_modal_hint",False)):raise
    d=control.display()
    x=d.width//2
    return control.pointer("drag",x,d.height-1,end=(x,int(d.height*.53)),ms=305)


def next_page(phone,platform):
    """One host-defined upward drag, away from the action rail and system edges."""
    hid=controller(phone)
    if not hid or not hid.link.get("pointer") or platform not in TARGETS:
        raise HidUnavailable("calibration_required")
    d=hid.display()
    x=int(d.width*.32)
    return d.gesture("drag",x,int(d.height*.70),end=(x,int(d.height*.27)),ms=320)


def pending_search_button(phone,tree,package,keyword,*,prepared=None,back_points=None):
    """An interrupted, proven unpressed search may use the same row, never Enter."""
    control=controller(phone)
    if (not keyword or not control or phone.keyboard_visible() is not False or phone._hid_modal_hint
            or control.interrupted_view(tree,package)):return
    d=control.display()
    nodes=[n for n in tree.iter("node") if n.get("package")==package and n.get("visible-to-user")!="false"]
    fields=[n for n in nodes if n.get("class","").endswith(("EditText","AutoCompleteTextView"))]
    if len(fields)!=1:return
    field=fields[0]
    if (field.get("focused")!="true" or field.get("enabled")!="true" or field.get("password")=="true"
            or field.get("showing-hint-text")!="false" or len(bounds(field))!=4):return
    if field.get("text")!=keyword:
        # Use the same accessibility announcement parser as old-query exit.
        # A prefix on its own proves nothing. Require the complete native row,
        # exact value, separate back action and the unpressed search context.
        controls=query_controls(phone,tree,package,back_points=back_points)
        if not controls or not controls.leave_only or controls.word!=keyword:return
    l,t,r,b=bounds(field)
    if not 0<=l<r<=d.width or not 0<=t<b<=.22*d.height:return
    hits=[n for n in nodes if n.get("enabled")=="true"
          and label(n) in ("搜索","Search") and len(bounds(n))==4 and r<=bounds(n)[0]<bounds(n)[2]<=d.width
          and 0<=bounds(n)[1]<bounds(n)[3]<=.25*d.height and t<centre(n)[1]<b and centre(n)[0]>=.65*d.width]
    if len(hits)!=1 or any(v and v!=label(hits[0]) for v in
            (hits[0].get("content-desc"),hits[0].get("text"))):return
    x,y=centre(hits[0])
    # Some native search rows expose a label handled by the toolbar. Only
    # reuse the exact action already resolved by search_writer on this edit.
    if prepared is not None and prepared!=(x,y):return
    if hits[0].get("clickable")!="true" and not (
            prepared==(x,y) and package==APPS["douyin"] and label(hits[0])=="搜索"
            and field.get("resource-id","").endswith("/et_search_kw")
            and hits[0].get("class","").endswith("TextView")):return
    if any(n is not hits[0] and n.get("clickable")=="true" and len(bounds(n))==4 and
           bounds(n)[0]<=x<bounds(n)[2] and bounds(n)[1]<=y<bounds(n)[3] and label(n) for n in nodes):return
    if safe_point(phone,tree,package,(x,y))==(x,y):return x,y


def returned_search_row(phone,tree,package):
    """Only a focused empty public search input, never a suggestion or a draft."""
    hid=controller(phone)
    if (phone._hid_modal_hint or hid.interrupted_view(tree,package)
            or phone.keyboard_visible() is not False
            or b"search" not in phone.focused_component(package)[1].lower()):
        return
    rows=[n for n in tree.iter("node") if n.get("package")==package and n.get("visible-to-user")!="false"]
    if sum(n.get("class","").endswith(("EditText","AutoCompleteTextView")) for n in rows)!=1:return
    from ..device.text_input import EditorUnavailable,DraftInUse
    try:_,field=hid.require_editor(package,search=True,_tree=tree)
    except (EditorUnavailable,DraftInUse):return
    w,h=hid.display().width,hid.display().height
    left,top,right,bottom=bounds(field)
    if (field.get("clickable")!="true" or not (0<=left<right<=w and right-left>.18*w)
            or not 0<=top<bottom<=.20*h):return
    # Some skins expose the visible submit label inside a clickable parent.
    # This identifies the row only. It does not grant any tap.
    labels=[n for n in rows if n.get("enabled")=="true" and label(n) in ("搜索","Search")
            and len(b:=bounds(n))==4 and right<=b[0]<b[2]<=w and 0<=b[1]<b[3]<=.22*h
            and top<centre(n)[1]<bottom and centre(n)[0]>=.65*w]
    if len(labels)==1 and bottom>.04*h:return bottom/h


def search_writer(phone, platform, keyword):
    hid = controller(phone)
    package = APPS[platform]
    # Prepare first so a missing keyboard cannot start a partial search.
    buttons=[]
    def remember(tree,field):
        # This Douyin view ignores ENTER. Reuse the required editor snapshot
        # to select the right-hand Search control on exactly the same row.
        if platform!="douyin" or not field.get("resource-id","").endswith("/et_search_kw"):
            return
        _,top,right,bottom=bounds(field)
        buttons.extend(centre(n) for n in tree.iter("node") if n.get("package")==package
                       and label(n)=="搜索" and n.get("enabled")=="true"
                       and n.get("visible-to-user")!="false" and len(bounds(n))==4
                       and bounds(n)[0]>=right and top<centre(n)[1]<bottom)
        if len(buttons)!=1:
            raise LayoutUnavailable
        buttons[0]=safe_point(phone,tree,package,buttons[0])
    write = hid.prepare_text(keyword, package, search=True, search_field=remember)
    return write,buttons


def search(phone, platform, keyword, pause):
    package = APPS[platform]
    write,buttons = search_writer(phone,platform,keyword)
    phone.launch(package)
    phone.pause(1.4)
    open_target(phone, platform, "search")
    phone.pause(.55)
    write()
    if buttons:
        phone.tap(*buttons[0])
    else:
        phone.key("ENTER")
    phone.pause(pause)


def feed(phone, platform, pause):
    phone.launch(APPS[platform])
    phone.pause(pause)
    open_target(phone, platform, "feed")
