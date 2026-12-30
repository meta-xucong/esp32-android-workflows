"""Observed Android social inbox contracts; never navigate or send.

Native identifiers on Douyin are version-specific. XHS obfuscates IDs, so
its current layout requires a title-group, avatar, and main list shape.
Unrecognized versions remain diagnostic-only, with explicit context gaps.
"""
import re
from ..device.views import bounds, centre, label
from ..publishing import TargetUnavailable, unique
from .forward import clickable
from .social_private_view import DOUYIN, XHS, InboxRow, viewport, nodes


def rid(n): return n.get('resource-id','').split('/')[-1]

def cls(n): return n.get('class','').split('.')[-1]

def matches(n, suffix, kind=None):
    return rid(n)==suffix and (kind is None or cls(n)==kind)

_BADGES=(re.compile(r'(?:\u672a\u8bfb)([1-9][0-9]{0,3})\u6761\u6d88\u606f'),
         re.compile(r'(?:\u6709)?([1-9][0-9]{0,3})\u6761\u672a\u8bfb(?:\u6d88\u606f)?'))


def badge(row,name=None,spec=None,w=None):
    # Search ONLY the system-provided row descriptor and exact leaf badge
    # descriptors; don't treat preview text or numbers as unread counts.
    values=set()
    for n in row.iter('node'):
        desc=n.get('content-desc','').strip()
        if n is row:
            # Native row summaries put a count in the second field, before
            # the message preview. The preview can itself contain these words.
            parts=re.split('[,\uff0c]',desc)
            # XHS reserves a field for presence between the contact name
            # and the unread count. It is populated when the sender is online.
            # Require the actual numeric
            # badge at the right edge to distinguish a preview saying "2 unread".
            if (spec==XHS and len(parts)>=4 and parts[0].strip()==name and w
                    and not any(p.fullmatch(parts[1].strip()) for p in _BADGES)):
                v=parts[2].strip()
                matches=[m for pattern in _BADGES if (m:=pattern.fullmatch(v))]
                count=int(matches[0][1]) if len(matches)==1 else None
                visible_badge=[child for child in row.iter('node') if cls(child)=='TextView'
                    and child.get("package")==spec.package
                    and child.get('text','')==str(count) and len(bounds(child))==4
                    and bounds(child)[0]>.84*w and 0<bounds(child)[2]-bounds(child)[0]<.12*w
                    and len(bounds(row))==4 and centre(row)[1]<=centre(child)[1]<bounds(row)[3]]
                parts=[v] if count is not None and len(visible_badge)==1 else []
            else:parts=parts[1:2]
        elif n.get('text','').isdigit() and len(n.get('text',''))<=4:
            parts=[desc]
        else:continue
        for part in parts:
            for pattern in _BADGES:
                m=pattern.fullmatch(part.strip())
                if m: values.add(int(m[1]))
    if len(values)>1: raise TargetUnavailable
    return next(iter(values)) if values else None


def full_width(n,w):
    b=bounds(n);return len(b)==4 and b[0]<.15*w and b[2]>.85*w


def valid_box(n):
    raw=n.get('bounds','')
    if not re.fullmatch(r"\[\d+,\d+\]\[\d+,\d+\]",raw):return False
    l,t,r,b=bounds(n)
    return r>l and b>t


def inbox_parts(root,spec):
    w,h=viewport(root); visible=nodes(root,spec)
    if spec==DOUYIN:
        pools=[n for n in visible if cls(n)=='RecyclerView' and rid(n) in {'ze-','zbn'} and full_width(n,w)]
        if not pools:return None
        container=unique(pools)
        # Explicit main inbox header and list ID, not story ribbon or search.
        unique(n for n in visible if matches(n,'tv_title') and label(n)==spec.heading and centre(n)[1]<.15*h)
        def title(row):
            if cls(row)!='Button':return None
            avatars=[n for n in row.findall('node') if cls(n)=='ImageView' and valid_box(n) and bounds(n)[0]<.15*w and bounds(n)[2]-bounds(n)[0]>.10*w and label(n)]
            if len(avatars)!=1:return None
            name=label(avatars[0])
            titles=[n for n in row.findall('node') if cls(n)=='TextView' and valid_box(n) and label(n)==name and .16*w<bounds(n)[0]<.45*w]
            return titles[0] if len(titles)==1 else None
    else:
        # Native XHS IDs are all obfuscated; only the large message list is
        # a candidate. The nested bottom suggestion strip must be excluded.
        pools=[n for n in visible if matches(n,'0_resource_name_obfuscated','RecyclerView') and full_width(n,w)
               and .05*h<bounds(n)[1]<.30*h and bounds(n)[3]>.80*h]
        if not pools:return None
        container=unique(pools)
        def title(row):
            if cls(row)!='ViewGroup':return None
            inner=[n for n in row.findall('node') if cls(n)=='RelativeLayout' and valid_box(n) and clickable(n,spec.package)]
            if len(inner)!=1:return None
            r=inner[0]; children=list(r)
            if not any(cls(n)=='ImageView' and valid_box(n) and clickable(n,spec.package) and bounds(n)[0]<.15*w for n in children):return None
            groups=[n for n in children if cls(n)=='ViewGroup' and valid_box(n) and .12*w<bounds(n)[0]<.35*w]
            if len(groups)!=1:return None
            labels=[n for n in groups[0].findall('node') if cls(n)=='TextView' and valid_box(n) and label(n)]
            return labels[0] if len(labels)==1 else None
    return container,title,w,h


