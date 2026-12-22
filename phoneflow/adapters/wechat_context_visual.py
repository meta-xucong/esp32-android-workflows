"""Read only the selected WeChat chat's currently visible text bubbles."""
from collections import Counter
from ..device.android import LayoutUnavailable
from ..device.commands import CommandTimeout
from .wechat_inbox_visual import PKG, button, REGIONS


def title_matches(lines,name):
    return sum(t==name for t,_ in lines)==1


def rgb(data,w,x,y):
    i=4*(y*w+x)
    return tuple(data[i:i+3])


def runs(w,h,data,side):
    rail=(.181,.189,.197) if side=="customer" else (.803,.811,.819)
    background=Counter(rgb(data,w,round(w*.50),y) for y in range(round(h*.12),round(h*.94),5)).most_common(1)[0][0]
    out=[]
    for y in range(round(h*.12),round(h*.945)):
        colors=[rgb(data,w,round(w*x),y) for x in rail]
        def bubble(v):
            b,g,r=v
            delta=max(abs(a-c) for a,c in zip(v,background))
            if side=="customer":
                return max(v)-min(v)<=9 and 15<=delta<=90
            return g-r>=23 and g-b>=27 and delta>=25
        if sum(bubble(v) for v in colors)>=2:
            if out and y-out[-1][-1]<=4:
                out[-1].append(y)
            else:
                out.append([y])
    return [(a[0],a[-1]) for a in out if len(a)>=h*.012]


def media_regions(w,h,lines,data):
    """Identify large image/file cards adjacent to a visible sender avatar.

    The ordinary text-bubble palette alone is insufficient: screenshots and
    pictures can contain OCR-like words or even a strip matching bubble color.
    Require avatar evidence, contiguous content area and a distinct card
    appearance; uncertain regions remain unreadable, never invented text.
    """
    from re import search
    regions=[]
    for side,avatar_rail,content_rail,gap in (
        ("customer",(.045,.065,.085,.105),(.166,.18,.20,.22),.145),
        ("operator",(.88,.90,.925,.945),(.78,.80,.82,.835),.855)):
        background=Counter(rgb(data,w,round(w*gap),y) for y in range(round(h*.10),round(h*.94),7)).most_common(1)[0][0]
        def delta(v):return max(abs(a-b) for a,b in zip(v,background))
        def bubble(v):
            b,g,r=v; d=delta(v)
            return max(v)-min(v)<=9 and 15<=d<=90 if side=="customer" else g-r>=23 and g-b>=27 and d>=25
        avatars=[]
        for y in range(round(h*.09),round(h*.943),2):
            if sum(delta(rgb(data,w,round(w*x),y))>=22 for x in avatar_rail)<2:continue
            if avatars and y-avatars[-1][-1]<=8:avatars[-1].append(y)
            else:avatars.append([y])
        spans=[(a[0],a[-1]) for a in avatars if w*.045<=a[-1]-a[0]<=w*.14]
        if not spans:continue
        groups=[]
        for y in range(round(h*.09),round(h*.943),5):
            colors=[rgb(data,w,round(w*x),y) for x in content_rail]
            if sum(delta(v)>=15 for v in colors)<2:continue
            score=sum(delta(v)>=15 and not bubble(v) for v in colors)/len(colors)
            if groups and y-groups[-1][-1][0]<=15:groups[-1].append((y,score))
            else:groups.append([(y,score)])
        for group in groups:
            top,bottom=group[0][0],group[-1][0]
            if bottom-top<w*.14 or not any(top-w*.06<=a<=top+w*.09 and b>=top for a,b in spans):continue
            # Keep the detection aligned to the adjacent sender avatar; a
            # large card on the opposite side cannot be attributed to this side.
            def within(x,y):
                return top-w*.012<=y<=bottom+w*.012 and ((.13*w<x<.77*w) if side=="customer" else (.23*w<x<.87*w))
            words=" ".join(t for t,(x,y) in lines if within(x,y))
            file_marker=bool(search(r"(?:\.(?:xlsx?|docx?|pdf|pptx?|zip|rar|txt|csv)\b)|(?:[KMG]B.{0,10}(?:未下载|下载中))",words,flags=2))
            color_score=sum(value for _,value in group)/len(group)
            if file_marker and color_score<.35:kind="file"
            elif color_score>=.35:kind="image"
            else:continue
            regions.append((side,top,bottom,kind))
    return regions


