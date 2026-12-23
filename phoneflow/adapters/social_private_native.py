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


def badge(row):
    # Search ONLY the system-provided row descriptor and exact leaf badge
    # descriptors; don't treat preview text or numbers as unread counts.
    values=set()
    for n in row.iter('node'):
        desc=n.get('content-desc','').strip()
        if n is row:
            # Native row summaries put a count in the second field, before
            # the message preview. The preview can itself contain these words.
            parts=re.split('[,\uff0c]',desc)
            parts=parts[1:2]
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


def inbox(root,allowed,spec):
    w,h=viewport(root); visible=nodes(root,spec)
    if spec==DOUYIN:
        pools=[n for n in visible if matches(n,'ze-','RecyclerView') and full_width(n,w)]
        if not pools:return None
        container=unique(pools)
        # Explicit main inbox header and list ID, not story ribbon or search.
        unique(n for n in visible if matches(n,'tv_title') and label(n)==spec.heading and centre(n)[1]<.15*h)
        def title(row):
            if cls(row)!='Button':return None
            avatars=[n for n in row.findall('node') if cls(n)=='ImageView' and bounds(n)[0]<.15*w and bounds(n)[2]-bounds(n)[0]>.10*w and label(n)]
            if len(avatars)!=1:return None
            name=label(avatars[0])
            titles=[n for n in row.findall('node') if cls(n)=='TextView' and label(n)==name and .16*w<bounds(n)[0]<.45*w]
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
            inner=[n for n in row.findall('node') if cls(n)=='RelativeLayout' and clickable(n,spec.package)]
            if len(inner)!=1:return None
            r=inner[0]; children=list(r)
            if not any(cls(n)=='ImageView' and clickable(n,spec.package) and bounds(n)[0]<.15*w for n in children):return None
            groups=[n for n in children if cls(n)=='ViewGroup' and .12*w<bounds(n)[0]<.35*w]
            if len(groups)!=1:return None
            labels=[n for n in groups[0].findall('node') if cls(n)=='TextView' and label(n)]
            return labels[0] if len(labels)==1 else None
    found={name:[] for name in set(allowed)}
    for row in container.findall('node'):
        if not clickable(row,spec.package) or not full_width(row,w):continue
        b=bounds(row)
        if not .025*h<=b[3]-b[1]<=.20*h:continue
        t=title(row)
        if t is None or label(t) not in found:continue
        name=label(t)
        try:u=badge(row)
        except TargetUnavailable:found[name].extend((None,None));continue
        found[name].append(InboxRow(name,u,centre(t)))
    return sorted((rs[0] for rs in found.values() if len(rs)==1),key=lambda r:r.point[1])


def chat_view(root,recipient,spec):
    w,h=viewport(root);visible=nodes(root,spec)
    if spec==DOUYIN:
        native=[n for n in visible if matches(n,'v6i','RecyclerView')]
        if not native:return None
        container=unique(native)
        unique(n for n in visible if matches(n,'vwp','TextView') and label(n)==recipient and centre(n)[1]<.15*h)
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
    # Explicit, observed unfocused native hints only; a focused field still
    # requires verification of the same hint before and after program focus.
    hints={XHS:{'\u53d1\u6d88\u606f\u2026'},DOUYIN:{'\u2006\u53d1\u6d88\u606f\u6216\u6309\u4f4f\u8bf4\u8bdd...'}}
    return bool(value.strip()) and not (editor.get('focused')=='false' and value in hints[spec])


def focused_placeholder(editor,spec):
    # Caller must have verified the field empty BEFORE its own focus gesture.
    return editor.get('focused')=='true' and editor.get('text','') in ({'', '\u2006\u53d1\u6d88\u606f'} if spec==DOUYIN else {'','\u53d1\u6d88\u606f\u2026'})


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
    return None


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
    return None


def observed_rows(root,recipient,spec):
    view=chat_view(root,recipient,spec)
    if view is None:raise TargetUnavailable
    container,editor,w,h=view;out=[]
    for row in container.findall('node'):
        item=dy_row(row,recipient,w) if spec==DOUYIN else xhs_row(row,w)
        if item is None:item=dict(actor='unknown',kind='unreadable')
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