def _suggestion(row,w):
    if any(cls(n)=='Button' and n.get('package')==DOUYIN.package and valid_box(n)
               and bounds(n)[0]>.65*w and label(n) in {'关注','回关','一键回关','添加','打招呼'}
               for n in row.findall('node')):return True
    # A follow alert can share both avatar and nickname with the real DM.
    # Require its avatar decoration and separate footer. Text alone, e.g.
    # a friend typing 关注了你, is never a reason to eliminate a duplicate.
    children=[n for n in row.findall('node') if n.get('package')==DOUYIN.package and valid_box(n)]
    if not any(cls(n)=='TextView' and label(n)=='关注了你' and bounds(n)[0]>.18*w for n in children):
        return False
    _,top,_,bottom=bounds(row)
    badges=[bounds(n) for n in children if cls(n)=='ImageView' and label(n)=='图片'
            and n.get('clickable')!='true' and bounds(n)[2]<.21*w and bounds(n)[2]-bounds(n)[0]<.10*w]
    return (len(badges)==2 and any(b[3]==bottom and b[1]>top+.75*(bottom-top) for b in badges)
            and any(b[0]>.10*w and b[3]<bottom for b in badges))


def inbox(root,allowed,spec):
    parts=inbox_parts(root,spec)
    if parts is None:return None
    container,title,w,h=parts
    found={name:[] for name in set(allowed)}
    for row in container.findall('node'):
        if not valid_box(row) or not clickable(row,spec.package) or not full_width(row,w):continue
        if spec==DOUYIN and _suggestion(row,w):continue
        b=bounds(row)
        if not .025*h<=b[3]-b[1]<=.20*h:continue
        t=title(row)
        if t is None or label(t) not in found:continue
        x,y=centre(t);l,top,r,bottom=bounds(container)
        if not (0<x<w and max(top,b[1],0)<y<min(bottom,b[3],h)):continue
        name=label(t)
        try:u=badge(row,name,spec,w)
        except TargetUnavailable:found[name].extend((None,None));continue
        found[name].append(InboxRow(name,u,centre(t)))
    return sorted((rs[0] for rs in found.values() if len(rs)==1),key=lambda r:r.point[1])


def douyin_unread_rows(root, *, already_seen=None):
    """Visible counters only. Never use a counter or display name as consent."""
    from .forward import valid_recipient
    parts=inbox_parts(root,DOUYIN)
    if not parts:raise TargetUnavailable
    container,title,w,h=parts
    visible=nodes(root,DOUYIN)
    if any(cls(n)=='EditText' or label(n) in {'分享给','分享链接','确认分享'} for n in visible):raise TargetUnavailable
    names={}
    for row in container.findall('node'):
        if (not valid_box(row) or not clickable(row,DOUYIN.package) or not full_width(row,w)
                or not .025*h<=bounds(row)[3]-bounds(row)[1]<=.20*h):continue
        # A friend suggestion can repeat the genuine DM's name in the same
        # list. It has a separate follow button instead of a message counter.
        if _suggestion(row,w):continue
        t=title(row)
        if (t is None or t.get('package')!=DOUYIN.package or not valid_recipient(label(t))
                or any(n.get('package')!=DOUYIN.package for n in row.findall('node'))):continue
        x,y=centre(t)
        if not (0<x<w and max(bounds(container)[1],bounds(row)[1],0)<y<min(bounds(container)[3],bounds(row)[3],h)):continue
        # A presentation-only exclusion may remove an unchanged, previously
        # recorded row. It never selects a contact or grants permission.
        if already_seen is not None and already_seen(row,t):continue
        names.setdefault(label(t),[]).append(row)
    result=[]
    for name,rows in names.items():
        if len(rows)!=1:continue
        row=rows[0]
        try:count=badge(row,name,DOUYIN,w)
        except TargetUnavailable:continue
        if not count:continue
        item=InboxRow(name,count,centre(title(row)))
        # The native summary includes the preview verbatim. Require an exact
        # title prefix AND a separate numeric counter on the right.
        desc=row.get('content-desc','')
        if not desc.startswith(item.name):continue
        fields=re.split('[,，]',desc[len(item.name):],maxsplit=2)
        if len(fields)!=3 or fields[0] or not any(
                (m:=p.fullmatch(fields[1].strip())) and int(m[1])==item.unread for p in _BADGES):continue
        left,top,right,bottom=bounds(row)
        counters=[n for n in row.findall('node') if cls(n)=='TextView' and valid_box(n)
                  and label(n)==str(item.unread) and max(.84*w,left)<bounds(n)[0]
                  and bounds(n)[2]<=min(w,right) and bounds(n)[2]-bounds(n)[0]<.12*w
                  and top<=bounds(n)[1] and bounds(n)[3]<=min(bottom,h)
                  and centre(n)[1]>item.point[1]]
        if len(counters)==1:result.append(item)
    return result


