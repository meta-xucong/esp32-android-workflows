"""Read only the selected WeChat chat's currently visible text bubbles."""
from collections import Counter
from ..device.android import LayoutUnavailable
from ..device.commands import CommandTimeout,PhoneOwnerActive
from .wechat_inbox_visual import PKG, button, REGIONS
from . import wechat_message_meta as meta


# Native WeChat uses multiple exact chat activity names across phone builds.
CHAT_ACTIVITIES={b"com.tencent.mm.ui.chatting.ChattingUI",b"com.tencent.mm.ui.chatting.variants.ChattingMainUI"}


def title_matches(lines,name):
    return sum(t==name for t,_ in lines)==1


def rgb(data,w,x,y):
    i=4*(y*w+x)
    return tuple(data[i:i+3])


def runs(w,h,data,side):
    rail=(.16,.166,.172,.181,.189,.197) if side=="customer" else (.803,.811,.819,.823,.83,.838)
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
            card_words=[t for t,(x,y) in lines if within(x,y)]
            name=meta.filename(card_words)
            file_marker=bool(search(r"(?:[.\u00b7](?:xlsx?|docx?|pdf|pptx?|zip|rar|txt|csv)\b)|(?:[KMG]B.{0,10}(?:\u672a\u4e0b\u8f7d|\u4e0b\u8f7d\u4e2d))",words,flags=2))
            size_marker=any(search(r"\d+(?:[.\u00b7]\d+)?\s*[KMG]B",t,flags=2) for t in card_words)
            format_marker=bool(name and any(t.strip().upper()==name.rsplit(".",1)[-1].upper() for t in card_words))
            color_score=sum(value for _,value in group)/len(group)
            if (name and (size_marker or format_marker)) or file_marker and color_score<.35:kind="file"
            elif color_score>=.35:
                duration=meta.video_marker(w,h,data,side,top,bottom,lines)
                if duration is None:
                    next_avatar=min((a for a,b in spans if a>bottom),default=None)
                    tail=meta.video_tail(w,h,data,side,top,bottom,lines,next_avatar)
                    if tail is not None:bottom,duration=tail
                # Strong visible play-ring candidate can be selected for a
                # native player observation even when the printed duration is
                # unreadable. Unknown duration stays unknown until actual clock.
                kind="video" if duration is not None or meta.video_play_ring(w,h,data,side,top,bottom) else "image"
            else:continue
            regions.append((side,top,bottom,kind))
    return regions


def avatar_at(w,h,data,side,top):
    rail=(.04,.055,.07,.085,.10,.115) if side=="customer" else (.885,.90,.915,.93,.945,.96)
    gap=.145 if side=="customer" else .855
    samples=range(max(0,top+round(w*.008)),min(h,top+round(w*.095)),max(1,round(w*.006)))
    differences=[]
    for y in samples:
        bg=rgb(data,w,round(w*gap),y)
        differences.extend(max(abs(a-b) for a,b in zip(rgb(data,w,round(w*x),y),bg)) for x in rail)
    # Dark avatars may have no bright patch across an entire row; use
    # presence across the actual outer avatar area, not a single stroke.
    return bool(differences and sum(d>=12 for d in differences)>=len(differences)*.55
                and sum(d>=22 for d in differences)>=len(differences)*.40)


def voice_icon(w,h,data,top,bottom):
    # Observed left-hand voice wave: two or three centered bright strokes
    # increasing in height, within a one-row bubble. Do not use raw duration
    # text alone, which can be an ordinary dimension.
    if not .065*w<=bottom-top<=.135*w:return False
    mid=(top+bottom)//2;groups=[]
    for x in range(round(w*.174),round(w*.215)):
        ys=[y for y in range(max(0,mid-round(w*.029)),min(h,mid+round(w*.029))) if min(rgb(data,w,x,y))>135]
        if len(ys)<max(2,round(w*.002)):continue
        if groups and x-groups[-1][-1][0]<=max(2,round(w*.002)):groups[-1].append((x,min(ys),max(ys)))
        else:groups.append([(x,min(ys),max(ys))])
    if not 2<=len(groups)<=3:return False
    ext=[(min(a[1] for a in g),max(a[2] for a in g)) for g in groups]
    heights=[b-a+1 for a,b in ext]
    return (heights[0]<=w*.018 and heights[-1]>=w*.026 and heights[-1]>=heights[0]*1.8
            and all(abs((a+b)/2-mid)<=w*.012 for a,b in ext))


