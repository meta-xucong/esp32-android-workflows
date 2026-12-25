"""Exact selected WeChat video preview: passive visual samples, never an audio transcript."""
import base64,hashlib,re,time,unicodedata
from ..device.android import LayoutUnavailable
from ..device.commands import CommandTimeout,PhoneOwnerActive,PhoneOwnerObserve,PhoneCallActive,PhoneCallStateUnknown,StopRequested,DeviceOffline,BudgetExpired
from ..adapters import wechat_context_visual as visual
from ..video_media_evidence import Position,seconds,valid_position
from . import wechat_media as media

PKG=visual.PKG
GALLERY={
    b"com.tencent.mm.ui.chatting.gallery.ImageGalleryUI",b".ui.chatting.gallery.ImageGalleryUI",
    b"com.tencent.mm.ui.chatting.gallery.ImagePreviewUI",b".ui.chatting.gallery.ImagePreviewUI",
}
MAX_SAMPLES=4
MAX_PASSIVE_SECONDS=12
PREFERRED_JPEG=22000
MAX_JPEG=40000
_PROGRESS=re.compile(r"(?:播放进度|Playback progress)\s*[:：]\s*((?:\d{1,2}:)?\d{1,3}:\d{2})\s*[/／]\s*((?:\d{1,2}:)?\d{1,3}:\d{2})",re.I)
_OCR_PROGRESS=re.compile(r"((?:\d{1,2}:)?\d{1,3}:\d{2})\s*[/／]\s*((?:\d{1,2}:)?\d{1,3}:\d{2})")


def position(text,*,explicit):
    if not isinstance(text,str):return None
    found=(_PROGRESS if explicit else _OCR_PROGRESS).fullmatch(unicodedata.normalize("NFKC",text.strip()))
    if not found:return None
    p=Position(*(seconds(t) for t in found.groups()))
    return p if valid_position(p) else None


def native_position(tree):
    from xml.etree.ElementTree import Element
    if not isinstance(tree,Element):return None
    nodes=[n for n in tree.iter("node") if n.get("package")==PKG and n.get("visible-to-user","true")!="false"]
    if any(n.get("class","").endswith("EditText") for n in nodes):return None
    seek=[n for n in nodes if n.get("class")=="android.widget.SeekBar"]
    return position(seek[0].get("content-desc",""),explicit=True) if len(seek)==1 else None


def embedded_controls(w,h,data,english,chinese):
    """Observed LauncherUI video footer, not arbitrary OCR on a chat.

    Require the paired slash clock, original-video affordance, a wide thin
    seekbar, and (for starting paused playback) its exact left play glyph.
    """
    times=[(p,x,y) for word,(x,y) in english if .15*w<x<.55*w and .77*h<y<.94*h
           and (p:=position(word,explicit=False)) is not None]
    if len(times)!=1 or not any("查看原视频" in word and .04*w<x<.50*w and .92*h<y<.99*h
                                for word,(x,y) in chinese):return None
    clock,_,cy=times[0]
    def pix(x,y):return data[(round(y)*w+round(x))*4:(round(y)*w+round(x))*4+3]
    xs=range(round(w*.24),round(w*.92),max(1,round(w*.013)))
    bar=[]
    for y in range(max(1,cy+round(h*.008)),min(h-1,cy+round(h*.033))):
        if sum(min(v:=pix(x,y))>=65 and max(v)-min(v)<=18 for x in xs)>=len(xs)*.76:
            bar.append(y)
    if not bar or max(bar)-min(bar)>w*.023:return None
    by=(min(bar)+max(bar))//2;cx=round(w*.105)
    play=None
    for radius in (round(w*.025),round(w*.033),round(w*.043)):
        if radius<=0:continue
        inside=[(-.50,-.40),(-.50,0),(-.50,.40),(0,-.16),(0,.16),(.25,0)]
        outside=[(.60,-.62),(.60,.62),(.1,-.76),(.1,.76),(.76,-.45),(.76,.45)]
        def bright(dx,dy):return min(pix(cx+radius*dx,by+radius*dy))>=205
        if sum(bright(*pt) for pt in inside)>=5 and sum(bright(*pt) for pt in outside)<=2:
            play=(cx,by);break
    return clock,play


def embedded_snapshot(phone,expected_component):
    from ..device.windows_ocr import pixels,locations
    phone.guard_call(force=True)
    if phone.focused_component(PKG)!=expected_component or phone.keyboard_visible() is not False:raise LayoutUnavailable
    png=phone.capture(PKG);w,h,data=pixels(png,min(4,phone.control.remaining()))
    english=locations(png,(0,.72,1,.25),min(4,phone.control.remaining()),"en-US")
    chinese=locations(png,(0,.85,1,.14),min(4,phone.control.remaining()),"zh-Hans-CN")
    control=embedded_controls(w,h,data,english,chinese)
    if phone.focused_component(PKG)!=expected_component:raise LayoutUnavailable
    return control,w,h,data


