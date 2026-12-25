"""Read one exact current WeChat file via its native read-only preview."""
import re
from ..device.android import LayoutUnavailable
from ..adapters import wechat_context_visual as visual
from ..adapters.wechat_message_meta import filename,readable_file
from .wechat_media import attachment_index,pixel

PKG="com.tencent.mm"
CARD=b"com.tencent.mm.ui.container.MMCommonActivity"
VIEW=b"com.tencent.mm.plugin.lite.ui.WxaLiteAppSheetUI"
PREVIEW="\u9884\u89c8";DOWNLOAD="\u4e0b\u8f7d"


def threshold_image(w,h,data,rect,threshold):
    from ..device.windows_ocr import region_jpeg
    l,t,r,b=rect;out=bytearray()
    for y in range(t,b):
        for x in range(l,r):
            v=0 if min(pixel(w,data,x,y))>threshold else 255
            out.extend((v,v,v,255))
    return region_jpeg(r-l,b-t,out,(0,0,r-l,b-t),5)


def green_button(w,h,data):
    rows=[]
    for y in range(round(h*.55),round(h*.85),3):
        xs=[]
        for x in range(round(w*.18),round(w*.82),3):
            b,g,r=pixel(w,data,x,y)
            if g>120 and g-r>60 and g-b>35:xs.append(x)
        if len(xs)*3>w*.30:
            if rows and y-rows[-1][-1][0]<=6:rows[-1].append((y,min(xs),max(xs)))
            else:rows.append([(y,min(xs),max(xs))])
    groups=[a for a in rows if a[-1][0]-a[0][0]>=h*.025]
    if len(groups)!=1:return None
    a=groups[0]
    return min(x[1] for x in a),a[0][0],max(x[2] for x in a)+1,a[-1][0]+1


def confirmed_card(phone,expected,*,button=False):
    from ..device.windows_ocr import pixels,locations
    if phone.focused_component(PKG)[1]!=CARD:raise LayoutUnavailable
    png=phone.capture(PKG)
    w,h,data=pixels(png,min(4,phone.control.remaining()))
    # The title in the actual native file card can be misread on a dark
    # background; isolate the title and use a thresholded second read.
    title_box=(round(.20*w),round(.287*h),round(.80*w),round(.340*h))
    title=threshold_image(w,h,data,title_box,160)
    name=filename(t for t,_ in locations(title,(0,0,1,1),min(4,phone.control.remaining())))
    if name!=expected:
        labels=locations(png,(.12,.27,.76,.10),min(4,phone.control.remaining()))
        name=filename(t for t,_ in labels)
    if name!=expected:raise LayoutUnavailable
    if not button:return None
    box=green_button(w,h,data)
    if not box:raise LayoutUnavailable
    crop=threshold_image(w,h,data,box,135)
    words=[t for t,_ in locations(crop,(0,0,1,1),min(4,phone.control.remaining()))]
    if words!=[PREVIEW]:raise LayoutUnavailable
    return (box[0]+box[2])//2,(box[1]+box[3])//2


def confirmed_view(phone):
    from ..device.windows_ocr import locations,pixels
    if phone.focused_component(PKG)[1]!=VIEW:raise LayoutUnavailable
    png=phone.capture(PKG)
    w,h,data=pixels(png,min(4,phone.control.remaining()))
    labels=locations(png,(.05,.04,.9,.88),min(4,phone.control.remaining()))
    header=[t for t,(x,y) in labels if .35*w<x<.65*w and .14*h<y<.23*h]
    if sum(t==PREVIEW for t in header)!=1:
        box=(round(w*.30),round(h*.15),round(w*.70),round(h*.22))
        crop=threshold_image(w,h,data,box,100)
        if [t for t,_ in locations(crop,(0,0,1,1),min(4,phone.control.remaining()))]!=[PREVIEW]:raise LayoutUnavailable
    return png


def white_bands(w,h,data):
    bands=[]
    for y in range(round(.22*h),h):
        if sum(min(pixel(w,data,x,y))>=230 for x in (round(.02*w),round(.035*w),round(.965*w),round(.98*w)))<3:continue
        if bands and y-bands[-1][-1]<=2:bands[-1].append(y)
        else:bands.append([y])
    return [(a[0],a[-1]+1) for a in bands if len(a)>h*.07]


def page_markers(lines,w):
    out=[]
    for text,(x,y) in lines:
        if not .35*w<x<.65*w:continue
        match=re.fullmatch(r"([1-9]\d?)\s*/\s*([1-9]\d?)",text.strip())
        if match:
            number,total=map(int,match.groups())
            if number<=total:out.append((number,total,y))
    return out