def extract(w,h,lines,data,limit=20,*,with_regions=False):
    media=media_regions(w,h,lines,data)
    def overlaps(side,top,bottom):
        return any(s==side and top<=b and bottom>=a for s,a,b,_ in media)
    bands={side:[(top,bottom) for top,bottom in runs(w,h,data,side) if not overlaps(side,top,bottom)]
           for side in ("customer","operator")}
    grouped={}
    missed=0
    for text,(x,y) in sorted(lines,key=lambda row:row[1][1]):
        if not text.strip() or not h*.13<y<h*.943:
            continue
        if any(top-w*.012<=y<=bottom+w*.012 and ((.13*w<x<.77*w) if side=="customer" else (.23*w<x<.87*w))
               for side,top,bottom,_ in media):
            continue
        matches=[(side,top,bottom) for side,items in bands.items() for top,bottom in items
                 if top<=y<=bottom and (.17*w<x<.80*w)]
        if len(matches)!=1:
            if not (.40*w<x<.60*w):
                missed+=1
            continue
        grouped.setdefault(matches[0],[]).append(text.strip())
    # An actual detected bubble without readable characters is not an empty
    # conversation or a known image/voice. Keep an explicit placeholder.
    rows=[];regions=[]
    for side,top,bottom,kind in sorted(media+[(side,top,bottom,None) for side,items in bands.items()
                                             for top,bottom in items],key=lambda item:item[1]):
        regions.append((side,top,bottom,kind))
        if kind:
            rows.append({"speaker":side,"type":kind,"text":None})
            continue
        values=grouped.get((side,top,bottom))
        if values:rows.append({"speaker":side,"text":"\n".join(values)})
        else:rows.append({"speaker":side,"type":"unreadable","text":None});missed+=1
    if with_regions:return rows[-limit:],missed,regions[-limit:]
    return rows[-limit:],missed


def text_anchor(row):
    """Only described, readable text from a classified participant is evidence."""
    if (not isinstance(row,dict) or row.get("speaker") not in {"customer","operator"}
            or row.get("type","text")!="text" or not isinstance(row.get("text"),str)
            or not row["text"].strip()):
        return None
    return row["speaker"],row["text"]


def message_shape(row):
    anchor=text_anchor(row)
    if anchor is not None:return ("text",*anchor)
    if isinstance(row,dict) and row.get("speaker") in {"customer","operator"} and row.get("type") in {
            "image","file","voice","video","sticker"} and row.get("text") is None:
        return (row["type"],row["speaker"],None)
    return None


def join_older(older,newer):
    """Join only a unique text overlap; media may safely lie outside it."""
    if not older or not newer or older==newer:return None
    a=[message_shape(row) for row in older];b=[message_shape(row) for row in newer]
    if None in a or None in b:return None
    overlaps=[]
    # Include lookalike media shapes when assessing ambiguity, but never
    # use a media shape as positive evidence that the two messages match.
    for n in range(2,min(len(a),len(b))+1):
        if a[-n:]==b[:n]:overlaps.append(n)
    if len(overlaps)!=1:return None
    n=overlaps[0]
    anchors=[text_anchor(m) for m in newer[:n]]
    if None in anchors or len(set(anchors))<2 or len(older)<=n:return None
    return older[:-n]+newer


def collect_history(messages,missed,fetch_older,*,max_screens=3,limit=20):
    """Keep the latest view even if the older view or its overlap is uncertain."""
    initial=list(messages[-limit:]);rows=initial;views=1
    def needs_older():
        return bool(rows and rows[-1].get("speaker")=="customer" and
                    not any(m.get("speaker")=="operator" for m in rows))
    while needs_older() and not missed and len(rows)<limit and views<max_screens:
        page=fetch_older()
        if page is None:break
        views+=1
        older,unknown=page
        if unknown:break
        combined=join_older(older,rows)
        if combined is None:break
        rows=combined[-limit:]
    return {"messages":rows,"unclassified_lines":missed,
            "coverage":"bounded_recent" if len(rows)>len(initial) else "visible_only",
            "unread_boundary":"unknown","context_screens":views,
            "history_gap":needs_older(),"current_view_start":len(rows)-len(initial)}


def select_point(name, lines, refine, w,h):
    exact=[]
    for text,(x,y) in lines:
        if not (.16*w<x<.73*w and .095*h<y<.86*h):
            continue
        if text==name:
            exact.append((x,y))
        elif "_" in name and text in {name.replace("_"," "),name.replace("_","")}:
            for offset,width,height in ((.032,.41,.056),(.018,.30,.036)):
                results=[p for t,p in refine((.14,max(.08,y/h-offset),width,height),"en-US")
                         if t==name and abs(p[1]-y)<=h*.02]
                if results:
                    exact.extend(results)
                    break
    exact=sorted(exact,key=lambda p:p[1])
    groups=[]
    for p in exact:
        if not groups or abs(groups[-1][-1][1]-p[1])>h*.012:
            groups.append([p])
        else:
            groups[-1].append(p)
    return groups[0][-1] if len(groups)==1 else None


