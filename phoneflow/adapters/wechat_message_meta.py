"""Visible WeChat media metadata is never a substitute for content."""
import re
import unicodedata

_FILE=re.compile(r'[^/:*?"<>|]{1,180}\.(?:txt|pdf|docx?|xlsx?|pptx?|csv|zip|rar)',re.I)
_DURATION=re.compile(r"([1-9]|[1-5][0-9]|60)\s*(?:[\"″]|''|\u79d2)")
READABLE_EXTS={"txt","pdf","docx","doc"}


def filename(words):
    names=set()
    for word in words:
        if not isinstance(word,str):continue
        value=unicodedata.normalize("NFKC",word.strip())
        value=re.sub(r"[\u00b7\u2022](?=(?:txt|pdf|docx?|xlsx?|pptx?|csv|zip|rar)$)",".",value,flags=re.I)
        if value.startswith("\u6587\u4ef6:"):value=value[3:].strip()
        if chr(92) in value or any(ord(ch)<32 for ch in value):continue
        if value in {".",".."} or "..." in value or "\u2026" in value or not _FILE.fullmatch(value):continue
        names.add(value)
    return next(iter(names)) if len(names)==1 else None


def duration(words):
    values=set()
    for word in words:
        if not isinstance(word,str):continue
        value=word.strip()
        if value.startswith("[\u8bed\u97f3]"):value=value[4:].strip()
        if match:=_DURATION.fullmatch(value):values.add(int(match[1]))
    return next(iter(values)) if len(values)==1 else None


def readable_file(name):
    return isinstance(name,str) and filename([name])==name and name.rsplit(".",1)[-1].lower() in READABLE_EXTS


def semantic_quote(node):
    """Use a separate accessibility description, never ordinary message text."""
    desc=node.get("content-desc","").strip()
    if node.get("text","").strip():return None
    for prefix in ("\u5f15\u7528\u6d88\u606f\uff1a","\u5f15\u7528\u6d88\u606f:"):
        if desc.startswith(prefix):
            value=desc[len(prefix):].strip()
            if value:return value[:2000]
    return None


def video_timer(value):
    """Visible M:SS / H:MM:SS; a general chat timestamp is NOT a video marker."""
    from ..video_media_evidence import seconds
    if not isinstance(value,str):return None
    value=unicodedata.normalize("NFKC",value.strip())
    if not re.fullmatch(r"(?:\d{1,2}:)?\d{1,3}:\d{2}",value):return None
    result=seconds(value)
    return result if type(result) is int and result>0 else None