def player_sample(phone,expected_component,expected_duration,*,embedded=False):
    """Read only a stable verified native gallery; require actual playback clock."""
    from ..device.windows_ocr import pixels,locations
    if embedded:
        controls,w,h,data=embedded_snapshot(phone,expected_component)
        if controls is None:return None
        clock,_=controls
    else:
        phone.guard_call(force=True)
        if phone.focused_component(PKG)!=expected_component or phone.keyboard_visible() is not False:raise LayoutUnavailable
        try:tree=phone.layout(timeout=5)
        except (LayoutUnavailable,CommandTimeout):tree=None
        clock=native_position(tree)
        png=phone.capture(PKG)
        w,h,data=pixels(png,min(4,phone.control.remaining()))
        if clock is None:
            # OCR fallback only in an already verified gallery activity. The
            # exact slash-separated bottom playback clock is required, not a
            # guessed subtitle, duration badge, or timer in the chat list.
            if expected_component[1] not in GALLERY:raise LayoutUnavailable
            times={p for word,(_,y) in locations(png,(0,.76,1,.23),min(4,phone.control.remaining()),"en-US")
                   if y>.76*h and (p:=position(word,explicit=False)) is not None}
            if len(times)!=1:return None
            clock=next(iter(times))
        else:
            try:later=native_position(phone.layout(timeout=5))
            except (LayoutUnavailable,CommandTimeout):later=None
            # A native read is adjacent to, not literally part of, the bitmap.
            # Require it to bracket the captured frame within one actual second.
            if not later or later.duration!=clock.duration or not 0<=later.current-clock.current<=1:return None
    if expected_duration is not None and clock.duration!=expected_duration:raise LayoutUnavailable
    if phone.focused_component(PKG)!=expected_component:raise LayoutUnavailable
    return encode_frame(phone,w,h,data,clock,embedded=embedded)


def encode_frame(phone,w,h,data,clock,*,embedded=False):
    from ..device.windows_ocr import region_jpeg
    # Capture the original visible bitmap, not a time extrapolated from host
    # delays. In the inline player exclude the proven bottom controls.
    if embedded:
        upper=round(h*.77)
        rect=media.viewer_bounds(w,upper,data[:w*upper*4])
        if rect is None:return None
    else:
        rect=media.viewer_bounds(w,h,data)
        if rect is None:rect=(0,max(1,round(h*.08)),w,round(h*.82))
    try:raw=region_jpeg(w,h,data,rect,min(5,phone.control.remaining()),PREFERRED_JPEG)
    except ValueError:raw=region_jpeg(w,h,data,rect,min(5,phone.control.remaining()),MAX_JPEG)
    if not isinstance(raw,bytes) or not raw.startswith(b"\xff\xd8") or len(raw)>MAX_JPEG:raise LayoutUnavailable
    return clock,"data:image/jpeg;base64,"+base64.b64encode(raw).decode("ascii")


def original_poster(w,data,tile,duration):
    """Stable exact in-memory selected thumbnail identity; no video frame hash."""
    l,t,r,b=tile
    sig=hashlib.sha256()
    sig.update(f"{r-l}:{b-t}:{duration}".encode())
    for y in range(t,b):sig.update(data[(y*w+l)*4:(y*w+r)*4])
    return sig.hexdigest()


def title(phone,name):
    from ..device.windows_ocr import locations
    png=phone.capture(PKG)
    return (visual.title_matches(locations(png,(.27,.039,.46,.052),min(4,phone.control.remaining()),"en-US"),name)
         or visual.title_matches(locations(png,(.12,.02,.76,.105),min(4,phone.control.remaining()),"zh-Hans-CN"),name))


