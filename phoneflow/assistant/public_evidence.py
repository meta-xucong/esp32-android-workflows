"""Ephemeral public observations. A model may link evidence, never invent comment text or click it."""
from dataclasses import dataclass
import json
import re

from ..device.views import bounds, label
from ..device.hid_progress import digest
from ..device.ble_navigation import LinkError
from . import orchestrator as agent, visual_interruptions as vision

# Distinguish private/system surfaces from public reading. No recipient names leave the phone session.
DESTINATION=re.compile(r"^(?:(?:分享|转发|发送).{0,8}(?:给|到|至)(?:朋友|好友|联系人|群聊)?|选择(?:联系人|好友|会话|接收人)|Share (?:to|with)|Send to)$",re.I)
DANGER=re.compile(r"^(?:确认(?:支付|转账|登录|删除|发送)|验证码登录|登录验证|输入密码|允许访问|实名认证|支付密码|选择账号|人脸识别|保存草稿|放弃编辑|切换账号|退出登录|清空记录)")
PHOTO=re.compile(r"^(?:图片|配图|照片|image|photo)(?:\s*\d+)?$",re.I)
CHROME=re.compile(r"^(?:回复|展开.{0,12}回复|折叠|关闭|返回|分享|收藏|关注|点赞|取消|转发|复制|点踩|发送|赞[\d.万]+.*|评论[ \d.万]+)$")


def visible(tree,package):
    return [n for n in tree.iter("node") if n.get("package")==package and len(bounds(n))==4 and
            n.get("visible-to-user")!="false"]


def anonymous_up(nodes,display):
    """Only a single, small, unlabeled toolbar image is eligible for visual Up."""
    w,h=display.width,display.height
    boxes=[bounds(n) for n in nodes if n.get("clickable")=="true" and n.get("enabled")=="true"
           and n.get("class","").endswith(("ImageButton","ImageView")) and not label(n)
           and not len(n) and "-" not in n.get("bounds","")]
    hits=[box for box in boxes for l,t,r,b in [box] if 0<=l<r<=w*.14 and h*.04<=t<b<=h*.14
          and .014*w<=r-l<=.10*w and .012*h<=b-t<=.065*h]
    return hits[0] if len(hits)==1 else None


def query_header(nodes,display,keyword):
    """Identify an auxiliary result surface, never a coordinate to click."""
    w,h=display.width,display.height
    if not keyword or any(n.get("password")=="true" or
                         n.get("class","").endswith(("EditText","AutoCompleteTextView"))
                         for n in nodes):return
    # A masked left container may have no image node or accessible Back label.
    # Require a separate centered title and this exact public query under it.
    boxes=[]
    for n in nodes:
        l,t,r,b=bounds(n)
        if (0<=l<r<=.16*w and .015*h<t<b<.14*h and .035*w<=r-l and .023*h<=b-t<=.095*h
                and n.get("clickable")=="true" and n.get("enabled")=="true" and not label(n)
                and n.get("class","").endswith(("Layout","ViewGroup"))
                and not any(label(child) for child in n.iter("node"))):
            boxes.append((l,t,r,b))
    if len(boxes)!=1:return
    _,top,_,bottom=boxes[0]
    titles,queries=[],[]
    for n in nodes:
        if (not label(n) or n.get("clickable")=="true" or n.get("showing-hint-text")=="true"
                or not n.get("class","").endswith("TextView")):continue
        l,t,r,b=bounds(n)
        if not (0<=l<r<=w and 0<t<b<=h):continue
        if top<=t<b<=bottom and .35*w<=(l+r)/2<=.65*w and label(n)!=keyword:
            titles.append((label(n),bounds(n)))
        if bottom<=t<b<=h*.23 and label(n)==keyword:queries.append(bounds(n))
    if len(titles)==len(queries)==1:return boxes[0],titles[0],queries[0]