def video_tail(w,h,data,side,top,bottom,lines,next_avatar=None):
    """Recover a split thumbnail rail in a dark actual video card.

    A thumbnail's left rail can match the dark chat palette for a few rows.
    Only extend the same wide pixel-connected card to a visible duration and
    then require the original independent video marker. Never cross a new avatar.
    """
    from collections import Counter
    timers=[(x,y) for t,(x,y) in lines if video_timer(t) is not None and bottom<y<=min(h*.943,bottom+w*.24)]
    if not timers:return None
    stop=min(round(h*.943)-1,round(bottom+w*.28),next_avatar-1 if next_avatar is not None else h-1)
    if stop<=bottom:return None
    def point(x,y):
        i=4*(y*w+x);return tuple(data[i:i+3])
    gap=.145 if side=="customer" else .855
    lo,hi,rail=(.14,.77,.20) if side=="customer" else (.23,.86,.80)
    ys=list(range(top+5,bottom-5,max(3,(bottom-top)//40)))
    if len(ys)<3:return None
    bg=Counter(point(round(w*gap),y) for y in ys).most_common(1)[0][0]
    def diff(x,y):return max(abs(a-b) for a,b in zip(point(x,y),bg))
    cols=[]
    for x in range(round(lo*w),round(hi*w)):
        if sum(diff(x,y)>18 for y in ys)<len(ys)*.45:continue
        if cols and x-cols[-1][-1]<=5:cols[-1].append(x)
        else:cols.append([x])
    hits=[g for g in cols if g[0]<=rail*w<=g[-1] and g[-1]-g[0]>=w*.08]
    if len(hits)!=1:return None
    left,right=hits[0][0],hits[0][-1]+1
    clocks=[(x,y) for x,y in timers if left+.42*(right-left)<=x<right and y<stop]
    if len(clocks)!=1:return None
    _,clock_y=clocks[0]
    sample_x=list(range(left+max(2,(right-left)//10),right-max(2,(right-left)//10),max(1,(right-left)//14)))
    if len(sample_x)<5:return None
    # Bright/dark content may split one rail but a genuine same card still
    # spans several independent columns. An empty message gap is not bridged.
    full_rows=[];end=bottom;missing=0
    for y in range(bottom+1,stop+1,3):
        if sum(diff(x,y)>12 for x in sample_x)>=max(2,len(sample_x)//4):
            end=y;missing=0;full_rows.append(y)
        else:
            missing+=3
            if missing>w*.020:break
    if end<clock_y or end<bottom+10 or not full_rows:return None
    value=video_marker(w,h,data,side,top,end,lines)
    return (end,value) if value is not None else None


def video_card_shape(w,h,data,side,top,bottom):
    """Wide card bounds plus positive central play glyph, independent of OCR."""
    from collections import Counter
    if not (0<=top<bottom<h and bottom-top>=.14*w):return None
    def pixel(x,y):
        i=4*(y*w+x);return tuple(data[i:i+3])
    gap=.145 if side=="customer" else .855
    lo,hi,rail=(.14,.77,.20) if side=="customer" else (.23,.86,.80)
    ys=list(range(top+5,bottom-5,max(3,(bottom-top)//40)))
    if len(ys)<3:return None
    bg=Counter(pixel(round(w*gap),y) for y in ys).most_common(1)[0][0]
    groups=[]
    for x in range(round(lo*w),round(hi*w)):
        if sum(max(abs(a-b) for a,b in zip(pixel(x,y),bg))>18 for y in ys)<len(ys)*.45:continue
        if groups and x-groups[-1][-1]<=5:groups[-1].append(x)
        else:groups.append([x])
    hits=[g for g in groups if g[0]<=w*rail<=g[-1] and g[-1]-g[0]>=w*.08]
    if len(hits)!=1:return None
    left,right=hits[0][0],hits[0][-1]+1
    cx=(left+right)//2;cy=(top+bottom)//2
    # Bright right-pointing triangular glyph: actual white interior and
    # contrast at adjacent corners. Native player verification stays mandatory.
    for r in (max(5,round(w*.018)),max(7,round(w*.026)),max(9,round(w*.034))):
        if not (left+r<cx<right-r and top+r<cy<bottom-r):continue
        inside=[(-.55,-.45),(-.55,0),(-.55,.45),(-.10,-.20),(-.10,.20),(.22,0)]
        outside=[(.55,-.62),(.55,.62),(.10,-.75),(.10,.75),(.76,-.4),(.76,.4)]
        def bright(dx,dy):return min(pixel(cx+round(r*dx),cy+round(r*dy)))>=205
        if sum(bright(*pt) for pt in inside)>=5 and sum(bright(*pt) for pt in outside)<=2:return left,right,True
    return left,right,False


def video_play_ring(w,h,data,side,top,bottom):
    """Positive play triangle and thin circular native-style overlay.

    This marks a candidate when OCR lacks the duration; it can never certify
    playback or a video duration. The separate native player must prove both.
    """
    import math
    shape=video_card_shape(w,h,data,side,top,bottom)
    if not shape or not shape[2]:return False
    left,right,_=shape;cx=(left+right)//2;cy=(top+bottom)//2
    def white(x,y):
        i=4*(round(y)*w+round(x));return min(data[i:i+3])>=205
    angles=[i*math.tau/28 for i in range(28)]
    tolerance=max(2,round(w*.006))
    for radius in (w*f for f in (.038,.042,.046,.050,.054,.058,.062,.066)):
        if radius+2*tolerance>=min(cx-left,right-cx,cy-top,bottom-cy):continue
        ring=contrast=0
        for a in angles:
            X,Y=math.cos(a),math.sin(a)
            bright=any(white(cx+(radius+d)*X,cy+(radius+d)*Y) for d in range(-tolerance,tolerance+1))
            if bright:
                ring+=1
                if not (white(cx+(radius-2*tolerance)*X,cy+(radius-2*tolerance)*Y) and
                        white(cx+(radius+2*tolerance)*X,cy+(radius+2*tolerance)*Y)):contrast+=1
        if ring>=21 and contrast>=16:return True
    return False


def video_marker(w,h,data,side,top,bottom,lines):
    """Require one exact bottom-right duration plus actual visible play evidence."""
    if not (0<=top<bottom<h and bottom-top>=.14*w):return None
    if not any(video_timer(t) is not None and bottom-.30*(bottom-top)<=y<=bottom+w*.012 for t,(_,y) in lines):return None
    shape=video_card_shape(w,h,data,side,top,bottom)
    if shape is None:return None
    left,right,play=shape
    timers={video_timer(t) for t,(x,y) in lines if left+.42*(right-left)<=x<right and bottom-.26*(bottom-top)<=y<=bottom+w*.012}
    timers.discard(None)
    if len(timers)!=1:return None
    if play or any(t.strip() in {"[视频]","视频"} and left<=x<=right and top<=y<=bottom for t,(x,y) in lines):return next(iter(timers))
    return None