def read(phone,ctx,launch,account,name,settings=None,*,max_screens=3,latest_view=None):
    from ..device.windows_ocr import locations,pixels
    def screenshot():
        png=phone.capture(PKG)
        w,h,data=pixels(png,min(4,ctx.control.remaining()))
        return png,w,h,data
    def ocr(png,region,language="zh-Hans-CN"):
        return locations(png,region,min(4,ctx.control.remaining()),language)
    def title(png):
        return title_matches(ocr(png,(.27,.039,.46,.052),"en-US"),name) or title_matches(
            ocr(png,(.12,.02,.76,.105),"zh-Hans-CN"),name)
    launch(ctx,account=account)
    phone.pause(.7)
    searched=False
    png,w,h,data=screenshot()
    if not title(png):
        from .wechat_inbox_visual import recover_list
        def confirmed_list(png,w,h,data):
            return recover_list(phone,ctx,png,w,h,data)
        try:
            png,w,h,data=confirmed_list(png,w,h,data)
        except LayoutUnavailable:
            # A failed exact search may still be on its own verified overlay.
            # Exit it, never press Back on an arbitrary screen.
            for attempt in range(2):
                phone.require_focus(PKG,activity="FTSMainUI")
                phone.key("BACK")
                phone.pause(.55)
                try:
                    png,w,h,data=confirmed_list(*screenshot())
                    break
                except LayoutUnavailable:
                    if attempt==1:raise
        def find_on_view():
            button(ocr(png,(0,.89,1,.11)),w,h)
            for region in REGIONS:
                rows=ocr(png,region,"en-US")+ocr(png,region,"zh-Hans-CN")
                pt=select_point(name,rows,lambda reg,lang:ocr(png,reg,lang),w,h)
                if pt is not None:return pt
            return None
        pt=find_on_view()
        if pt is None:
            # A returning conversation can lose its unread badge and be off-screen.
            # Search known list viewports before using an IME-dependent search field.
            for direction in (1,1,1,-1,-1,-1,-1):
                phone.require_focus(PKG,activity="LauncherUI")
                start,end=(round(h*.31),round(h*.76)) if direction==1 else (round(h*.76),round(h*.31))
                phone.swipe(w//2,start,w//2,end,430)
                phone.pause(.6)
                png,w,h,data=confirmed_list(*screenshot())
                pt=find_on_view()
                if pt is not None:break
        if pt is None:
            # Reuse exact configured contact search rather than tapping a stale row.
            if not settings or settings.get("search_mode")!="windows_ocr":raise LayoutUnavailable
            from .wechat_dialog import Handset,locate
            source=Handset(phone,launch,settings)
            _,candidate,state=locate(source,ctx,account,name,"contact")
            if state!="unique" or candidate is None:raise LayoutUnavailable
            source.open(candidate)
            searched=True
        else:
            phone.require_focus(PKG,activity="LauncherUI")
            phone.tap(*pt)
        phone.pause(.7)
        png,w,h,data=screenshot()
        if not title(png):
            raise LayoutUnavailable
    # Include the newest visible conversation, but not the composer. Only
    # fetch older text if the customer's messages extend beyond this viewport.
    lines=ocr(png,(.10,.12,.80,.825))
    if latest_view is None:
        messages,missed=extract(w,h,lines,data)
    else:
        messages,missed,regions=extract(w,h,lines,data,with_regions=True)
        if messages:latest_view(w,h,data,messages,missed,regions)
    if not messages:raise LayoutUnavailable
    swipes=0;restorable=True
    def fetch_older():
        nonlocal swipes,restorable
        if ctx.control.remaining()<12:return None
        try:
            phone.require_focus(PKG)
            phone.swipe(w//2,round(h*.34),w//2,round(h*.76),600)
            swipes+=1
            phone.pause(.65)
            older_png,ow,oh,older_data=screenshot()
            if not title(older_png):
                restorable=False
                return None
        except (LayoutUnavailable,CommandTimeout,TimeoutError):
            # The current screen is no longer confirmed. Preserve previously
            # observed text without moving on an uncertain interface.
            restorable=False
            return None
        try:return extract(ow,oh,ocr(older_png,(.10,.12,.80,.825)),older_data)
        except TimeoutError:return None
    result=collect_history(messages,missed,fetch_older,max_screens=max_screens)
    if not restorable:return result
    # Return to the latest area after our own bounded older-page gestures;
    # don't issue extra verification captures or press into another app.
    for _ in range(swipes):
        try:
            phone.require_focus(PKG)
            phone.swipe(w//2,round(h*.76),w//2,round(h*.34),600)
            phone.pause(.4)
        except (LayoutUnavailable,CommandTimeout):
            # Optional viewport restoration cannot discard already read text
            # or authorize guessed recovery gestures.
            return result
    phone.key("BACK")
    phone.pause(.4)
    if searched:
        # Exit a verified search-results overlay, not an unrelated window.
        try:phone.require_focus(PKG,activity="FTSMainUI")
        except LayoutUnavailable:pass
        else:
            phone.key("BACK")
            phone.pause(.4)
    return result
