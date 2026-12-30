"""Local WeChat list recognition for phones with an empty Android view tree."""
import re
from collections import defaultdict

from ..device.android import LayoutUnavailable

PKG = "com.tencent.mm"
TABS = {"微信", "通讯录", "发现", "我"}
REGIONS = ((.145, .08, .31, .80), (.135, .08, .53, .80))


def red_boxes(w, h, pixels, region):
    # BGRA in memory. Use contiguous components, not "some red in this row".
    l, t, r, b = (round(v * d) for v, d in zip(region, (w, h, w, h)))
    red = set()
    for y in range(t, b):
        for x in range(l, r):
            i = 4 * (y*w+x)
            blue, green, value = pixels[i:i+3]
            if value >= 160 and value-green >= 90 and value-blue >= 65:
                red.add((x,y))
    result = []
    while red:
        point = red.pop()
        walk = [point]
        minx = maxx = point[0]
        miny = maxy = point[1]
        for x,y in walk:
            minx, maxx = min(minx,x),max(maxx,x)
            miny, maxy = min(miny,y),max(maxy,y)
            for next_ in ((x+1,y),(x-1,y),(x,y+1),(x,y-1)):
                if next_ in red:
                    red.remove(next_)
                    walk.append(next_)
        bw,bh = maxx-minx+1,maxy-miny+1
        if (.008*w <= bw <= .075*w and .005*h <= bh <= .035*h and .53 <= bw/bh <= 3.2
                and len(walk) >= .41*bw*bh and minx>l and maxx<r-1 and miny>t and maxy<b-1):
            result.append((minx,miny,maxx,maxy))
    return result


def button(labels,w,h,refine=None):
    def exact(rows):
        tabs={name for name,(x,y) in rows if name in TABS and y>h*.9}
        options=[(x,y) for name,(x,y) in rows if name=="微信" and w*.07<x<w*.19 and y>h*.93]
        return options[0] if len(tabs)>=3 and len(options)==1 else None
    found=exact(labels)
    if found is not None:return found
    if refine is not None:
        # Only retry a plausible native tab bar (two correctly positioned
        # anchors), never an arbitrary chat or drawer. Dark mode loses the
        # green active tab in a full-width OCR crop; one cell read fixes it.
        order=("微信","通讯录","发现","我")
        tabs={name for name,(x,y) in labels if name in order and y>h*.93 and order.index(name)*.25*w<x<(order.index(name)+1)*.25*w}
        if len(tabs)>=2:
            cells=list(labels)
            for i,name in enumerate(order):
                if name not in tabs:cells.extend(refine((.01+.25*i,.93,.23,.07)))
                found=exact(cells)
                if found is not None:return found
    raise LayoutUnavailable


def active_native_tab(w,h,data):
    """Confirm the active native tab when dark-mode heading OCR is unreliable.

    Used only after precise WeChat tab-bar labels/geometry have been verified.
    Distinct saturated green in exactly one cell identifies the selected
    native tab on the observed Android WeChat UI.
    """
    if not (640 <= w < h <= 3600) or len(data) != 4*w*h:return None
    fractions=[]
    for index in range(4):
        green=total=0
        for y in range(round(h*.905),round(h*.985),3):
            for x in range(round(w*(index*.25+.04)),round(w*(index*.25+.21)),3):
                blue,g,red=data[4*(y*w+x):4*(y*w+x)+3]
                total+=1
                if g>=100 and g-red>=30 and g-blue>=20:green+=1
        fractions.append(green/max(1,total))
    index=max(range(4),key=lambda i:fractions[i])
    first=fractions[index];others=[v for i,v in enumerate(fractions) if i!=index]
    return index if first>=.02 and max(others)<min(.012,first*.3) else None


def selected_wechat_tab(w,h,data):
    return active_native_tab(w,h,data)==0


def viewport_marker(w,h,data):
    """Coarse avatar rail only: dynamic unread badges/timestamps cannot force a repeat swipe."""
    if not (640<=w<h<=3600) or len(data)!=4*w*h:return None
    return tuple(tuple(data[4*(round(h*y/100)*w+round(w*x/100)):4*(round(h*y/100)*w+round(w*x/100))+3])
                 for y in range(12,87,2) for x in (7,9,11,13,15,17,19))


def same_viewport(before,after):
    if before is None or after is None or len(before)!=len(after):return False
    unchanged=sum(max(abs(a-b) for a,b in zip(x,y))<=24 for x,y in zip(before,after))
    return unchanged>=.94*len(before)


def list_heading(rows,w,h):
    return any(.025*h<=y<=.13*h and 0<=x<=w and re.fullmatch(
        r"微信(?:[（(]?[0-9]+[）)]?)?",t.strip()) for t,(x,y) in rows)