DOUYIN_CHAT_HEADERS={"v6i":"vwp","v5d":"vvx"}


def chat_view(root,recipient,spec):
    w,h=viewport(root);visible=nodes(root,spec)
    if spec==DOUYIN:
        headers=DOUYIN_CHAT_HEADERS
        native=[n for n in visible if cls(n)=='RecyclerView' and rid(n) in headers]
        if not native:return None
        container=unique(native)
        unique(n for n in visible if matches(n,headers[rid(container)],'TextView') and label(n)==recipient and centre(n)[1]<.15*h)
        editor=unique(n for n in visible if matches(n,'msg_et','EditText') and bounds(n)[1]>.36*h)
    else:
        if not any(matches(n,'0_resource_name_obfuscated','EditText') for n in visible):return None
        unique(n for n in visible if cls(n)=='TextView' and label(n)==recipient and centre(n)[1]<.15*h)
        editor=unique(n for n in visible if matches(n,'0_resource_name_obfuscated','EditText') and bounds(n)[1]>.36*h)
        container=unique(n for n in visible if matches(n,'0_resource_name_obfuscated','RecyclerView') and full_width(n,w)
                         and bounds(n)[1]>.07*h and bounds(n)[3]<=bounds(editor)[1]
                         and bounds(n)[3]-bounds(n)[1]>.40*h)
    if not full_width(container,w) or bounds(container)[3]>bounds(editor)[1]:raise TargetUnavailable
    return container,editor,w,h


def editor_busy(editor,spec):
    value=editor.get('text','')
    if (spec==DOUYIN and matches(editor,'msg_et','EditText') and value=='\u2006发消息'
            and editor.get('focused')=='false' and editor.get('showing-hint-text')=='true'):
        return False
    # Explicit, observed unfocused native hints only; a focused field still
    # requires verification of the same hint before and after program focus.
    hints={XHS:{'\u53d1\u6d88\u606f\u2026'},DOUYIN:{'\u2006\u53d1\u6d88\u606f\u6216\u6309\u4f4f\u8bf4\u8bdd...'}}
    return bool(value.strip()) and not (editor.get('focused')=='false' and value in hints[spec]
                                         and editor.get('showing-hint-text')!='false')


def focused_placeholder(editor,spec):
    # Caller must have verified the field empty BEFORE its own focus gesture.
    if editor.get('text') and editor.get('showing-hint-text')=='false':return False
    if (spec==DOUYIN and matches(editor,'msg_et','EditText') and editor.get('focused')=='true'
            and editor.get('showing-hint-text')=='true' and editor.get('text')=='\u2006发消息或按住说话...'):
        return True
    return editor.get('focused')=='true' and editor.get('text','') in ({'', '\u2006\u53d1\u6d88\u606f'} if spec==DOUYIN else {'','\u53d1\u6d88\u606f\u2026'})


