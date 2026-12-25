"""One explicitly requested current-chat thumbnail, in memory only."""
import base64
from collections import Counter
from math import sqrt
from ..device.android import LayoutUnavailable
from ..device.commands import CommandTimeout
from ..adapters import wechat_context_visual


def image_indices(current):
    """Candidate positions in the latest visible customer turn, not earlier views."""
    rows=current.get("messages",[])
    start=current.get("current_view_start",0)
    if (not isinstance(rows,list) or type(start) is not int or not 0<=start<len(rows)
            or any(not isinstance(r,dict) for r in rows)):
        return []
    if rows[-1].get("speaker")!="customer":return []
    turn=current.get("current_turn_start")
    last_operator=next((i+1 for i in range(len(rows)-1,-1,-1) if rows[i].get("speaker")=="operator"),start)
    if type(turn) is not int or not last_operator<=turn<len(rows):
        turn=last_operator
    first=max(start,turn,len(rows)-20)
    # A historical unreadable bubble before a positively classified operator
    # reply is not part of the current customer turn. For this manual preview,
    # allow it only when every missed line is explained by those placeholders.
    missed=current.get("unclassified_lines",0)
    old_unknown=sum(row.get("type")=="unreadable" for row in rows[start:first])
    if type(missed) is not int or missed<0 or missed!=old_unknown:return []
    if any(row.get("speaker")!="customer" or row.get("type")=="unreadable" for row in rows[first:]):return []
    return [i for i,row in enumerate(rows) if i>=first and row.get("type")=="image"]


def attachment_indices(current,kind):
    """An explicitly chosen current voice/file may coexist with other gaps."""
    from ..adapters.wechat_message_meta import readable_file
    rows=current.get("messages",[]);start=current.get("current_view_start",0)
    if (kind not in {"voice","file","video"} or not isinstance(rows,list) or type(start) is not int
            or not 0<=start<len(rows) or any(not isinstance(r,dict) for r in rows)):return []
    last_operator=next((i+1 for i in range(len(rows)-1,-1,-1) if rows[i].get("speaker")=="operator"),start)
    if rows[-1].get("speaker")!="customer":return []
    first=max(start,last_operator,len(rows)-20)
    return [i for i in range(first,len(rows)) if rows[i].get("speaker")=="customer"
            and rows[i].get("type")==kind and (kind!="file" or readable_file(rows[i].get("filename")))]


def selected_index(indices, selected=None):
    if selected is None:return indices[0] if len(indices)==1 else None
    return selected if type(selected) is int and selected in indices else None


def image_index(current, selected=None):
    return selected_index(image_indices(current),selected)


def attachment_index(current,kind,selected=None):
    return selected_index(attachment_indices(current,kind),selected)


def media_choices(current,*,include_video=False):
    """Expose explicit positions with human-readable metadata; no image bytes."""
    rows=current.get("messages",[])
    choices=[]
    file_counts=Counter(rows[i].get("filename") for i in attachment_indices(current,"file"))
    for kind,indices in (("image",image_indices(current)),("voice",attachment_indices(current,"voice")),
                         ("file",attachment_indices(current,"file")),("video",attachment_indices(current,"video") if include_video else [])):
        for i in indices:
            row=rows[i]
            # A new voice conversion needs a positively distinguishable bubble.
            # Already transcribed voices are safe to select by their saved position.
            if kind=="voice" and len(indices)>1 and not row.get("transcript"):
                continue
            if kind=="file" and file_counts[row.get("filename")]>1:
                continue
            if kind=="video" and not (type(row.get("duration_seconds")) is int and 0<row["duration_seconds"]<=21600
                    or row.get("duration_seconds") is None and row.get("video_hint")=="play_ring"):
                continue
            choices.append({"index":i,"kind":kind,**{key:row[key] for key in ("filename","duration_seconds") if key in row}})
    return sorted(choices,key=lambda item:item["index"])


def pixel(w,data,x,y):
    i=4*(y*w+x)
    return data[i:i+3]


def delta(a,b):
    return max(abs(x-y) for x,y in zip(a,b))