def open_samples(phone,tile,name,expected_duration):
    """One selected tap, one proven paused play at most, bounded actual frames."""
    before=phone.focused_component(PKG)
    if phone.keyboard_visible() is not False:raise PhoneOwnerActive
    phone.guard_call(force=True)
    phone.tap((tile[0]+tile[2])//2,(tile[1]+tile[3])//2)
    phone.pause(.65)
    after=phone.focused_component(PKG)
    # Do not spend several title OCR passes while a short video auto-plays.
    # Same LauncherUI is established only by independent player footer
    # evidence immediately after the exact selected card tap.
    if after[0]!=before[0]:raise LayoutUnavailable
    if after[1] not in GALLERY and after!=before:raise LayoutUnavailable
    if after==before and after[1] not in {b"com.tencent.mm.ui.LauncherUI",b".ui.LauncherUI"}:raise LayoutUnavailable
    confirmed=False;frames=[];positions=[];duration=expected_duration;interrupted=False
    embedded=after==before and after[1] in {b"com.tencent.mm.ui.LauncherUI",b".ui.LauncherUI"}
    try:
        if embedded:
            controls,w,h,data=embedded_snapshot(phone,after)
            if controls is None:raise LayoutUnavailable
            first,play=controls
            if expected_duration is not None and first.duration!=expected_duration:raise LayoutUnavailable
            confirmed=True;duration=first.duration
            # Keep the first genuine clock-plus-frame observation. A 10-second
            # video may already have reached 5 seconds while initial OCR runs.
            initial=encode_frame(phone,w,h,data,first,embedded=True)
            if initial is not None:positions.append(first.current);frames.append(initial[1])
            # On the observed real inline player, opening may instead present
            # a paused native play button. Click exactly once only at 0:00.
            if play is not None and first.current==0:
                phone.guard_call(force=True)
                if phone.focused_component(PKG)!=after or phone.keyboard_visible() is not False:raise LayoutUnavailable
                phone.tap(*play);phone.pause(.35)
        started=time.monotonic()
        for attempt in range(MAX_SAMPLES+1):
            if phone.control.remaining()<7 or attempt and time.monotonic()-started>=MAX_PASSIVE_SECONDS:break
            sample=player_sample(phone,after,duration,**({"embedded":True} if embedded else {}))
            if sample is not None:
                clock,img=sample;confirmed=True
                if duration is None:duration=clock.duration
                if positions and clock.current<positions[-1]:break # loop / new playback
                if not positions or clock.current>positions[-1]:
                    frames.append(img);positions.append(clock.current)
                if len(frames)>=MAX_SAMPLES or (positions and clock.current>=clock.duration-1):break
            if attempt>=MAX_SAMPLES:break
            # No seeking or forced play. Timing derives from the real clock,
            # not host sleep. Limit passive observation to the bounded duration.
            delay=1 if embedded or duration is None else min(3,max(1,duration-(positions[-1] if positions else 0)-1))
            if attempt*3+delay>MAX_PASSIVE_SECONDS:break
            phone.pause(delay)
    except (PhoneOwnerActive,PhoneOwnerObserve,PhoneCallActive,PhoneCallStateUnknown,StopRequested,DeviceOffline,BudgetExpired):
        interrupted=True;raise
    finally:
        # Leave only an exact known gallery, or the original same component
        # with explicit native player proof. A human interruption wins.
        if not interrupted and (after[1] in GALLERY or confirmed):
            phone.guard_call(force=True)
            if phone.focused_component(PKG)!=after:raise LayoutUnavailable
            if embedded and embedded_snapshot(phone,after)[0] is None:raise LayoutUnavailable
            phone.key("BACK");phone.pause(.55)
            if phone.focused_component(PKG)!=before or not title(phone,name):raise LayoutUnavailable
    if len(frames)<2 or duration is None or len(set(positions))<2:raise LayoutUnavailable
    return {"coverage":"verified_timed_samples","duration_seconds":duration,"frame_positions":positions,
            "frames":frames,"visual_complete":False,"audio_coverage":"unavailable"}


def capture(phone,ctx,launch,account,name,settings,current,*,selected=None,list_only=False,poster_only=False):
    index=media.attachment_index(current,"video",selected)
    if index is None:raise LayoutUnavailable
    start=current.get("current_view_start",0);expected=current["messages"][index].get("duration_seconds")
    if not (type(expected) is int and 0<expected<=21600 or expected is None and current["messages"][index].get("video_hint")=="play_ring"):raise LayoutUnavailable
    captured=[]
    def latest(w,h,data,messages,missed,regions):
        if messages!=current["messages"][start:] or missed!=current.get("unclassified_lines",0):raise LayoutUnavailable
        n=index-start
        if not 0<=n<len(regions):raise LayoutUnavailable
        side,top,bottom,kind=regions[n]
        if side!="customer" or kind!="video":raise LayoutUnavailable
        tile=media.tile_bounds(w,h,data,top,bottom)
        if tile is None:raise LayoutUnavailable
        identity=original_poster(w,data,tile,expected)
        if poster_only:
            captured.append({"poster_digest":identity,"duration_seconds":expected})
        else:
            evidence=open_samples(phone,tile,name,expected)
            captured.append({**evidence,"poster_digest":identity})
    result=visual.read(phone,ctx,launch,account,name,settings,max_screens=1,latest_view=latest,**({"list_only":True} if list_only else {}))
    if len(captured)!=1 or result["messages"]!=current["messages"][start:]:raise LayoutUnavailable
    return index,captured[0]


def verify_poster(phone,ctx,launch,account,name,settings,current,index):
    """One exact original current thumbnail re-read; never replay video on send."""
    return capture(phone,ctx,launch,account,name,settings,current,selected=index,list_only=True,poster_only=True)[1]["poster_digest"]