def explicit_attachment(row,actor):
    """Recognize only native semantic labels inside an identified message row.
    Never infer a file or image from a user's plain text or an avatar.
    """
    labels=[]
    for node in row.iter('node'):
        if cls(node) not in {'ImageView','ViewGroup','FrameLayout','LinearLayout','Button','View'}:continue
        desc=node.get('content-desc','').strip()
        if not desc:continue
        if re.fullmatch(r'(?:对方发送[：:]|我发送[：:])?(?:图片消息|图片|照片|表情消息|表情)',desc):kind='image'
        elif re.fullmatch(r'(?:对方发送[：:]|我发送[：:])?(?:语音消息|语音)(?:[，,：: ]*\d{1,3}秒)?',desc):kind='voice'
        elif re.fullmatch(r'(?:对方发送[：:]|我发送[：:])?(?:文件消息|文件)(?:[，,：:].{1,120})?',desc):kind='file'
        elif re.fullmatch(r'(?:对方发送[：:]|我发送[：:])?(?:视频消息|视频附件)',desc):kind='video_attachment'
        elif re.fullmatch(r'(?:对方发送[：:]|我发送[：:])?引用消息(?:[，,：:].{1,120})?',desc):kind='quote'
        else:continue
        labels.append((kind,desc))
    unique_labels=set(labels)
    if len(unique_labels)!=1:return None
    kind,desc=unique_labels.pop()
    result=dict(actor=actor,kind=kind,text=desc,truncated=False)
    # Only an exact visible native ImageView is eligible for an in-memory
    # cropped preview. Generic containers, stickers and unknown icons are not.
    if actor=='customer' and kind=='image' and '表情' not in desc:
        # The generic bounds reader may normalize negative coordinates.
        # An image leaving the visible window must never become a valid crop.
        parents={child:parent for parent in row.iter() for child in parent}
        def visible_image(n):
            while n is not None:
                if n.get('visible-to-user')=='false':return False
                n=parents.get(n)
            return True
        boxes={tuple(bounds(n)) for n in row.iter('node') if cls(n)=='ImageView'
               and n.get('content-desc','').strip()==desc and valid_box(row) and valid_box(n) and visible_image(n)
               and bounds(n)[2]-bounds(n)[0]>=64 and bounds(n)[3]-bounds(n)[1]>=64
               and bounds(row)[0]<=bounds(n)[0]<bounds(n)[2]<=bounds(row)[2]
               and bounds(row)[1]<=bounds(n)[1]<bounds(n)[3]<=bounds(row)[3]}
        if len(boxes)==1:result['preview_rect']=next(iter(boxes))
    return result


def sticker_label(text):
    return isinstance(text,str) and (text=="自定义表情包" or bool(re.fullmatch(r"[^\r\n]{1,64}\s+表情包",text)))


def dy_flat_row(row,recipient,w):
    """Compose chat with an accessibility avatar and one labelled text bubble."""
    children=row.findall('node')
    if cls(row)!='ViewGroup' or not valid_box(row) or any(
            not valid_box(n) or n.get('package')!=DOUYIN.package or len(n) for n in children):return None
    avatars=[n for n in children if cls(n)=='Button' and clickable(n,DOUYIN.package)
             and n.get('content-desc','').endswith('的头像')]
    if len(avatars)!=1:return None
    av=avatars[0];who=label(av)[:-3];x=centre(av)[0]
    actor='customer' if who==recipient and x<.20*w else 'operator' if who and who!=recipient and x>.80*w else None
    if not actor:return None
    # The shared-video view has a separate reaction strip. Its only text
    # can be the author; never infer a title or tap one of the reactions.
    cards=[n for n in children if cls(n)=='View' and label(n).endswith('视频') and clickable(n,DOUYIN.package)]
    if len(cards)==1:
        left,top,right,bottom=bounds(cards[0])
        authors=[n for n in children if cls(n)=='TextView' and label(n)
                 and left<bounds(n)[0]<bounds(n)[2]<right and top+.72*(bottom-top)<bounds(n)[1]<bounds(n)[3]<bottom]
        gap=left-bounds(av)[2] if actor=='customer' else bounds(av)[0]-right
        if (len(authors)==1 and 0<=gap<.06*w and top<=centre(av)[1]<bottom
                and bottom-top>.18*w and right-left>.18*w and bottom<=bounds(row)[3]
                and not any(cls(n)=='Button' and n is not av and bounds(n)[1]<bottom for n in children)):
            title=label(cards[0])[:-2].strip()
            return dict(actor=actor,kind='video_attachment',text='视频',author=label(authors[0]),
                        point=centre(cards[0]),preview_rect=(left,top,right,bottom),truncated=False,
                        **({'title':title} if title else {}))
    if cards:return None
    images=[n for n in children if cls(n)=='ImageView' and label(n)=='图片'
            and bounds(n)[1]<=centre(av)[1]<=bounds(n)[3] and
            (actor=='customer' and 0<=bounds(n)[0]-bounds(av)[2]<.06*w or
             actor=='operator' and 0<=bounds(av)[0]-bounds(n)[2]<.06*w)]
    if len(images)!=1:return None
    left,top,right,bottom=bounds(images[0])
    if not (bounds(row)[1]<=top<bottom<=bounds(row)[3] and top<=centre(av)[1]<=bottom):return None
    if actor=='customer' and bounds(av)[2]>left or actor=='operator' and bounds(av)[0]<right:return None
    body=[n for n in children if cls(n)=='TextView' and label(n)
          and left<=bounds(n)[0]<bounds(n)[2]<=right and top<=bounds(n)[1]<bounds(n)[3]<=bottom]
    # Custom stickers have a named hit area superimposed on their image.
    # The adjacent reply shortcut can have its own icon and label.
    stickers=[n for n in children if cls(n)=='Button' and sticker_label(label(n))]
    if stickers:
        if (len(stickers)!=1 or body or min(right-left,bottom-top)<64
                or bounds(stickers[0])!=(left,top,right,bottom)
                or not clickable(stickers[0],DOUYIN.package)):return None
        return dict(actor=actor,kind='image',text=label(stickers[0]),truncated=False,
                    sticker=True,preview_rect=(left,top,right,bottom))
    if (not body and right-left>=64 and bottom-top>=64
            and len([n for n in children if cls(n)=='ImageView'])==1
            and not any(cls(n)=='TextView' and bounds(n)[3]>top for n in children)
            and len([n for n in children if cls(n)=='View' and bounds(n)==(left,top,right,bottom)
                     and clickable(n,DOUYIN.package)])==1):
        if actor=='operator':
            # Native outbound photo. A single hit surface over the image,
            # two passive layers, and optionally a timestamp above it.
            layers=[n for n in children if cls(n)=='View']
            if (len(layers)!=3 or any(label(n) or bounds(n)!=(left,top,right,bottom) for n in layers)
                    or any(n is not av and n is not images[0] and n not in layers
                           and (cls(n)!='TextView' or n.get('clickable')=='true') for n in children)
                    or images[0].get('clickable')=='true'):return None
            return dict(actor=actor,kind='image',text='图片',truncated=False)
        return dict(actor=actor,kind='image',text='图片',truncated=False,
                    preview_rect=(left,top,right,bottom))
    if len(body)!=1 or any(n is not av and n.get('clickable')=='true'
            and bounds(n)[0]<right and bounds(n)[2]>left
            and bounds(n)[1]<bottom and bounds(n)[3]>top for n in children):return None
    value=label(body[0]).strip()
    if not value:return None
    return dict(actor=actor,kind='text',text=value[:2000],truncated=len(value)>2000)