def verified_list_point(w,h,data,ocr):
    """Require actual selected tab or an exact main-list heading before motion."""
    point=button(ocr((0,.89,1,.11)),w,h,ocr)
    selected=active_native_tab(w,h,data)
    if selected==0:return point
    if selected is not None:raise LayoutUnavailable
    if list_heading(ocr((0,.025,1,.10)),w,h):
        return point
    raise LayoutUnavailable


def older_list_swipe(phone,w,h):
    """One direction only on a verified message list, never pull at its top."""
    phone.require_focus(PKG,activity="LauncherUI")
    if phone.keyboard_visible() is True:
        from ..device.commands import PhoneOwnerActive
        raise PhoneOwnerActive
    phone.guard_call(force=True)
    phone.swipe(w//2,round(h*.76),w//2,round(h*.31),430)
    phone.pause(.6)


def jump_unread_list(phone,point):
    """One verified native tab double-tap, never a downward pull-to-mini-program gesture."""
    phone.require_focus(PKG,activity="LauncherUI")
    if phone.keyboard_visible() is True:
        from ..device.commands import PhoneOwnerActive
        raise PhoneOwnerActive
    phone.guard_call(force=True)
    x,y=point
    from ..device.hid_control import controller
    hid = controller(phone)
    if hid is not None:
        hid.pointer("double", x, y)
    else:
        phone.shell("sh","-c",f"input tap {x} {y}; input tap {x} {y}")
    phone.pause(.85)



def page_matches(names, lines, boxes, w, h):
    positions=defaultdict(list)
    for text,(x,y) in lines:
        if not (.16*w<x<.73*w and .095*h<y<.86*h):
            continue
        for name in names:
            # Never infer an identity from a substring or substitute another name.
            if text == name:
                positions[name].append(y)
    result={}
    for name, points in positions.items():
        groups=[]
        for y in sorted(points):
            if not groups or y-groups[-1][-1]>h*.007:
                groups.append([y])
            else:
                groups[-1].append(y)
        for group in groups:
            y=sum(group)/len(group)
            hits=[box for box in boxes if w*.085<=(box[0]+box[2])/2<=w*.158 and
                  -h*.019<=((box[1]+box[3])/2-y)<=h*.005]
            result.setdefault(name,[]).append((len(hits)==1,None,False))
    return result


def recover_list(phone,ctx,png,w,h,data):
    """One recognized correction: the pull-down mini-program page, not an arbitrary BACK."""
    from ..device.windows_ocr import locations,pixels
    # WeChat subscriptions/news feed is a read-only activity, not a chat.
    # It was observed on the physical test phone after an unexpected tap.
    # A verified return from this exact activity is safe; never tap the feed,
    # notification, or guess from unrelated text. Reconfirm the real list.
    feed=(b"0",b"com.tencent.mm.plugin.brandservice.ui.flutter.BizFlutterTLFlutterViewActivity")
    try:focused=phone.focused_component(PKG)
    except (AttributeError,LayoutUnavailable):focused=None
    if focused==feed:
        if phone.keyboard_visible() is not False:raise LayoutUnavailable
        phone.guard_call(force=True)
        if phone.focused_component(PKG)!=feed:raise LayoutUnavailable
        phone.key("BACK");phone.pause(.6)
        png=phone.capture(PKG,activity="LauncherUI")
        w,h,data=pixels(png,min(4,ctx.control.remaining()))
        button(locations(png,(0,.89,1,.11),min(4,ctx.control.remaining())),w,h,lambda region:locations(png,region,min(4,ctx.control.remaining())))
        return png,w,h,data
    labels=locations(png,(0,.87,1,.13),min(4,ctx.control.remaining()))
    try:
        point=button(labels,w,h,lambda region:locations(png,region,min(4,ctx.control.remaining())))
    except LayoutUnavailable:
        modal=locations(png,(0,.35,1,.4),min(4,ctx.control.remaining()))
        stay=[p for t,p in modal if t=="留在微信"]
        if any(t=="已发送" for t,p in modal) and len(stay)==1:
            phone.require_focus(PKG)
            phone.tap(*stay[0])
            phone.pause(.6)
            png=phone.capture(PKG,activity="LauncherUI")
            w,h,data=pixels(png,min(4,ctx.control.remaining()))
            button(locations(png,(0,.89,1,.11),min(4,ctx.control.remaining())),w,h,lambda region:locations(png,region,min(4,ctx.control.remaining())))
            return png,w,h,data
        menu=[(x,y) for text,(x,y) in labels if text=="微信" and .35*w<x<.65*w and .90*h<y<.985*h]
        if any(t in {"通讯录","发现","我"} for t,p in labels):
            raise
        if len(menu)!=1:
            # Some versions show a full mini-program drawer without the
            # bottom-centre WeChat label. Require BOTH fixed headings.
            upper=locations(png,(.08,.12,.84,.26),min(4,ctx.control.remaining()))
            middle=locations(png,(.12,.20,.76,.60),min(4,ctx.control.remaining()))
            words={t for t,_ in upper+middle}
            if not {"最近使用的小程序","我的小程序"}<=words:
                raise LayoutUnavailable
        phone.require_focus(PKG,activity="LauncherUI")
        phone.key("BACK")
        phone.pause(.55)
        png=phone.capture(PKG,activity="LauncherUI")
        w,h,data=pixels(png,min(4,ctx.control.remaining()))
        button(locations(png,(0,.89,1,.11),min(4,ctx.control.remaining())),w,h,lambda region:locations(png,region,min(4,ctx.control.remaining())))
        return png,w,h,data

    else:
        selected=active_native_tab(w,h,data)
        if selected is not None and selected!=0:
            # An exact, positively identified other tab can be resolved with
            # one native tab tap, not a swipe in an unrelated page.
            phone.require_focus(PKG,activity="LauncherUI")
            phone.guard_call(force=True)
            if phone.keyboard_visible() is not False:
                from ..device.commands import PhoneOwnerActive
                raise PhoneOwnerActive
            if focused is not None and phone.focused_component(PKG)!=focused:raise LayoutUnavailable
            phone.tap(*point);phone.pause(.55)
            png=phone.capture(PKG,activity="LauncherUI")
            w,h,data=pixels(png,min(4,ctx.control.remaining()))
            button(locations(png,(0,.89,1,.11),min(4,ctx.control.remaining())),w,h,
                   lambda region:locations(png,region,min(4,ctx.control.remaining())))
            if not selected_wechat_tab(w,h,data):raise LayoutUnavailable
        return png,w,h,data


def scan(phone, ctx, launch, account, names, *, list_only=False):
    from ..device.windows_ocr import locations, pixels
    launch(ctx, account=account)
    phone.pause(.85)
    def snapshot():
        png=phone.capture(PKG)
        w,h,data=pixels(png,min(4,ctx.control.remaining()))
        if not 640<=w<h<=3600:
            raise LayoutUnavailable
        if list_only:
            # Restore only a confirmed chat/search overlay in the same WeChat
            # instance. Never open a conversation to decide whether it is unread.
            from .wechat_context_visual import CHAT_ACTIVITIES,embedded_composer
            try:instance=phone.focused_component(PKG)
            except (AttributeError,LayoutUnavailable):instance=None
            if isinstance(instance,tuple) and len(instance)==2:
                activity=instance[1]
                for _ in range(2):
                    footer=locations(png,(0,.89,1,.11),min(4,ctx.control.remaining()))
                    is_chat=activity in CHAT_ACTIVITIES
                    if activity==b"com.tencent.mm.ui.LauncherUI":
                        try:button(footer,w,h,lambda region:locations(png,region,min(4,ctx.control.remaining())))
                        except LayoutUnavailable:is_chat=embedded_composer(footer,w,h,data)
                        else:break
                    is_search=activity.endswith(b".FTSMainUI")
                    if not (is_chat or is_search):break
                    if phone.keyboard_visible() is not False or any(t=="发送" and x>w*.73 for t,(x,y) in footer):
                        from ..device.commands import PhoneOwnerActive
                        raise PhoneOwnerActive
                    phone.guard_call(force=True)
                    if phone.focused_component(PKG)!=(instance[0],activity):raise LayoutUnavailable
                    phone.key("BACK");phone.pause(.5)
                    png=phone.capture(PKG);w,h,data=pixels(png,min(4,ctx.control.remaining()))
                    current=phone.focused_component(PKG)
                    if current[0]!=instance[0]:raise LayoutUnavailable
                    activity=current[1]
        # We may start already inside one approved customer chat (e.g. after a
        # previous send). Leave it once, without treating it as an unread badge.
        if not list_only:
            header=locations(png,(.27,.039,.46,.052),min(4,ctx.control.remaining()),"en-US")
            if not any(t in TABS for t,p in header) and sum(t in names for t,p in header)==1:
                phone.require_focus(PKG)
                phone.key("BACK")
                phone.pause(.55)
                png=phone.capture(PKG)
                w,h,data=pixels(png,min(4,ctx.control.remaining()))
        png,w,h,data=recover_list(phone,ctx,png,w,h,data)
        def lines(region,language="zh-Hans-CN"):
            return locations(png,region,min(4,ctx.control.remaining()),language)
        p=(verified_list_point(w,h,data,lines) if list_only
           else button(lines((0,.89,1,.11)),w,h,lambda region:lines(region)))
        return w,h,data,lines,p
    def read(w,h,data,lines):
        marks=red_boxes(w,h,data,(.073,.08,.178,.88))
        if list_only and not marks:return {}
        rows=[]
        for region in REGIONS:
            for language in ("en-US","zh-Hans-CN"):
                rows.extend(lines(region,language))
        # OCR sometimes reads an underscore as a space at full-list scale.
        # Use the approximation only to recrop a nearby badge row; require the crop
        # to return the exact configured name, not the approximate text.
        checked=set()
        for text,(x,y) in tuple(rows):
            if not any(-h*.023 <= (top+bottom)/2-y <= h*.008 for _,top,_,bottom in marks):
                continue
            guesses=[n for n in names if "_" in n and text!=n and text in
                     {n.replace("_"," "),n.replace("_","")}]
            if len(guesses)!=1 or any(abs(old-y)<h*.007 for old in checked):
                continue
            checked.add(y)
            if len(checked)>5:
                break
            top=max(.08,y/h-.032)
            for exact,point in lines((.14,top,.41,.056),"en-US"):
                if exact==guesses[0] and abs(point[1]-y)<=h*.02:
                    rows.append((exact,point))
        exact_hits=page_matches(names,rows,marks,w,h)
        if list_only:return exact_hits
        # A visual badge beside an approximate OCR name is only a candidate for
        # the human's configured conversation, never an identity for opening/sending.
        # The selected context reader must still verify exact spelling and title.
        hints=[]
        for text,point in rows:
            matches=[n for n in names if "_" in n and text in {n.replace("_"," "),n.replace("_","")}]
            if len(matches)==1 and text not in names:
                hints.append((matches[0],point))
        for n,hits in page_matches(names,hints,marks,w,h).items():
            if n not in exact_hits:
                exact_hits[n]=hits
        return exact_hits

    try:
        w,h,data,lines,p=snapshot()
    except LayoutUnavailable:
        # A lock recovery or native app transition can leave a transient screen.
        # Read once more, without repeating a tap or launching another chat.
        phone.pause(.6)
        w,h,data,lines,p=snapshot()
    def flagged(hits):
        return len(hits)==1 and hits[0][0] if list_only else any(r[0] for r in hits)
    first = read(w,h,data,lines)
    flags={name:(None,"needs_review") for name,hits in first.items() if flagged(hits)}
    if list_only and not red_boxes(w,h,data,(.102,.875,.225,.968)):
        # No tab-level unread cue: do not search by name or churn through
        # unrelated conversations. Today's visible candidates still count.
        return flags,1,True,False
    if (list_only and flags) or set(flags) == set(names):
        return flags,1,True,False
    # The stock navigation double-tap only changes the list viewport.
    seen=[viewport_marker(w,h,data)]
    jumps=0
    for _ in range(6):
        nav=red_boxes(w,h,data,(.102,.875,.225,.968))
        if len(nav)!=1 or nav[0][2]<=p[0]:
            break
        jump_unread_list(phone,p)
        try:
            w,h,data,lines,p=snapshot()
        except LayoutUnavailable:
            return flags,1+jumps,True,bool(jumps)
        jumps+=1
        image=viewport_marker(w,h,data)
        flags.update({name:(None,"needs_review") for name,hits in read(w,h,data,lines).items()
                      if flagged(hits)})
        if any(same_viewport(old,image) for old in seen):break
        seen.append(image)
        if (list_only and flags) or set(flags)==set(names):
            break
    # Double-tap can repeatedly point to the first unread until it is opened.
    # Don't open unrelated chats just to cycle: scan a few list viewports instead.
    scrolls=0
    if set(flags)!=set(names) and not (list_only and flags):
        # The newer direction is an overscroll gesture at the actual list
        # top and opens mini-programs. The native unread jump above is the
        # only backwards navigation on a visual list with no native offset.
        # Scan older rows only and stop immediately at a stable viewport.
        for _ in range(3 if list_only else 4):
            older_list_swipe(phone,w,h)
            try:
                w,h,data,lines,p=snapshot()
            except LayoutUnavailable:
                return flags,1+jumps+scrolls,True,bool(jumps)
            scrolls+=1
            image=viewport_marker(w,h,data)
            flags.update({name:(None,"needs_review") for name,hits in read(w,h,data,lines).items()
                          if flagged(hits)})
            if (list_only and flags) or set(flags)==set(names):break
            if any(same_viewport(old,image) for old in seen):break
            seen.append(image)
    # A bounded set of viewports cannot certify the complete chat list or exact unread count.
    return flags,1+jumps+scrolls,True,bool(jumps)