def tile_bounds(w,h,data,top,bottom):
    """Find the one contiguous image card crossing the previously observed rail."""
    if not (0<=top<bottom<h and bottom-top>=w*.10):return None
    ys=list(range(top+5,bottom-5,max(3,(bottom-top)//60)))
    if not ys:return None
    bg=Counter(pixel(w,data,round(w*.78),y) for y in ys).most_common(1)[0][0]
    groups=[]
    for x in range(round(w*.14),round(w*.77)):
        if sum(delta(pixel(w,data,x,y),bg)>18 for y in ys)<len(ys)*.45:continue
        if groups and x-groups[-1][-1]<=5:groups[-1].append(x)
        else:groups.append([x])
    hits=[g for g in groups if g[0]<=w*.20<=g[-1] and g[-1]-g[0]>=w*.08]
    return (hits[0][0],top,hits[0][-1]+1,bottom+1) if len(hits)==1 else None


def viewer_bounds(w,h,data):
    # Native viewer letterboxes with dark pixels; keep the nonblack rectangle.
    # When the image is dark/ambiguous, content matching below must still pass.
    xs=[x for x in range(w) if sum(max(pixel(w,data,x,y))>24 for y in range(0,h,max(1,h//40)))>4]
    ys=[y for y in range(h) if sum(max(pixel(w,data,x,y))>24 for x in range(0,w,max(1,w//30)))>3]
    if not xs or not ys:return None
    rect=xs[0],ys[0],xs[-1]+1,ys[-1]+1
    return rect if rect[2]-rect[0]>.25*w and rect[3]-rect[1]>.25*h else None


def grid(w,data,rect,nx=12,ny=24):
    left,top,right,bottom=rect
    values=[]
    for iy in range(ny):
        for ix in range(nx):
            cells=[]
            for sy in range(5):
                for sx in range(5):
                    x=int(left+(ix+(sx+.5)/5)*(right-left)/nx)
                    y=int(top+(iy+(sy+.5)/5)*(bottom-top)/ny)
                    cells.append(sum(pixel(w,data,x,y))/3)
            values.append(sum(cells)/len(cells))
    return values


def same_preview(w,data,tile,W,view,rect):
    """Positive, scaled-content evidence when WeChat reuses its LauncherUI."""
    if not tile or not rect:return False
    a=(tile[2]-tile[0])/(tile[3]-tile[1]);b=(rect[2]-rect[0])/(rect[3]-rect[1])
    if not .86<=a/b<=1.16:return False
    left,right=grid(w,data,tile),grid(W,view,rect)
    n=len(left);ma=sum(left)/n;mb=sum(right)/n
    x=[v-ma for v in left];y=[v-mb for v in right]
    sx=sqrt(sum(v*v for v in x)/n);sy=sqrt(sum(v*v for v in y)/n)
    if min(sx,sy)<4:return False
    corr=sum(u*v for u,v in zip(x,y))/(n*sx*sy)
    error=sum(abs(u-v) for u,v in zip(left,right))/n
    # Require both structure and pixel agreement; plain white/black screens
    # or merely similar dimensions cannot establish image identity.
    return corr>=.67 and error<=20


def opened_image(phone,w,h,data,tile,name):
    """Open one identified tile, verify content, return to the exact chat."""
    from ..device.windows_ocr import pixels,locations,region_jpeg
    pkg="com.tencent.mm"
    before=phone.focused_component(pkg)
    phone.guard_call(force=True)
    phone.tap((tile[0]+tile[2])//2,(tile[1]+tile[3])//2)
    phone.pause(.65)
    after=phone.focused_component(pkg)
    if after[0]!=before[0]:raise LayoutUnavailable
    matched=False
    # Native WeChat can reuse LauncherUI and initially display a transition
    # frame/low resolution tile. One gesture, up to three bounded reads.
    for attempt in range(3):
        fresh=phone.focused_component(pkg)
        if fresh!=after:
            # Some app versions open a separate native gallery only after
            # their transition completes; never follow another app/user.
            if (fresh[0]!=before[0] or fresh[1] not in {
                    b"com.tencent.mm.ui.chatting.gallery.ImageGalleryUI",b".ui.chatting.gallery.ImageGalleryUI",
                    b"com.tencent.mm.ui.chatting.gallery.ImagePreviewUI",b".ui.chatting.gallery.ImagePreviewUI"}):
                raise LayoutUnavailable
            after=fresh
        png=phone.capture(pkg)
        W,H,view=pixels(png,min(4,phone.control.remaining()))
        rect=viewer_bounds(W,H,view)
        matched=same_preview(w,data,tile,W,view,rect)
        if matched:
            # A native player can initially display its poster. Do not certify
            # it as a complete still image when a real video clock is present.
            from .wechat_video import native_position,position
            try:playing=native_position(phone.layout(timeout=4))
            except (LayoutUnavailable,CommandTimeout,AttributeError,TypeError,TimeoutError):playing=None
            if playing is None:
                try:
                    playing=next((p for t,(_,y) in locations(png,(0,.76,1,.23),min(4,phone.control.remaining()),"en-US")
                                  if y>.76*H and (p:=position(t,explicit=False)) is not None),None)
                except (LayoutUnavailable,ImportError,TimeoutError):playing=None
            if playing is not None:
                matched=False;break
        if matched or attempt==2:break
        phone.pause(.85)
    def title(png):
        return (wechat_context_visual.title_matches(locations(png,(.27,.039,.46,.052),min(4,phone.control.remaining()),"en-US"),name)
             or wechat_context_visual.title_matches(locations(png,(.12,.02,.76,.105),min(4,phone.control.remaining()),"zh-Hans-CN"),name))
    if not matched:
        # If the image did not open and the original chat is still visible,
        # keep its thumbnail; never blindly back out of an unknown page.
        if after==before and title(png):return None
        if b"ImageGalleryUI" not in after[1] and b"ImagePreviewUI" not in after[1]:
            raise LayoutUnavailable
        # A known gallery that does not match is safe to leave, not upload.
    if phone.focused_component(pkg)!=after:raise LayoutUnavailable
    phone.key("BACK");phone.pause(.55)
    if phone.focused_component(pkg)!=before or not title(phone.capture(pkg)):raise LayoutUnavailable
    # Encode after restoring the test chat. Encoding failure cannot leave
    # a proved image viewer open.
    return region_jpeg(W,H,view,rect,min(7,phone.control.remaining()),74000,detailed=True) if matched else None


def capture(phone,ctx,launch,account,name,settings,current,*,encoder=None,selected=None,list_only=False):
    index=image_index(current,selected)
    if index is None:raise LayoutUnavailable
    start=current.get("current_view_start",0)
    images=[]
    def latest(w,h,data,messages,missed,regions):
        # Media placeholders are never proof of original pixels; this is
        # explicitly the newly observed current thumbnail, not an old asset.
        if messages!=current["messages"][start:] or missed!=current.get("unclassified_lines",0):
            raise LayoutUnavailable
        n=index-start
        if not 0<=n<len(regions):raise LayoutUnavailable
        side,top,bottom,kind=regions[n]
        if side!="customer" or kind!="image" or bottom-top<.10*w:raise LayoutUnavailable
        # Exclude avatar/header/composer and other vertical message rows.
        # The visible crop may include bubble background, not the original.
        tile=tile_bounds(w,h,data,top,bottom) if encoder is None else None
        rect=tile or (round(w*.14),max(round(h*.12),top),round(w*.77),min(round(h*.943),bottom+1))
        detail="thumbnail"
        if encoder is None:
            from ..device.windows_ocr import region_jpeg
            jpeg=opened_image(phone,w,h,data,tile,name) if tile is not None and phone.control.remaining()>15 else None
            if jpeg is not None:detail="viewer"
            else:jpeg=region_jpeg(w,h,data,rect,min(5,phone.control.remaining()))
        else:jpeg=encoder(w,h,data,rect,min(5,phone.control.remaining()))
        if not isinstance(jpeg,bytes) or not jpeg.startswith(b"\xff\xd8") or len(jpeg)>74000:raise LayoutUnavailable
        images.append(("data:image/jpeg;base64,"+base64.b64encode(jpeg).decode("ascii"),detail))
    result=wechat_context_visual.read(phone,ctx,launch,account,name,settings,max_screens=1,latest_view=latest,**({"list_only":True} if list_only else {}))
    if len(images)!=1 or result["messages"]!=current["messages"][start:]:raise LayoutUnavailable
    return index,*images[0]