def _dy_text_group(row,item,previous,w,*,composer_edge=False,head_edge=False):
    """Continue a flat text stack only from an avatar-identified bubble.

    Android may omit the avatar on consecutive messages. A matching native
    long-press surface, padding, side, adjacency and uninterrupted group
    must agree. Position alone is never a sender.
    """
    if (item and item.get("kind")!="text" or not item and not previous
            or cls(row)!="ViewGroup" or not valid_box(row) or not full_width(row,w)
            or label(row) or row.get("clickable")=="true"):return item,None
    children=list(row)
    if any(len(n) or not valid_box(n) or n.get("package")!=DOUYIN.package
           or n.get("visible-to-user")=="false" or n.get("enabled")=="false" for n in children):
        return item,None
    # The anchor was already authenticated by dy_flat_row, including avatar.
    if item:
        children=[n for n in children if cls(n)!="Button"]
    pictures=[n for n in children if cls(n)=="ImageView" and label(n)=="图片"]
    if len(pictures)!=1:return item,None
    box=bounds(pictures[0])
    left,top,right,bottom=box
    if (not item and top!=bounds(row)[1] or bottom!=bounds(row)[3]
            or not 0<=left<right<=w or bottom<=top):return item,None
    if item:children=[n for n in children if bounds(n)[3]>top]
    layers=[n for n in children if cls(n)=="View" and not label(n) and bounds(n)==box]
    body=[n for n in children if cls(n)=="TextView" and label(n)]
    if (len(body)!=1 or len(children)!=len(layers)+2 or not layers
            or any(n.get("clickable")=="true" for n in children)
            or sum(n.get("long-clickable")=="true" for n in layers)!=1):return item,None
    l,t,r,b=bounds(body[0])
    # A growing composer clips both the last bubble and its text at the
    # list edge. Only a focused, nonempty editor can explain that edge.
    # The publisher still needs the complete original text and draft.
    clipped=composer_edge and not item and b==bottom
    # A sheet can clip both the avatar and the oldest bubble at the
    # list's top edge. Use its surviving inset as the expected symmetric
    # top padding of the next, complete bubble. Still require a proven actor.
    cut=(head_edge and item is not None and bounds(row)[1]==top and top<=t<b<bottom
         and t-top<bottom-b
         and any(cls(n)=="Button" and label(n).endswith("的头像") and bounds(n)[1]==top
                 and bounds(n)[3]-top<bounds(n)[2]-bounds(n)[0] for n in row))
    if not (left<l<r<right and (top<t or cut) and t<b and (b<bottom or clipped)):return item,None
    text=label(body[0]).strip()
    if not text:return item,None
    actor=item["actor"] if item else previous[0]
    side=left if actor=="customer" else right
    frame=(side,l-left,right-r,b-bottom if cut else top-t,b-bottom)
    if not item:
        _,last,padding=previous
        if clipped:frame=frame[:-1]+padding[-1:]
        if (not 0<=top-last<=min(.03*w,.32*(bottom-top))
                or any(abs(a-b)>max(1,.003*w) for a,b in zip(frame,padding))):
            return None,None
        item=dict(actor=actor,kind="text",text=text[:2000],truncated=len(text)>2000)
    return item,(actor,bottom,frame) if not item.get("truncated") else None


