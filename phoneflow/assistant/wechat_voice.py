"""One explicitly selected native WeChat voice-to-text conversion."""
from ..device.android import LayoutUnavailable
from ..adapters import wechat_context_visual as visual
from .wechat_media import attachment_index

PKG="com.tencent.mm"
CUE="\u53ef\u65b9\u8a00\u8f6c\u6587\u5b57"
CONVERT="\u8f6c\u6587\u5b57"
MENU={"\u6536\u85cf","\u8f6c\u53d1","\u591a\u9009","\u5220\u9664"}


def unique(points):
    return points[0] if len(points)==1 else None


def current_chat(phone,name):
    from ..device.windows_ocr import locations
    png=phone.capture(PKG)
    if not (visual.title_matches(locations(png,(.27,.039,.46,.052),min(4,phone.control.remaining()),"en-US"),name)
            or visual.title_matches(locations(png,(.12,.02,.76,.105),min(4,phone.control.remaining())),name)):
        raise LayoutUnavailable
    return png


def cue_point(lines,w,top,bottom):
    return unique([pt for text,pt in lines if text.lstrip(" .\uff0e\u00b7")==CUE
                   and .45*w<pt[0]<.82*w and top<=pt[1]<=bottom])


def convert_menu(lines):
    words={t.strip() for t,_ in lines}
    if len(words&MENU)<2:return None
    return unique([pt for t,pt in lines if t.strip()==CONVERT])


def convert(phone,w,h,data,top,bottom,name):
    from ..device.windows_ocr import locations,pixels
    before=phone.focused_component(PKG)
    png=current_chat(phone,name)
    point=cue_point(locations(png,(.45,.12,.45,.82),min(4,phone.control.remaining())),w,top,bottom)
    if point is None:
        if not visual.voice_icon(w,h,data,top,bottom):raise LayoutUnavailable
        # One native long press, never play voice by tapping its bubble.
        phone.swipe(round(w*.24),(top+bottom)//2,round(w*.24),(top+bottom)//2,650);phone.pause(.5)
        if phone.focused_component(PKG)!=before:raise LayoutUnavailable
        menu=phone.capture(PKG)
        labels=locations(menu,(.03,.06,.94,.88),min(4,phone.control.remaining()))
        point=convert_menu(labels)
        if point is None:raise LayoutUnavailable
    phone.tap(*point);phone.pause(.8)
    for attempt in range(4):
        if phone.focused_component(PKG)!=before:raise LayoutUnavailable
        png=current_chat(phone,name);W,H,pixels_now=pixels(png,min(4,phone.control.remaining()))
        rows,_,regions=visual.extract(W,H,locations(png,(.10,.10,.80,.845),min(4,phone.control.remaining())),pixels_now,with_regions=True)
        # Same exact chat and one nearby customer voice; do not use random
        # new standalone text as the transcription of the chosen bubble.
        matches=[row for row,box in zip(rows,regions) if row.get("speaker")=="customer" and row.get("type")=="voice"
                 and abs(box[1]/H-top/h)<.16 and isinstance(row.get("transcript"),str) and row["transcript"].strip()]
        if len(matches)==1:return matches[0]["transcript"][:2500]
        if attempt<3:phone.pause(.85)
    raise LayoutUnavailable


def capture(phone,ctx,launch,account,name,settings,current,*,selected=None,list_only=False):
    idx=attachment_index(current,"voice",selected)
    if idx is None:raise LayoutUnavailable
    if selected is not None:
        from .wechat_media import media_choices
        if not any(c["index"]==idx and c["kind"]=="voice" for c in media_choices(current)):raise LayoutUnavailable
    start=current.get("current_view_start",0);answers=[]
    def latest(w,h,data,messages,missed,regions):
        if messages!=current["messages"][start:] or missed!=current.get("unclassified_lines",0):raise LayoutUnavailable
        row=messages[idx-start];side,top,bottom,kind=regions[idx-start]
        if side!="customer" or kind!="voice":raise LayoutUnavailable
        text=row.get("transcript")
        if isinstance(text,str) and text.strip():answers.append({"kind":"native_voice_transcript","text":text[:2500],"new_conversion":False})
        else:answers.append({"kind":"native_voice_transcript","text":convert(phone,w,h,data,top,bottom,name),"new_conversion":True})
    result=visual.read(phone,ctx,launch,account,name,settings,max_screens=1,latest_view=latest,**({"list_only":True} if list_only else {}))
    if len(answers)!=1 or result["messages"]!=current["messages"][start:]:raise LayoutUnavailable
    return idx,answers[0]