def chevron(w,h,data,box):
    """Recognize the two arms of a left arrow on a flat toolbar, light or dark."""
    l,t,r,b=box
    if not (4<=l<r<=w-4 and 0<t<b<h and r-l>=8 and b-t>=14):return False
    def light(x,y):
        start=4*(y*w+x)
        return sum(data[start:start+3])//3
    stripes=[]
    for fraction in (.18,.5,.82):
        y=t+round((b-t)*fraction)
        background=light(l-3,y)
        if abs(background-light(r+2,y))>38:return False
        xs=[x for x in range(l,r) if abs(light(x,y)-background)>65]
        if not xs or any(x2-x1>2 for x1,x2 in zip(xs,xs[1:])):return False
        stripes.append(min(xs))
    a,mid,c=stripes
    return min(a,c)-mid>=.17*(r-l) and abs(a-c)<=(r-l)*.25


def surface(nodes,modal=False):
    words={label(n) for n in nodes if label(n)}
    if (any(n.get("password")=="true" for n in nodes) or
            any(DANGER.search(s) or vision.PRIVATE.search(s) and not DESTINATION.fullmatch(s) for s in words)):
        return "protected"
    labels={w for w in words if DESTINATION.fullmatch(w)}
    if labels:
        return "recipient_sheet" if modal or any(re.match("复制|转发|分享|发送给|取消|联系人",w)
                                                 for w in words-labels) else "protected"
    if any(n.get("class","").endswith(("EditText","AutoCompleteTextView")) and n.get("focused")=="true"
           for n in nodes):
        return "editor"
    return "overlay" if modal else "content"


@dataclass(frozen=True)
class Token:
    text: str
    box: tuple
    kind: str
    mark: tuple = ()


def inline_images(w,h,data,words):
    """Suggest inline graphics between text lines on the same screen.

    A suggestion is a numbered visual fragment, never a comment or a click.
    Work on a bounded, display-relative grid over the already decoded frame.
    """
    if not (240<=w<h<=8192 and len(data)==w*h*4 and words):return ()
    step=max(1,round(max(w/280,h/640)))
    points=set()
    for y in range(int(.09*h),int(.87*h),step):
        for x in range(int(.14*w),int(.84*w),step):
            i=4*(y*w+x)
            b,g,r=data[i:i+3]
            if max(b,g,r)-min(b,g,r)>=44:points.add((x,y))
    boxes=[]
    offsets=[(a*step,b*step) for a in (-1,0,1) for b in (-1,0,1) if a or b]
    while points:
        queue=[points.pop()]
        for x,y in queue:
            for dx,dy in offsets:
                pair=x+dx,y+dy
                if pair in points:
                    points.remove(pair)
                    queue.append(pair)
        if len(queue)<16:continue
        xs,ys=zip(*queue)
        l,t,r,b=min(xs),min(ys),max(xs)+step,max(ys)+step
        if not (.019*w<=r-l<=.55*w and .019*w<=b-t<=.55*w and
                .38<(b-t)/(r-l)<2.6 and len(queue)*step*step>.12*(r-l)*(b-t)):continue
        if max(r-l,b-t)>.30*w:
            # A large photo can contain a camera watermark. It still needs
            # texture and all four edges, unlike a video or flat background.
            if (l<=.14*w or t<=.09*h or r>=.84*w or b>=.87*h
                    or not photo_mark(w,h,data,(l,t,r,b))):continue
        elif max(r-l,b-t)<.11*w and any(t<=cy<=b and l-.22*w<=cx<=r+.22*w
                                         for _,(cx,cy) in words):
            # Small badges and inline avatars aligned with an OCR name.
            continue
        # A standalone decoration or a toolbar row needs no image token.
        near=[cy for _,(cx,cy) in words if l-.04*w<=cx<=r+.32*w]
        if not (any(t-.10*h<=cy<t for cy in near) and any(b<cy<=b+.09*h for cy in near)):continue
        boxes.append((l-step,t-step,r+step,b+step))
    return sorted(boxes,key=lambda v:(v[1],v[0]))[:12]