def tone(w,data,side,top,bottom):
    xs=(.162,.166,.170) if side=="customer" else (.823,.83,.838)
    ys=range(top+max(2,(bottom-top)//5),bottom-max(1,(bottom-top)//5),max(1,(bottom-top)//10))
    points=[rgb(data,w,round(w*x),y) for x in xs for y in ys]
    return Counter(points).most_common(1)[0][0] if points else None


def attach_supplements(w,h,data,rows,regions,missed):
    """Keep native voice transcription and gray quoted references attached."""
    result=[];boxes=[]
    for row,box in zip(rows,regions):
        side,top,bottom,kind=box
        if result and row.get("type","text")=="text" and isinstance(row.get("text"),str):
            previous=result[-1];prev_box=boxes[-1];ps,pt,pb,pk=prev_box
            nearby=side==ps and 0<=top-pb<=w*.07 and not avatar_at(w,h,data,side,top)
            if nearby and previous.get("type")=="voice":
                if (current_tone:=tone(w,data,side,top,bottom)) and current_tone==tone(w,data,side,pt,pb):
                    previous["transcript"]=row["text"]
                    continue
            if nearby and previous.get("type","text")=="text":
                # In this WeChat theme, the quote is a separate, darker
                # rectangle below the real bubble, with no sender avatar.
                prior=tone(w,data,side,pt,pb);current=tone(w,data,side,top,bottom)
                first=row["text"].splitlines()[0]
                import re
                marked=bool(re.match(r"^[^:：\n]{1,40}[:：]\s*.+",first))
                if (prior and current and marked and 5<=sum(prior)/3-sum(current)/3<=18
                        and max(current)-min(current)<=9):
                    previous["quote_text"]=row["text"]
                    continue
        result.append(row);boxes.append(box)
    return result,boxes,missed


def extract(w,h,lines,data,limit=20,*,with_regions=False):
    media=media_regions(w,h,lines,data)
    def overlaps(side,top,bottom):
        return any(s==side and top<=b and bottom>=a for s,a,b,_ in media)
    bands={side:[(top,bottom) for top,bottom in runs(w,h,data,side) if not overlaps(side,top,bottom)]
           for side in ("customer","operator")}
    grouped={}
    missed=0
    voice_bands=set()
    for top,bottom in bands["customer"]:
        if avatar_at(w,h,data,"customer",top) and (
            voice_icon(w,h,data,top,bottom) or any(
                t.lstrip(" .\uff0e\u00b7")=="\u53ef\u65b9\u8a00\u8f6c\u6587\u5b57" and .45*w<x<.82*w and top<=y<=bottom for t,(x,y) in lines)):
            voice_bands.add(("customer",top,bottom))
    for text,(x,y) in sorted(lines,key=lambda row:row[1][1]):
        if text.lstrip(" .\uff0e\u00b7")=="\u53ef\u65b9\u8a00\u8f6c\u6587\u5b57" and any(a<=y<=b for _,a,b in voice_bands):continue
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
            row={"speaker":side,"type":kind,"text":None}
            if kind=="file":
                words=[t for t,(x,y) in lines if top<=y<=bottom and ((.13*w<x<.77*w) if side=="customer" else (.23*w<x<.87*w))]
                name=meta.filename(words)
                if name:row["filename"]=name
            elif kind=="video":
                duration=meta.video_marker(w,h,data,side,top,bottom,lines)
                if duration is not None:row["duration_seconds"]=duration
                elif meta.video_play_ring(w,h,data,side,top,bottom):row["video_hint"]="play_ring"
            rows.append(row)
            continue
        values=grouped.get((side,top,bottom))
        if (side,top,bottom) in voice_bands:
            row={"speaker":side,"type":"voice","text":None}
            seconds=meta.duration(values or [])
            if seconds is not None:row["duration_seconds"]=seconds
            rows.append(row);regions[-1]=(side,top,bottom,"voice")
        elif values:rows.append({"speaker":side,"text":"\n".join(values)})
        else:rows.append({"speaker":side,"type":"unreadable","text":None});missed+=1
    rows,regions,missed=attach_supplements(w,h,data,rows,regions,missed)
    if with_regions:return rows[-limit:],missed,regions[-limit:]
    return rows[-limit:],missed


def text_anchor(row):
    """Only described, readable text from a classified participant is evidence."""
    if (not isinstance(row,dict) or row.get("speaker") not in {"customer","operator"}
            or row.get("type","text")!="text" or row.get("quote_text") or not isinstance(row.get("text"),str)
            or not row["text"].strip()):
        return None
    return row["speaker"],row["text"]


def message_shape(row):
    anchor=text_anchor(row)
    if anchor is not None:return ("text",*anchor)
    if (isinstance(row,dict) and row.get("speaker") in {"customer","operator"}
            and row.get("type","text")=="text" and isinstance(row.get("text"),str)
            and isinstance(row.get("quote_text"),str) and row["quote_text"].strip()):
        return ("quoted",row["speaker"],row["text"],row["quote_text"])
    if isinstance(row,dict) and row.get("speaker") in {"customer","operator"} and row.get("type") in {
            "image","file","voice","video","sticker"} and row.get("text") is None:
        return (row["type"],row["speaker"],row.get("filename"),row.get("duration_seconds"))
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


def embedded_composer(footer,w,h,buf):
    """Prove this LauncherUI is a chat, rather than a list or search page."""
    from .wechat_inbox_visual import TABS
    if len({t for t,_ in footer if t in TABS})>=3:return False
    if any("按住" in t.replace(" ","") and ("转文字" in t.replace(" ","") or "说话" in t.replace(" ","")) for t,_ in footer):return True
    valid=0
    for yy in (.956,.968,.98):
        line=[rgb(buf,w,round(w*x),round(h*yy)) for x in (.19,.25,.32,.39,.46,.53,.60,.67,.74)]
        edge=rgb(buf,w,round(w*.125),round(h*yy))
        if max(max(c) for c in line)-min(min(c) for c in line)<=18 and max(abs(a-b) for a,b in zip(line[4],edge))>=7:valid+=1
    return valid>=2


def editor_empty_pixels(w,h,buf,ime_top,*,physical=False):
    """Conservative visual support for an empty WeChat composer above IME.
    Text/green Send control or uncertain geometry must never authorize Back.
    """
    if not (.35*h<ime_top<.88*h or physical and ime_top==h):return False
    from collections import Counter
    def at(x,y):return rgb(buf,w,round(x),round(y))
    # Exclude corners, emoji and cursor edge. Verify a uniform editor field.
    ys=range(round(ime_top-.047*h),round(ime_top-.023*h),max(1,round(h/1200)))
    xs=range(round(.15*w),round(.71*w),max(1,round(w/600)))
    colors=Counter(at(x,y) for y in ys for x in xs)
    if not colors:return False
    base,_=colors.most_common(1)[0];total=sum(colors.values())
    if max(base)-min(base)>18:return False
    # Any contrasting neutral glyphs inside the edit field prevent dismissal;
    # a thin green caret alone is allowed.
    dark_or_light=sum(n for c,n in colors.items() if max(abs(v-b) for v,b in zip(c,base))>28
                      and not (c[1]>c[0]+28 and c[1]>c[2]+28))
    if dark_or_light>max(2,total*.001):return False
    right=[at(x,y) for y in range(round(ime_top-.063*h),round(ime_top-.006*h),4)
           for x in range(round(.81*w),round(.98*w),4)]
    # Green filled Send button is a clear manual draft, even if OCR missed it.
    if not right or sum(g>r+35 and g>b+35 and g>100 for r,g,b in right)>.01*len(right):return False
    # The right slot needs a contrasting native add/control glyph rather
    # than an arbitrary blank area above an unrelated keyboard.
    contrast=sum(max(c)-min(c)<25 and abs(sum(c)/3-sum(base)/3)>60 for c in right)
    return contrast>=max(6,len(right)*.004)


def ime_preflight(phone,settings=None,target=None):
    """Leave configured IME untouched. Dismiss only a verified empty editor."""
    visible=getattr(phone,"keyboard_visible",lambda:None)
    if visible() is not True:return
    from .wechat import expected_android_user
    expected=expected_android_user(settings or {})
    try:instance=phone.focused_component(PKG)
    except (LayoutUnavailable,AttributeError):raise PhoneOwnerActive
    if expected is None or not isinstance(instance,tuple) or instance[0]!=expected:raise PhoneOwnerActive
    if instance[1] not in CHAT_ACTIVITIES|{b"com.tencent.mm.ui.LauncherUI",b"com.tencent.mm.plugin.fts.ui.FTSMainUI"}:raise PhoneOwnerActive
    def empty():
        from .wechat_views import visible as app_nodes,editor
        try:
            tree=phone.layout(timeout=3)
            focused=[n for n in app_nodes(tree) if editor(n) and n.get("focused")=="true"]
            if len(focused)==1:
                field=focused[0]
                if field.get("password")=="true":return False
                if field.get("text") is not None:
                    return not field.get("text").strip()
            if focused:return False
        except (LayoutUnavailable,CommandTimeout,AttributeError,TypeError):pass
        # OCR fallback is restricted to the actual editor strip; no chat
        # message body, notifications, or keyboard suggestions are read.
        try:
            from ..device.windows_ocr import locations,pixels
            top=phone.ime_top()
            if top is None:return False
            png=phone.capture(PKG);w,h,buf=pixels(png,4)
            if not (.35*h<top<.88*h):return False
            if instance[1] not in CHAT_ACTIVITIES:
                if instance[1]!=b"com.tencent.mm.ui.LauncherUI" or not target:return False
                if not (title_matches(locations(png,(.27,.039,.46,.052),4,"en-US"),target)
                        or title_matches(locations(png,(.12,.02,.76,.105),4),target)):return False
            region=(.12,max(0,(top-.063*h)/h),.86,.057)
            labels=locations(png,region,4)
            if any(t.strip() for t,_ in labels):return False
            return editor_empty_pixels(w,h,buf,top)
        except (LayoutUnavailable,CommandTimeout,AttributeError,ValueError,IndexError,ImportError):return False
    if not empty():raise PhoneOwnerActive
    phone.guard_call(force=True)
    if phone.focused_component(PKG)!=instance or visible() is not True or not empty():raise PhoneOwnerActive
    phone.key("BACK");phone.pause(.45)
    if phone.focused_component(PKG)!=instance or visible() is not False:raise PhoneOwnerActive


def read(phone,ctx,launch,account,name,settings=None,*,max_screens=3,latest_view=None,prefer_search=False,stay=False,verify_unread=False,list_only=False):
    ime_preflight(phone,settings,name)
    from ..device.windows_ocr import locations,pixels
    def screenshot():
        png=phone.capture(PKG)
        w,h,data=pixels(png,min(4,ctx.control.remaining()))
        return png,w,h,data
    def ocr(png,region,language="zh-Hans-CN"):
        return locations(png,region,min(4,ctx.control.remaining()),language)
    def title(png):
        # On some WeChat builds, ChattingUI is embedded inside LauncherUI.
        # Distinguish that verified composer from the search query and list.
        try:user,activity=phone.focused_component(PKG)
        except LayoutUnavailable:return False
        if expected is not None and user!=expected:return False
        if activity not in CHAT_ACTIVITIES:
            if activity!=b"com.tencent.mm.ui.LauncherUI":return False
            try:phone.require_focus(PKG,activity="LauncherUI")
            except LayoutUnavailable:return False
            footer=ocr(png,(0,.89,1,.11))
            try:
                ww,hh,buf=pixels(png,min(4,ctx.control.remaining()))
                if not embedded_composer(footer,ww,hh,buf):return False
            except (LayoutUnavailable,ValueError,IndexError):return False
        return title_matches(ocr(png,(.27,.039,.46,.052),"en-US"),name) or title_matches(
            ocr(png,(.12,.02,.76,.105),"zh-Hans-CN"),name)
    searched=False
    native_unread=False
    current=None
    # Main Android user and the exact chat title must both match. Relaunching
    # an already verified chat can disturb the launcher/clone chooser and
    # consume the watch's latest viewport. A clone cannot take this shortcut.
    from .wechat import expected_android_user
    expected=expected_android_user(settings or {})
    if expected is not None:
        try:
            focused=phone.focused_component(PKG)
            if focused==(expected,b"com.tencent.mm.ui.transmit.SendAppMessageWrapperUI"):
                from .wechat import restore_sent_dialog
                restore_sent_dialog(phone,name,go_home=False,expected_user=expected)
                focused=phone.focused_component(PKG)
            if focused[0]==expected:
                # Reuse the actual correct instance on any page. The verified
                # list recovery below decides what is safe to do next.
                current=screenshot()
        except LayoutUnavailable:
            pass
    if current is None:
        launch(ctx,account=account)
        phone.pause(.7)
        current=screenshot()
    png,w,h,data=current
    if expected is not None and phone.focused_component(PKG)[0]!=expected:raise LayoutUnavailable
    verified_chat=title(png)
    # A nonempty manual editor also blocks automation when the IME is hidden.
    # Only the chat's bottom-right Send control, never a list message, counts.
    instance=phone.focused_component(PKG);activity=instance[1]
    embedded=False
    if activity==b"com.tencent.mm.ui.LauncherUI" and not verified_chat:
        footer=ocr(png,(0,.89,1,.11))
        try:embedded=embedded_composer(footer,w,h,data)
        except (ValueError,IndexError):embedded=False
    if activity in CHAT_ACTIVITIES or verified_chat or embedded:
        footer=ocr(png,(.72,.89,.28,.11))
        if any(t=="发送" and x>w*.73 and y>h*.9 for t,(x,y) in footer):raise PhoneOwnerActive
    if not verified_chat:
        if activity in CHAT_ACTIVITIES or embedded:
            if phone.keyboard_visible() is not False:raise PhoneOwnerActive
            phone.guard_call(force=True)
            if phone.focused_component(PKG)!=instance:raise LayoutUnavailable
            if embedded:
                # The host activity can also display the list, so re-verify
                # a fresh composer geometry before the one safe Back.
                p2,w2,h2,d2=screenshot()
                footer2=ocr(p2,(0,.89,1,.11))
                if not embedded_composer(footer2,w2,h2,d2):raise LayoutUnavailable
                if any(t=="发送" and x>w2*.73 for t,(x,y) in footer2):raise PhoneOwnerActive
            phone.key("BACK");phone.pause(.5)
            png,w,h,data=screenshot()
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
            if list_only:
                from .wechat_inbox_visual import verified_list_point
                verified_list_point(w,h,data,lambda region:ocr(png,region))
            else:button(ocr(png,(0,.89,1,.11)),w,h,lambda region:ocr(png,region))
            if list_only:
                rows=[row for region in REGIONS for lang in ("en-US","zh-Hans-CN") for row in ocr(png,region,lang)]
                return select_point(name,rows,lambda reg,lang:ocr(png,reg,lang),w,h)
            for region in REGIONS:
                rows=ocr(png,region,"en-US")+ocr(png,region,"zh-Hans-CN")
                pt=select_point(name,rows,lambda reg,lang:ocr(png,reg,lang),w,h)
                if pt is not None:return pt
            return None
        pt=find_on_view()
        if pt is None and not prefer_search:
            # A prior navigation can leave the desired row outside the viewport.
            # On visual list-only devices there is no trustworthy scroll offset;
            # a pull towards newer rows at top opens the mini-program drawer.
            # Try one native unread-list jump, then scan only older rows.
            from .wechat_inbox_visual import jump_unread_list,viewport_marker,same_viewport,older_list_swipe,verified_list_point
            point=(verified_list_point(w,h,data,lambda reg:ocr(png,reg)) if list_only
                  else button(ocr(png,(0,.89,1,.11)),w,h,lambda reg:ocr(png,reg)))
            if list_only and ctx.control.remaining()>=12:
                jump_unread_list(phone,point)
                png,w,h,data=confirmed_list(*screenshot())
                pt=find_on_view()
            seen=[viewport_marker(w,h,data)]
            for _ in range(0 if pt is not None else 10 if list_only else 4):
                if ctx.control.remaining()<12:break
                older_list_swipe(phone,w,h)
                png,w,h,data=confirmed_list(*screenshot())
                pt=find_on_view()
                if pt is not None:break
                marker=viewport_marker(w,h,data)
                if any(same_viewport(old,marker) for old in seen):break
                seen.append(marker)
        if pt is None:
            if list_only:raise LayoutUnavailable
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
            if phone.keyboard_visible() is True:raise PhoneOwnerActive
            if verify_unread:
                # A unique exact title and badge on the same verified list row
                # gives independent new-message evidence even after OCR drift.
                from .wechat_inbox_visual import red_boxes,page_matches
                marks=red_boxes(w,h,data,(.073,.08,.178,.88))
                hits=page_matches([name],[(name,pt)],marks,w,h).get(name,[])
                native_unread=len(hits)==1 and hits[0][0] is True
            phone.tap(*pt)
        phone.pause(.7)
        png,w,h,data=screenshot()
        if not title(png):
            raise LayoutUnavailable
    # Include the newest visible conversation, but not the composer. Only
    # fetch older text if the customer's messages extend beyond this viewport.
    lines=ocr(png,(.10,.10,.80,.845))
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
            current_user,current_activity=phone.focused_component(PKG)
            if expected is not None and current_user!=expected:
                restorable=False;return None
            if current_activity not in CHAT_ACTIVITIES:
                # Some Android versions embed both list and chat in LauncherUI.
                # A downward history swipe is safe only on the exact verified
                # chat, never if that same host has already returned to list.
                if current_activity!=b"com.tencent.mm.ui.LauncherUI" or not title(screenshot()[0]):
                    restorable=False;return None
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
    if verify_unread:result["verified_unread_badge"]=native_unread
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
    if stay:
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