def dy_row(row,recipient,w):
    av=[n for n in row.iter('node') if matches(n,'dt_','Button') and n.get('content-desc','').endswith('\u7684\u5934\u50cf')]
    if len(av)!=1:return None
    avatar=av[0].get('content-desc')[:-3];x=centre(av[0])[0]
    actor='customer' if avatar==recipient and x<.20*w else 'operator' if avatar and avatar!=recipient and x>.80*w else None
    if not actor:return None
    body=[n for n in row.iter('node') if matches(n,'content_layout','LinearLayout')]
    if len(body)==1:
        text=[n for n in body[0].findall('node') if cls(n)=='TextView' and n.get('text','').strip()]
        if len(text)==1:
            value=text[0].get('text').strip();return dict(actor=actor,kind='text',text=value[:2000],truncated=len(value)>2000)
    card=[n for n in row.iter('node') if matches(n,'sof','FrameLayout') and label(n).endswith('\u89c6\u9891') and label(n)]
    authors=[n for n in row.iter('node') if matches(n,'fqg','TextView') and label(n)]
    if len(card)==len(authors)==1:
        return dict(actor=actor,kind='video',title=label(card[0])[:-2].strip(),author=label(authors[0]),point=centre(card[0]),text=label(card[0])[:2000])
    # Observed outbound share card uses a separate s3j label and no fqg.
    shares=[n for n in row.iter('node') if matches(n,'s3j','Button') and label(n).startswith('[\u5206\u4eab\u89c6\u9891]')]
    if len(shares)==1 and actor=='operator':return dict(actor=actor,kind='video',title=label(shares[0]),author='',text=label(shares[0])[:2000])
    return explicit_attachment(row,actor)


def xhs_row(row,w):
    # The actual 1:1 chat has a single direct bubble shell, an avatar-side
    # RelativeLayout containing a clickable avatar, and a content FrameLayout.
    # Direction is accepted only with that full native structure and opposing
    # avatar/bubble placement, never based on text position alone.
    shells=[n for n in row.findall('node') if cls(n)=='FrameLayout' and full_width(n,w)]
    if len(shells)!=1:return None
    groups=[n for n in shells[0].findall('node') if cls(n)=='ViewGroup']
    if len(groups)!=1:return None
    g=groups[0]; avatars=[n for n in g.findall('node') if cls(n)=='RelativeLayout' and len([a for a in n.findall('node') if cls(a)=='ImageView' and a.get('clickable')=='true'])==1]
    bubbles=[n for n in g.findall('node') if cls(n)=='FrameLayout']
    if len(avatars)!=1 or len(bubbles)!=1:return None
    a,b=avatars[0],bubbles[0];ax=centre(a)[0];ab=bounds(a);bb=bounds(b)
    actor='customer' if ax<.18*w and ab[2]<=bb[0] else 'operator' if ax>.82*w and bb[2]<=ab[0] else None
    if not actor:return None
    # Two plain linear layers and one text child (confirmed outgoing). Never
    # flatten share-card captions, buttons, quote or image into a text message.
    outer=b.findall('node')
    # The native photo has a clickable image and a passive mask at
    # precisely the same bounds. Neither is a label, sticker or share card.
    if (len(g) == 2 and len(outer) == 1 and cls(outer[0]) == "ViewGroup"
            and len(outer[0]) == 1 and cls(outer[0][0]) == "FrameLayout"
            and len(outer[0][0]) == 2 and valid_box(b)
            and .18*w < bb[2]-bb[0] < .7*w and bb[3]-bb[1] > .18*w):
        picture, mask = outer[0][0]
        if (cls(picture) == "ImageView" and cls(mask) == "View" and not len(picture) and not len(mask)
                and all(n.get("package") == XHS.package and not label(n) and valid_box(n)
                        and bounds(n) == bb and n.get("visible-to-user") != "false"
                        and (n.get("clickable") == "true") == (n is picture)
                        for n in b.iter("node"))
                and picture.get("enabled") == "true" and valid_box(row)
                and bounds(row)[0] <= bb[0] < bb[2] <= bounds(row)[2]
                and bounds(row)[1] <= bb[1] < bb[3] <= bounds(row)[3]):
            result = dict(actor=actor, kind="image", text="图片", truncated=False)
            if actor == "customer":
                result["preview_rect"] = tuple(bb)
            return result
    # XHS renders a native animated sticker as a single unlabelled square
    # view. Accept only the complete nested bubble, never its avatar.
    if (clickable(b,XHS.package) and b.get("long-clickable")=="true"
            and .21*w<bb[2]-bb[0]<.36*w and abs((bb[2]-bb[0])-(bb[3]-bb[1]))<=2):
        current=b
        for role in ("LinearLayout","LinearLayout","FrameLayout","FrameLayout","View"):
            child=current.findall("node")
            if len(child)!=1:break
            current=child[0]
            # Bundled static stickers use an unlabelled ImageView in
            # exactly the same long-clickable square as animated ones.
            photo=role=="View" and cls(current)=="ImageView" and not rid(current)
            if (cls(current)!=role and not photo or current.get("package")!=XHS.package or label(current)
                    or bounds(current)!=bb or current.get("clickable")=="true"):break
        else:
            if not len(current):
                return dict(actor=actor,kind="image",text="[表情]",truncated=False,sticker=True,
                            preview_rect=tuple(bb))
    if len(outer)==1 and cls(outer[0])=='LinearLayout':
        children=outer[0].findall('node')
        if len(children)==1 and cls(children[0])=='LinearLayout':
            leaves=children[0].findall('node')
            if len(leaves)==1 and cls(leaves[0])=='TextView' and leaves[0].get('text','').strip():
                value=leaves[0].get('text').strip();return dict(actor=actor,kind='text',text=value[:2000],truncated=len(value)>2000)
        cards=[]
        for vg in children:
            if cls(vg)!='ViewGroup':continue
            for card in vg.findall('node'):
                if cls(card)!='LinearLayout' or card.get('clickable')!='true':continue
                direct=card.findall('node'); images=[n for n in direct if cls(n)=='RelativeLayout' and any(cls(k)=='ImageView' for k in n.iter('node'))]
                titles=[n for n in direct if cls(n)=='TextView' and label(n)]
                by=[n for n in direct if cls(n)=='LinearLayout' and len([k for k in n.findall('node') if cls(k)=='TextView' and label(k)])==1 and any(cls(k)=='ImageView' for k in n.iter('node'))]
                if len(images)==len(titles)==len(by)==1:
                    author=next(k for k in by[0].findall('node') if cls(k)=='TextView' and label(k));cards.append((titles[0],author))
        if len(cards)==1:
            title,author=cards[0];return dict(actor=actor,kind='post',title=label(title),author=label(author),text=label(title)[:2000],point=centre(title))
    return explicit_attachment(b,actor)