def numbered_images(tokens,photos):
    out=list(tokens)
    for (l,t,r,b),mark in photos:
        if any(v.kind=="photo" and v.box[0]<(l+r)/2<v.box[2] and v.box[1]<(t+b)/2<v.box[3]
               for v in out):continue
        if len(out)<56:out.append(Token("画面片段",(l,t,r,b),"photo",mark))
    return out


def photo_mark(w,h,data,box):
    """Use the top part of an already decoded photo. Scrolling clips the bottom.

    Only edge directions and placement survive, never RGB values or a thumbnail.
    """
    left,top,right,bottom=box
    width=right-left
    if not (0<=left<right<=w and 0<=top<bottom<=h and width>=64 and bottom-top>=width*.32):
        return ()
    def intensity(x,y):
        pos=4*(w*y+x)
        return sum(data[pos:pos+3])
    # Camera screenshots often begin with a featureless black bar. Use the
    # first textured band fully visible, never compare different offsets.
    for band in range(3):
        mask=edges=0
        for j in range(6):
            y=top+int((band*.30+.055+j*.05)*width)
            if y+2>=bottom:return ()
            samples=[sum(intensity(left+int((.06+i*.11)*width)+dx,y+dy)
                         for dx in (-2,0,2) for dy in (-2,0,2)) for i in range(9)]
            for a,b in zip(samples,samples[1:]):
                mask=(mask<<1)|int(a>b)
                edges+=int(abs(a-b)>270)
        if edges>=8:
            return (left,top,width,mask,band) if band else (left,top,width,mask)
    return ()


def matching_photos(first,second):
    if not first or not second or len(first)!=len(second) or len(first) not in (4,5):return False
    if len(first)==5 and first[4]!=second[4]:return False
    l,t,w,mask=first[:4]
    x,y,width,other=second[:4]
    return (abs(l-x)<=4 and abs(w-width)<=4 and y<=t+4 and
            (mask^other).bit_count()<=6)


def fragments(nodes,display,ocr=()):
    """Number live evidence only. The model never supplies screen coordinates."""
    w,h=display.width,display.height
    tokens=[]
    seen=set()
    def add(t,box,kind):
        l,top,r,b=box
        if not (0<=l<r<=w and 0<=top<b<=h and .07*h<(top+b)/2<.93*h):return
        if not t or len(t)>360 or not t.strip() or (t,box) in seen:return
        if kind!="photo" and (CHROME.fullmatch(t) or vision.PRIVATE.search(t)):return
        if len(tokens)>=56:return
        tokens.append(Token(t,box,kind))
        seen.add((t,box))
    for n in nodes:
        box=bounds(n)
        if len(box)!=4 or "-" in n.get("bounds","") or n.get("password")=="true":continue
        l,t,r,b=box
        if b-t>.65*h:continue
        word=label(n)
        if PHOTO.fullmatch(word) or (not word and n.get("class","").endswith("ImageView")
                                     and r-l>=.18*w and b-t>=.065*h):
            add("图片",box,"photo")
        elif word and not n.get("class","").endswith(("EditText","ImageButton")):
            add(word,box,"text")
    for word,(x,y) in ocr:
        if not any(l<=x<=r and t<=y<=b for item in tokens if item.kind=="text" for l,t,r,b in [item.box]):
            add(word,(x,y,x+1,y+1),"ocr")
    return tokens


def evidence(tokens,display):
    result=[]
    for i,v in enumerate(tokens,1):
        l,t,r,b=v.box
        row=[i,v.kind,v.text,round(50*(l+r)/display.width),round(50*(t+b)/display.height)]
        if len(json.dumps(result+[row],ensure_ascii=False).encode())>7500:break
        result.append(row)
    return result


def array(raw,maximum):
    try:rows=json.loads(raw)
    except (ValueError,TypeError,RecursionError):raise agent.Invalid("bad list") from None
    if type(rows)!=list or len(rows)>maximum:raise agent.Invalid("bad count")
    return rows


