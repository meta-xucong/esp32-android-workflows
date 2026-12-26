"""Read-only native notification checkpoint, not a fabricated comment queue.

Both native entry/empty states were observed on the supported Android handset.
A nonempty layout awaits exact commenter, work and original-comment evidence.
Unverified previews cannot authorize any reply; the separate local association
helper consumes only an individually confirmed original.
"""
from . import social_private_once as once
from .adapters import social_identity as native
from .adapters.forward import option
from .device.views import label,centre,size,bounds
from .publishing import TargetUnavailable,unique
import re

ACTIVITY={
    'xhs':b'com.xingin.im.ui.message.msgcenter.MsgCenterActivity',
    'douyin':b'com.ss.android.ugc.aweme.socialnotice.view.activity.IntegratedInteractionActivity',
}


def visible_rect(node,parents,w,h,container=None,*,allow_clipped=False):
    """Require positive native visibility; clipped rows cannot expose text."""
    match=re.fullmatch(r'\[(-?\d+),(-?\d+)\]\[(-?\d+),(-?\d+)\]',node.get('bounds',''))
    if not match:return None
    l,t,r,b=map(int,match.groups())
    if not (l<r and t<b):return None
    current=node
    while current is not None:
        if current.get('visible-to-user')=='false':return None
        current=parents.get(current)
    x1,y1,x2,y2=container or (0,0,w,h)
    if allow_clipped:
        l,t,r,b=max(x1,l),max(y1,t),min(x2,r),min(y2,b)
        if l>=r or t>=b:return None
    elif not (x1<=l<r<=x2 and y1<=t<b<=y2):return None
    return l,t,r,b

def entry_point(tree,platform):
    spec=native.SPECS[platform];w,h=size(tree);nodes=native.nodes(tree,platform)
    unique(n for n in nodes if label(n)=='消息' and centre(n)[1]<.13*h)
    if platform=='xhs':
        unique(n for n in nodes if n.get('class','').endswith('TextView') and label(n)=='评论和@'
               and centre(n)[1]<.3*h)
        # Require the three observed system shortcuts together, not a
        # conversation preview or a generic comment button.
        if not {'评论和@','赞和收藏','新增关注'}<={label(n) for n in nodes if centre(n)[1]<.3*h}:
            raise TargetUnavailable
        return option(tree,spec.package,'评论和@')
    row=unique(n for n in nodes if n.get('class')=='android.widget.Button' and n.get('clickable')=='true'
               and n.get('enabled')!='false' and n.get('content-desc','').replace('，',',').startswith('互动消息,')
               and any(label(c)=='互动消息' and c.get('class','').endswith('TextView') for c in n.iter('node')))
    return centre(row)