def _dy_file_row(row,recipient,w,container):
    """A native nested document inside the otherwise flat chat list.

    A file separates turns, but neither its icon nor its name is an image,
    a message body, a receipt, or permission to open the document.
    """
    if (cls(row)!='FrameLayout' or len(row)!=1 or cls(row[0])!='ViewGroup'
            or not full_width(row,w) or not valid_box(container)):return None
    for parent in row.iter('node'):
        if (not valid_box(parent) or parent.get('package')!=DOUYIN.package
                or parent.get('visible-to-user')=='false' or parent.get('enabled')=='false'):return None
        l,t,r,b=bounds(parent)
        for child in parent:
            if not valid_box(child):return None
            x,y,u,v=bounds(child)
            if not (l<=x<u<=r and t<=y<v<=b):return None
    if not bounds(container)[1]<=bounds(row)[1]<bounds(row)[3]<=bounds(container)[3]:return None
    parts=list(row[0])
    if len(parts)==3 and matches(parts[0],'l5-','LinearLayout'):
        stamp=parts.pop(0)
        if (len(stamp)!=1 or not matches(stamp[0],'smm','TextView') or len(stamp[0])
                or bounds(stamp)[3]>min(bounds(n)[1] for n in parts)):return None
    if (len(parts)!=2 or not matches(parts[0],'m5y','ViewGroup')
            or not matches(parts[1],'dth','FrameLayout') or len(parts[1])!=1
            or not matches(parts[1][0],'dti','Button') or len(parts[1][0])):return None
    av=parts[1][0]
    desc=av.get('content-desc','')
    if not desc.endswith('的头像') or not desc[:-3].strip() or av.get('text'):return None
    card=parts[0]
    for key,role in (('fn+','LinearLayout'),('dtl','FrameLayout'),
                     ('content_layout','LinearLayout'),('d+v','ViewGroup')):
        if len(card)!=1 or not matches(card[0],key,role):return None
        card=card[0]
    if ([(rid(n),cls(n)) for n in card]!=[
            ('lq6','ImageView'),('lq8','ImageView'),('vu2','TextView'),
            ('f1r','TextView'),('fqx','View'),('z_r','LinearLayout')]
            or any(len(n) for n in card[:-1])):return None
    name,size,footer=card[2],card[3],card[-1]
    if (len(footer)!=2 or not matches(footer[0],'z_o','ImageView')
            or not matches(footer[1],'z_l','TextView') or any(len(n) for n in footer)
            or footer[1].get('text')!='文件' or not name.get('text','').strip()
            or not re.fullmatch(r'[0-9]+(?:[.,][0-9]+)?\s*[KMGT]?B',size.get('text',''),re.I)
            or not bounds(name)[3]<=bounds(size)[1]<bounds(size)[3]<=bounds(footer)[1]):return None
    x,y=centre(av)
    l,t,r,b=bounds(card)
    if not t<=y<b:return None
    if desc[:-3]==recipient and x<.20*w and 0<=l-bounds(av)[2]<.06*w:actor='customer'
    elif desc[:-3]!=recipient and x>.80*w and 0<=bounds(av)[0]-r<.06*w:actor='operator'
    else:return None
    # Distinguish two files without passing filenames to the model.
    from hashlib import sha256
    token=sha256((name.get('text')+'\0'+size.get('text')).encode()).hexdigest()
    return dict(actor=actor,kind='file',text='[文件]',title=token,truncated=False)