def linked_rows(raw,tokens,post,page):
    """Only immutable references from the same page can become a quoted source."""
    rows=[]
    used=set()
    def token(index):
        if type(index)!=int or not 0<=index<=len(tokens):raise agent.Invalid("unknown fragment")
        return tokens[index-1] if index else None
    for fields in array(raw,16):
        if type(fields)!=list or len(fields)!=5:raise agent.Invalid("bad observation")
        a,b,image,parent,context=fields
        author,body,photo=token(a),token(b),token(image)
        if (not (body or photo) or body and body.kind=="photo" or photo and photo.kind!="photo"
                or author and (author.kind=="photo" or a==b or len(author.text)>70)
                or type(context)!=str or len(context)>150
                or type(parent)!=int or not 0<=parent<=len(rows) or (b,image) in used):
            raise agent.Invalid("bad evidence")
        used.add((b,image))
        who=author.text if author else ""
        text=body.text if body else ""
        parent_row=rows[parent-1] if parent else None
        ident=digest([post["ref"],page,a,b,image])[:20]
        rows.append(dict(id=ident,post_ref=post["ref"],commenter_name=who,text=text,
                         parent_id=parent_row["id"] if parent_row else None,
                         thread_ref=parent_row["id"] if parent_row else None,
                         depth=int(bool(parent)),image=bool(photo),context=context,
                         photo_mark=photo.mark if photo else (),
                         origin="visual",screen=page))
    if not rows:raise agent.Invalid("no grounded rows")
    return rows


def merge(previous,incoming,post,page):
    """Adjacent overlap can lose its parent when Android recycles a scrolling list."""
    result=[dict(item) for item in previous]
    duplicates=0
    aliases={}
    for raw in incoming:
        if raw.get("post_ref")!=post["ref"] or not raw.get("id"):raise LinkError("wrong_post")
        row=dict(raw,screen=page)
        for field in ("thread_ref","parent_id"):
            if row.get(field) in aliases:row[field]=aliases[row[field]]
        def same(r):
            if r.get("post_ref")!=row["post_ref"]:return False
            if r["id"]==row["id"]:
                if any(r.get(k) and row.get(k) and r[k]!=row[k]
                       for k in ("text","commenter_name","commenter_ref","parent_id")):
                    raise LinkError("conflicting_source")
                return True
            if not row.get("commenter_name"):return False
            if (r.get("screen")!=page-1 or r.get("text")!=row.get("text")
                    or r.get("commenter_name")!=row["commenter_name"]):return False
            if r.get("image") or row.get("image"):
                if not matching_photos(r.get("photo_mark"),row.get("photo_mark")):return False
            elif not row.get("text"):return False
            for field in ("commenter_ref","parent_id","thread_ref"):
                if r.get(field) and row.get(field) and r[field]!=row[field]:return False
            return True
        old=next((r for r in result if same(r)),None)
        if old is None:
            result.append(row)
        else:
            aliases[row["id"]]=old["id"]
            duplicates+=1
            if row.get("photo_mark") and row.get("context"):
                old.update(context=row["context"],photo_mark=row["photo_mark"])
            if not old.get("parent_id") and row.get("parent_id"):
                old.update(parent_id=row["parent_id"],thread_ref=row.get("thread_ref"),depth=row.get("depth"))
    return result,duplicates


def drafted(raw,rows,limit):
    drafts=[]
    used=set()
    for item in array(raw,limit):
        if type(item)!=list or len(item)!=3:raise agent.Invalid("bad draft")
        i,text,why=item
        if (type(i)!=int or not 1<=i<=len(rows) or i in used or
                any(type(v)!=str or not v.strip() or len(v)>600 for v in (text,why))):
            raise agent.Invalid("invalid draft")
        used.add(i)
        source=rows[i-1]
        if not source.get("text") and not source.get("context"):raise agent.Invalid("missing context")
        drafts.append(dict(comment_id=source["id"],number=i,text=text,reason=why,status="local_draft"))
    return drafts