def classify(tree,platform,component):
    if platform not in ACTIVITY or component[1]!=ACTIVITY[platform]:raise TargetUnavailable
    spec=native.SPECS[platform];w,h=size(tree);parents={c:n for n in tree.iter() for c in n}
    nodes=[n for n in native.nodes(tree,platform) if visible_rect(n,parents,w,h)]
    # Do not navigate or read a foreground composer or unrelated activity.
    if any(n.get('class','').endswith('EditText') for n in native.nodes(tree,platform)):raise TargetUnavailable
    header='收到的评论和@' if platform=='xhs' else '互动消息'
    unique(n for n in nodes if label(n)==header and centre(n)[1]<.14*h)
    if platform=='xhs':
        empty=[n for n in nodes if label(n)=='暂无消息，多发笔记可以收获评论～' and .22*h<centre(n)[1]<.75*h]
        confirmed=len(empty)==1
    else:
        # The actual Douyin tab mixes comments with other interactions.
        unique(n for n in nodes if label(n)=='新关注我的' and centre(n)[1]<.14*h)
        title=[n for n in nodes if n.get('resource-id','').endswith('/tv_title')
               and label(n)=='你还没有收到互动消息' and .22*h<centre(n)[1]<.75*h]
        desc=[n for n in nodes if n.get('resource-id','').endswith('/tv_desc')
              and label(n)=='赶快去和朋友互动起来吧' and .22*h<centre(n)[1]<.75*h]
        confirmed=len(title)==len(desc)==1
    # The empty marker must not coexist with a row collection: ambiguous,
    # loading, or nonempty variants remain manual review. No inferred count.
    empty_labels={header,'返回','新关注我的','暂无消息，多发笔记可以收获评论～',
                  '你还没有收到互动消息','赶快去和朋友互动起来吧'}
    for n in tree.iter('node'):
        if n.get('package')!=spec.package or not n.get('class','').endswith(('RecyclerView','ListView')):continue
        pool_visible=visible_rect(n,parents,w,h,allow_clipped=True)
        if pool_visible and any(label(c) and label(c) not in empty_labels and c.get('package')==spec.package
                and visible_rect(c,parents,w,h,pool_visible,allow_clipped=True)
                for c in n.iter('node') if c is not n):confirmed=False
    result={'status':'empty' if confirmed else 'needs_review',
            'scope':'native_comments_mentions' if platform=='xhs' else 'native_interactions',
            'count':0 if confirmed else None,
            'reason':('平台显示没有收到评论和@。' if platform=='xhs' else '平台显示没有互动通知。') if confirmed else '已定位原生通知页。请核实通知的原作品和原评论后再关联本机评论记录；没有自动回复。'}
    if not confirmed:
        # Unverified visible text is useful to a human, but is not a parsed
        # comment record, identity, unread count, or eligible reply target.
        preview=[]
        pools=[n for n in nodes if n.get('class','').endswith(('RecyclerView','ListView'))
               and bounds(n)[0]<.15*w and bounds(n)[2]>.85*w and bounds(n)[1]>.06*h]
        if len(pools)==1:
            pool_rect=visible_rect(pools[0],parents,w,h)
            for row in pools[0].findall('node'):
                row_rect=visible_rect(row,parents,w,h,pool_rect)
                if not row_rect:continue
                values=list(dict.fromkeys(label(c).strip()[:240] for c in row.iter('node')
                    if c.get('package')==spec.package and c.get('class','').endswith('TextView')
                    and visible_rect(c,parents,w,h,row_rect) and label(c).strip() and label(c) not in empty_labels))
                if values:preview.append(' · '.join(values)[:480])
                if len(preview)>=10:break
        result['visible_preview']=preview
        result['requires_original_confirmation']=True
    return result


def scan(app,platform,alias,*,stop=None,expected_binding=None,progress=lambda _:None):
    """One supervised read-only account scan. Opening may clear native red dots."""
    if platform not in ACTIVITY:raise TargetUnavailable
    spec=native.SPECS[platform]
    with once.session(app,alias,stop,expected_binding=expected_binding) as (phone,binding,lease):
        authorized=[c for c in once.contacts(app.work,platform,binding) if c.enabled]
        names=list(dict.fromkeys(c.name for c in authorized))
        progress('核实当前账号')
        account,tree=native.own_inbox(phone,platform,names or None)
        if authorized and not any(c.account==account for c in authorized):raise TargetUnavailable
        point=entry_point(tree,platform)
        progress('读取原生通知')
        phone.guard_call(force=True);native.require_ready(phone,platform);phone.tap(*point);phone.pause(.7)
        native.require_ready(phone,platform)
        page=phone.layout();component=phone.focused_component(spec.package)
        report=classify(page,platform,component)
        # Only return from the positively identified notification page; never
        # Back through an unknown modal or editor.
        phone.guard_call(force=True)
        latest=phone.layout()
        if phone.focused_component(spec.package)!=component or classify(latest,platform,component)!=report:raise TargetUnavailable
        phone.key('BACK');phone.pause(.6);native.require_ready(phone,platform)
        returned=phone.layout()
        if names:once.inbox_rows(returned,names,spec)
        else:
            # Same system entry and verified message heading, no private rows read.
            entry_point(returned,platform)
        report['returned_to_inbox']=True
        report['platform']=platform
        report['device']=alias
        report['account_ref']=account
        report['binding_revision']=binding['revision']
        report['device_id']=binding['device_id']
        return report