def dy_centered_notice(row,w,h):
    """Compact centred app notices have no avatar or chat bubble."""
    if cls(row)!='ViewGroup' or not valid_box(row) or bounds(row)[3]-bounds(row)[1]>.06*h:return False
    nodes=row.findall('node')
    if len(nodes) not in (2,3) or not full_width(row,w):return False
    if any(n.get('package')!=DOUYIN.package or not valid_box(n) or len(n) or
           n.get('clickable')=='true' or abs(centre(n)[0]-w/2)>.02*w for n in nodes):return False
    if [cls(n) for n in nodes] not in (['View','TextView'],['TextView','View','TextView']):return False
    panel,caption=nodes[-2:]
    left,top,right,bottom=bounds(panel)
    l,t,r,b=bounds(caption)
    return bool(label(caption) and not label(panel) and left<l<r<right and top<=t<b<=bottom)


def observed_rows(root,recipient,spec):
    view=chat_view(root,recipient,spec)
    if view is None:raise TargetUnavailable
    container,editor,w,h=view;out=[]
    parents={child:parent for parent in root.iter() for child in parent}
    group=None
    for row in container.findall('node'):
        if spec==DOUYIN and rid(container)=='v5d':
            if dy_centered_notice(row,w,h):
                group=None
                continue
            edge=(row is container[-1] and group is not None and valid_box(row)
                  and bounds(row)[3]==bounds(container)[3] and editor.get("focused")=="true"
                  and editor.get("showing-hint-text")=="false" and bool(editor.get("text")))
            head=(row is container[0] and valid_box(row) and bounds(row)[1]==bounds(container)[1])
            if cls(row)=='FrameLayout':
                item,group=_dy_file_row(row,recipient,w,container),None
            else:
                item,group=_dy_text_group(row,dy_flat_row(row,recipient,w),group,w,
                                          composer_edge=edge,head_edge=head)
            # Android clips the oldest bubble to the list's top edge. A
            # partial predecessor cannot anchor a receipt or a latest turn.
            if (item is None and not out and row is container[0] and len(container)>1
                    and valid_box(row) and bounds(row)[1]==bounds(container)[1]
                    and any(cls(n)=='ImageView' and valid_box(n) and bounds(n)[1]==bounds(row)[1]
                            for n in row.findall('node'))):continue
        else:item=dy_row(row,recipient,w) if spec==DOUYIN else xhs_row(row,w)
        if item is None:item=dict(actor='unknown',kind='unreadable')
        # Preserve the attachment label for manual review, but do not crop
        # an image belonging to a cached or explicitly hidden row/container.
        if 'preview_rect' in item:
            l,t,r,b=item["preview_rect"]
            x,y,u,v=bounds(container)
            if not (x<=l<r<=u and y<=t<b<=v):
                item.pop("preview_rect")
            current=row
            while current is not None:
                if current.get('visible-to-user')=='false':
                    item.pop('preview_rect',None);break
                current=parents.get(current)
        if 'point' in item and not (bounds(container)[1]<item['point'][1]<bounds(container)[3]):item.pop('point')
        out.append(item)
    return out,editor


def conversation(root,recipient,spec):
    if chat_view(root,recipient,spec) is None:return None
    rows,editor=observed_rows(root,recipient,spec);messages=[];gaps=0
    # Preserve existing conservative text interface. Media-aware caller uses
    # observed_rows(), not this legacy interface, until its evidence is ready.
    for row in rows:
        if row.get('kind')=='text':messages.append({k:row[k] for k in ('actor','text','truncated')})
        else:gaps+=1
    return dict(recipient=recipient,messages=messages[-20:],unclassified_rows=gaps,
                earlier_visible_omitted=max(0,len(messages)-20),coverage='visible_only',editor_busy=editor_busy(editor,spec))