def collect_preview(phone,*,max_pages=8,max_screens=12,allow_excerpt=False):
    from ..device.windows_ocr import pixels,locations
    pages={};truncated=[];total=None;page_height=None;numbered=False;moved=False;gap_retries={}
    for attempt in range(max_screens):
        if phone.control.remaining()<7:break
        png=confirmed_view(phone);w,h,data=pixels(png,min(4,phone.control.remaining()))
        bands=white_bands(w,h,data)
        if not bands:
            phone.pause(.8)
            continue
        marks=page_markers(locations(png,(.03,.218,.94,.775),min(4,phone.control.remaining()),"en-US"),w)
        numbered=numbered or bool(marks)
        if allow_excerpt and not numbered and not moved and len(bands)==1:
            # TXT/Word preview may not expose page numbers. Read only the
            # verified native document canvas; never claim complete coverage
            # or scroll an unnumbered document as if it were PDF.
            top,bottom=bands[0]
            if bottom-top>=h*.20:
                region=(.04,top/h,.92,(bottom-top)/h)
                content="\n".join(t for t,_ in locations(png,region,min(4,phone.control.remaining())) if t.strip())
                status_only={"加载中","正在加载","预览失败","无法预览","暂无预览","文件已过期","打开失败"}
                if content.strip() and not any(line.strip(" …。.!") in status_only for line in content.splitlines()):
                    return {"pages":[],"excerpt":content[:4500],"total_pages":None,
                            "excerpt_truncated":len(content)>4500,"truncated_text_pages":[],
                            "coverage":"partial_visible_excerpt"}
            if attempt+1<max_screens:
                phone.pause(.8)
                continue
            raise LayoutUnavailable
        for top,bottom in bands:
            height=bottom-top
            valid=[(n,t,y) for n,t,y in marks if top<=y<bottom and y>=bottom-height*.10]
            if len(valid)!=1 or height<h*.4:continue
            n,t,_=valid[0]
            if n>max_pages or n in pages or total is not None and t!=total:continue
            if page_height is None:
                if n!=1:continue
                page_height=height;total=t
            if not .95<=height/page_height<=1.05:continue
            region=(.04,top/h,.92,max(.01,(height-max(1,round(height*.025)))/h))
            lines=locations(png,region,min(4,phone.control.remaining()))
            # Native preview OCR is a bounded reading, not original PDF text.
            content="\n".join(text for text,_ in lines if text.strip() and not re.fullmatch(r"\d+\s*/\s*\d+",text.strip()))
            if len(content)>=30:
                pages[n]=content[:4500]
                if len(content)>4500:truncated.append(n)
        if total is not None and all(n in pages for n in range(1,min(total,max_pages)+1)):break
        if attempt+1>=max_screens or phone.control.remaining()<10:break
        if not bands:break
        # Native scrolling may skip a page whose footer was clipped or missed
        # by OCR. As soon as a later verified page is seen, revisit the first
        # missing numbered page, without discarding the pages already read.
        # Keep the original time/screen budget and no more than two attempts.
        highest=max(pages,default=0)
        missing=next((n for n in range(1,highest) if n not in pages and gap_retries.get(n,0)<2),None)
        if missing is not None:
            gap_retries[missing]=gap_retries.get(missing,0)+1
            later=[(n,y) for n,t,y in marks if t==total and n>=missing]
            if later:
                n,y=min(later)
                estimated=y-(n-missing)*(page_height+round(h*.015))
                distance=max(round(h*.12),min(round(h*.62),round(h*.89-estimated)))
            else:distance=min(round(h*.60),max(round(h*.20),page_height))
            start=round(h*.25);end=start+distance
        else:
            start=round(h*.90);end=round(h*.25)
        phone.swipe(w//2,start,w//2,end,750);phone.pause(.6);moved=True
    if not pages:raise LayoutUnavailable
    return {"pages":[{"number":n,"text":pages[n]} for n in sorted(pages)],
            "total_pages":total,"missing_pages":[n for n in range(1,total+1) if n not in pages] if total else [],"truncated_text_pages":sorted(truncated),"coverage":"all_numbered_pages" if total and set(pages)==set(range(1,total+1)) else "partial_visible_pages"}


def open_document(phone,side,top,bottom,w,name,expected):
    from ..device.windows_ocr import locations
    if side!="customer" or not readable_file(expected):raise LayoutUnavailable
    before=phone.focused_component(PKG)
    phone.tap(round(w*.35),(top+bottom)//2);phone.pause(.6)
    if phone.focused_component(PKG)[0]!=before[0]:raise LayoutUnavailable
    point=confirmed_card(phone,expected,button=True)
    phone.tap(*point);phone.pause(1)
    result=None
    try:
        result=collect_preview(phone,allow_excerpt=expected.rsplit(".",1)[-1].lower() in {"txt","doc","docx"})
    finally:
        # Only leave the verified native viewer, then the exact file card.
        if phone.focused_component(PKG)==(before[0],VIEW):
            phone.key("BACK");phone.pause(.6)
        confirmed_card(phone,expected)
        phone.key("BACK");phone.pause(.6)
        if phone.focused_component(PKG)!=before:raise LayoutUnavailable
        png=phone.capture(PKG)
        if not (visual.title_matches(locations(png,(.27,.039,.46,.052),min(4,phone.control.remaining()),"en-US"),name)
                or visual.title_matches(locations(png,(.12,.02,.76,.105),min(4,phone.control.remaining())),name)):raise LayoutUnavailable
    return {"kind":"file_preview","filename":expected,**result}


def capture(phone,ctx,launch,account,name,settings,current,*,selected=None,list_only=False):
    idx=attachment_index(current,"file",selected)
    if idx is None:raise LayoutUnavailable
    if selected is not None:
        from .wechat_media import media_choices
        if not any(c["index"]==idx and c["kind"]=="file" for c in media_choices(current)):raise LayoutUnavailable
    start=current.get("current_view_start",0);results=[]
    def latest(w,h,data,messages,missed,regions):
        if messages!=current["messages"][start:] or missed!=current.get("unclassified_lines",0):raise LayoutUnavailable
        side,top,bottom,kind=regions[idx-start]
        if kind!="file":raise LayoutUnavailable
        results.append(open_document(phone,side,top,bottom,w,name,current["messages"][idx]["filename"]))
    result=visual.read(phone,ctx,launch,account,name,settings,max_screens=1,latest_view=latest,**({"list_only":True} if list_only else {}))
    if len(results)!=1 or result["messages"]!=current["messages"][start:]:raise LayoutUnavailable
    return idx,results[0]
