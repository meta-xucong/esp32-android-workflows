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


def button(labels,w,h):
    tabs = {name for name,(x,y) in labels if name in TABS and y > h*.9}
    options = [(x,y) for name,(x,y) in labels if name=="微信" and w*.07<x<w*.19 and y>h*.93]
    if len(tabs)<3 or len(options)!=1:
        raise LayoutUnavailable
    return options[0]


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
        button(locations(png,(0,.89,1,.11),min(4,ctx.control.remaining())),w,h)
        return png,w,h,data
    labels=locations(png,(0,.87,1,.13),min(4,ctx.control.remaining()))
    try:
        button(labels,w,h)
        return png,w,h,data
    except LayoutUnavailable:
        modal=locations(png,(0,.35,1,.4),min(4,ctx.control.remaining()))
        stay=[p for t,p in modal if t=="留在微信"]
        if any(t=="已发送" for t,p in modal) and len(stay)==1:
            phone.require_focus(PKG)
            phone.tap(*stay[0])
            phone.pause(.6)
            png=phone.capture(PKG,activity="LauncherUI")
            w,h,data=pixels(png,min(4,ctx.control.remaining()))
            button(locations(png,(0,.89,1,.11),min(4,ctx.control.remaining())),w,h)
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
        button(locations(png,(0,.89,1,.11),min(4,ctx.control.remaining())),w,h)
        return png,w,h,data


def scan(phone, ctx, launch, account, names):
    from ..device.windows_ocr import locations, pixels
    launch(ctx, account=account)
    phone.pause(.85)
    def snapshot():
        png=phone.capture(PKG)
        w,h,data=pixels(png,min(4,ctx.control.remaining()))
        if not 640<=w<h<=3600:
            raise LayoutUnavailable
        # We may start already inside one approved customer chat (e.g. after a
        # previous send). Leave it once, without treating it as an unread badge.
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
        p=button(lines((0,.89,1,.11)),w,h)
        return w,h,data,lines,p
    def read(w,h,data,lines):
        rows=[]
        for region in REGIONS:
            for language in ("en-US","zh-Hans-CN"):
                rows.extend(lines(region,language))
        marks=red_boxes(w,h,data,(.073,.08,.178,.88))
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
    first = read(w,h,data,lines)
    flags={name:(None,"needs_review") for name,hits in first.items() if any(r[0] for r in hits)}
    if set(flags) == set(names):
        return flags,1,True,False
    # The stock navigation double-tap only changes the list viewport.
    from hashlib import sha256
    seen={sha256(data[round(h*.08)*w*4:round(h*.88)*w*4]).digest()}
    jumps=0
    for _ in range(6):
        nav=red_boxes(w,h,data,(.102,.875,.225,.968))
        if len(nav)!=1 or nav[0][2]<=p[0]:
            break
        phone.require_focus(PKG,activity="LauncherUI")
        x,y=p
        phone.shell("sh","-c",f"input tap {x} {y}; input tap {x} {y}")
        phone.pause(.85)
        try:
            w,h,data,lines,p=snapshot()
        except LayoutUnavailable:
            return flags,1+jumps,True,bool(jumps)
        jumps+=1
        image=sha256(data[round(h*.08)*w*4:round(h*.88)*w*4]).digest()
        if image in seen:
            break
        seen.add(image)
        flags.update({name:(None,"needs_review") for name,hits in read(w,h,data,lines).items()
                      if any(r[0] for r in hits)})
        if set(flags)==set(names):
            break
    # Double-tap can repeatedly point to the first unread until it is opened.
    # Don't open unrelated chats just to cycle: scan a few list viewports instead.
    scrolls=0
    if set(flags)!=set(names):
        for direction in (1,1,1,1,-1,-1,-1,-1):
            phone.require_focus(PKG,activity="LauncherUI")
            x=w//2
            start,end=(round(h*.29),round(h*.78)) if direction==1 else (round(h*.78),round(h*.30))
            phone.swipe(x,start,x,end,430)
            phone.pause(.6)
            try:
                w,h,data,lines,p=snapshot()
            except LayoutUnavailable:
                return flags,1+jumps+scrolls,True,bool(jumps)
            scrolls+=1
            image=sha256(data[round(h*.08)*w*4:round(h*.88)*w*4]).digest()
            if image not in seen:
                seen.add(image)
                flags.update({name:(None,"needs_review") for name,hits in read(w,h,data,lines).items()
                              if any(r[0] for r in hits)})
            if set(flags)==set(names):
                break
    # A bounded set of viewports cannot certify the complete chat list or exact unread count.
    return flags,1+jumps+scrolls,True,bool(jumps)
