"""Native account/contact identity for supervised private replies.

Registration never treats a display name as a stable identity. We use only
labelled public account IDs shown on the original account/profile screen.
No internal URI, clipboard, hidden API, or fuzzy contact matching is used.
"""
from dataclasses import dataclass
import re
from ..device import screen
from ..device.views import bounds, centre, label, size
from ..publishing import TargetUnavailable, unique
from .social_private_view import DOUYIN, XHS, inbox_rows
from .social_private_native import chat_view, observed_rows, editor_busy, focused_placeholder

SPECS={'douyin':DOUYIN,'xhs':XHS}
ACCOUNT_ID=re.compile(r'[A-Za-z0-9_.-]{1,100}')
ID_LABEL={'douyin':'抖音号','xhs':'小红书号'}
OWN_CONTROLS={'编辑资料','编辑主页','编辑个人资料'}


def nodes(tree,platform):
    spec=SPECS[platform]
    return [n for n in tree.iter('node') if n.get('package')==spec.package and len(bounds(n))==4 and bounds(n)[2]>bounds(n)[0] and bounds(n)[3]>bounds(n)[1]]


def account_id(tree,platform,*,own=False,name=None):
    """Prove a native profile from exact labels, not an ID in a bio or post."""
    w,h=size(tree); visible=nodes(tree,platform)
    header=[n for n in visible if centre(n)[1]<.56*h]
    parents={c:n for n in tree.iter() for c in n}
    def own_control(n):
        if label(n) not in OWN_CONTROLS:return False
        if n.get('clickable')=='true':return True
        parent=parents.get(n)
        # XHS may put the click on a same-size wrapper around the icon
        # and edit label. Never accept the outer toolbar or a bio string.
        if (platform=="xhs" and parent is not None and parent.get("clickable")!="true"
                and label(n)=="编辑主页" and centre(n)[1]<.15*h
                and parent.get("package")==SPECS[platform].package
                and any(label(tab)=="我" and tab.get("selected")=="true" and
                        centre(tab)[1]>.85*h for tab in visible)):
            wrapper=parents.get(parent)
            if (wrapper is not None and bounds(wrapper)==bounds(parent) and len(wrapper)==1
                    and len(bounds(parent))==4 and bounds(parent)[2]-bounds(parent)[0]<.40*w):
                parent=wrapper
        return parent is not None and parent.get('package')==SPECS[platform].package and parent.get('clickable')=='true' and len(bounds(parent))==4 and bounds(parent)[3]-bounds(parent)[1]<.15*h
    if own:
        if not any(own_control(n) for n in header):raise TargetUnavailable
    else:
        if not name or not any(n.get('class','').endswith('TextView') and label(n)==name and centre(n)[1]<.45*h for n in header):raise TargetUnavailable
        if any(own_control(n) for n in header):raise TargetUnavailable
    # Profile IDs are explicit standalone labels. Duplicated text/desc for
    # the same field is okay; distinct conflicting IDs are not.
    ids=set()
    for n in header:
        if not n.get('class','').endswith(('TextView','Button','ViewGroup')):continue
        for value in (n.get('text',''),n.get('content-desc','')):
            m=re.fullmatch(ID_LABEL[platform]+r'\s*[:：]\s*([A-Za-z0-9_.-]{1,100})\s*',value.strip())
            if m:ids.add(m[1])
    return unique(ids)


def nav(tree,platform,word):
    w,h=size(tree); eligible=[n for n in nodes(tree,platform) if n.get('class','').endswith('TextView') and label(n)==word and bounds(n)[1]>.84*h and bounds(n)[3]<=h]
    return centre(unique(eligible))


def profile_entry(tree,platform,recipient):
    """Use the verified conversation's own title control, never nearby menus."""
    w,h=size(tree); spec=SPECS[platform]; visible=nodes(tree,platform)
    # Must already be the requested chat, including the composer and list.
    if chat_view(tree,recipient,spec) is None:raise TargetUnavailable
    titles=[n for n in visible if n.get('class','').endswith('TextView') and label(n)==recipient and centre(n)[1]<.15*h and .12*w<centre(n)[0]<.85*w]
    title=unique(titles)
    parents={c:n for n in tree.iter() for c in n}
    point=None; n=title
    while n is not None and n.get('package')==spec.package:
        b=bounds(n)
        if len(b)!=4 or b[1]>.14*h or b[3]>.18*h or b[2]-b[0]>.67*w or b[3]-b[1]>.11*h:break
        if n.get('clickable')=='true' and n.get('enabled')!='false':
            # Reject containers that also contain phone/video call or menu buttons.
            if any(any(k in label(x) for k in ('返回','更多','设置','通话','举报','视频电话')) for x in n.iter('node')):break
            point=centre(title);break
        n=parents.get(n)
    if point:return point
    avatars=[n for n in visible if label(n) in {recipient+'的头像',recipient+'头像'} and n.get('clickable')=='true' and centre(n)[1]<.15*h and .07*w<centre(n)[0]<.35*w]
    if avatars:return centre(unique(avatars))
    # The XHS header avatar may have no accessibility text; only a unique
    # small clickable portrait immediately left of the exact chat title is
    # eligible for this read-only profile visit. The profile ID must still
    # match the registered contact before any content is processed.
    if platform=="xhs":
        adjacent=[n for n in visible if n.get('class','').endswith('ImageView') and n.get('clickable')=='true'
                  and .10*w<centre(n)[0]<.25*w and centre(n)[1]<.15*h and abs(centre(n)[1]-centre(title)[1])<.06*h
                  and .045*w<bounds(n)[2]-bounds(n)[0]<.16*w]
        return centre(unique(adjacent))
    raise TargetUnavailable


def require_ready(phone,platform):
    phone.guard_call(force=True)
    if screen.read_screen(phone).status!='ready':raise TargetUnavailable
    phone.require_focus(SPECS[platform].package)


def open_app(phone,platform):
    spec=SPECS[platform];phone.guard_call(force=True)
    from ..device.hid_control import controller
    control=controller(phone)
    if control:
        control.target(spec.package)
        phone._social_private=True
    if getattr(phone, '_social_snapshot_package', None) != spec.package:
        phone._social_snapshot_package=spec.package;phone._social_snapshot_fast=False
    if screen.read_screen(phone).status!='ready':raise TargetUnavailable
    from ..device.android import LayoutUnavailable
    try:phone.require_focus(spec.package);return
    except LayoutUnavailable:pass
    if control:
        phone.launch(spec.package);phone.pause(1.4);phone.require_focus(spec.package)
        return
    raw=phone.shell('cmd','package','resolve-activity','--brief','-a','android.intent.action.MAIN','-c','android.intent.category.LAUNCHER','-p',spec.package).decode('utf8','replace')
    pattern=re.compile(re.escape(spec.package)+r'/[A-Za-z0-9_.$]+')
    component=unique(s.strip() for s in raw.splitlines() if pattern.fullmatch(s.strip()))
    phone.start('-n',component);phone.pause(1.4);phone.require_focus(spec.package)


def close_owned_keyboard(phone,platform,tree,owned_drafts):
    """A long owned draft can shrink the conversation below its normal layout.

    Close only the confirmed IME, with a unique exact chat heading and the
    exact focused draft in the current native application. No text is changed.
    """
    if not owned_drafts:return tree
    w,h=size(tree);visible=nodes(tree,platform)
    editors=[n for n in visible if n.get('class','').endswith('EditText') and n.get('focused')=='true' and bounds(n)[1]>.36*h]
    if len(editors)!=1:return tree
    value=editors[0].get('text')
    matches=[name for name,text in owned_drafts.items() if value==text and sum(
        n.get('class','').endswith('TextView') and label(n)==name and centre(n)[1]<.15*h and .12*w<centre(n)[0]<.85*w for n in visible)==1]
    if len(matches)!=1 or phone.keyboard_visible() is not True:return tree
    require_ready(phone,platform);phone.key('BACK');phone.pause(.65);require_ready(phone,platform)
    returned=phone.layout();view=chat_view(returned,matches[0],SPECS[platform])
    if view is None or view[1].get('text')!=value or phone.keyboard_visible() is True:raise TargetUnavailable
    return returned


def dismiss_private_notice(phone,platform,tree):
    """Recognize the native XHS notification offer and decline it once.
    No notification permission is granted and unknown prompts are untouched.
    """
    if platform!='xhs':return tree
    from ..assistant.screen_recovery import NOTICE_PRIVATE,view_words,known
    package=SPECS[platform].package
    if not NOTICE_PRIVATE<=view_words(tree,package):return tree
    if phone.focused_component(package)[1]!=b'com.xingin.authorization.NotificationAuthorizationTranslucentActivity':
        raise TargetUnavailable
    action=known(tree,package)
    if not action or action[0]!="取消":raise TargetUnavailable
    require_ready(phone,platform);phone.tap(*action[1]);phone.pause(.65);require_ready(phone,platform)
    returned=phone.layout()
    if NOTICE_PRIVATE<=view_words(returned,package):raise TargetUnavailable
    return returned


def leave_idle_douyin_detail(phone,platform,tree):
    """A public video detail's idle comment hint is not an active chat editor."""
    if platform!='douyin':return tree
    visible=nodes(tree,platform);w,h=size(tree)
    editors=[n for n in visible if n.get('class','').endswith('EditText')]
    if len(editors)!=1:return tree
    editor=editors[0]
    if (editor.get('text')!='期待你的评论' or editor.get('focused')!='false'
            or bounds(editor)[1]<.85*h or phone.keyboard_visible() is not False):return tree
    spec=SPECS[platform]
    if phone.focused_component(spec.package)[1]!=b'com.ss.android.ugc.aweme.detail.ui.DetailActivity':return tree
    backs=[n for n in visible if n.get('content-desc')=='返回' and n.get('clickable')=='true'
           and n.get('enabled')!='false' and centre(n)[0]<.2*w and centre(n)[1]<.16*h]
    if len(backs)!=1:return tree
    require_ready(phone,platform);phone.tap(*centre(backs[0]));phone.pause(.65)
    require_ready(phone,platform)
    return phone.layout()


def xhs_chat_back(tree):
    """The native XHS back image occupies the leading cell before the avatar."""
    w,h=size(tree)
    header=[n for n in nodes(tree,"xhs") if n.get("enabled")=="true" and n.get("clickable")=="true"
            and n.get("class","").endswith("ImageView") and centre(n)[1]<.105*h]
    leading=[n for n in header if bounds(n)[0]==0 and .055*w<bounds(n)[2]<.14*w
             and not label(n) and (bounds(n)[3]-bounds(n)[1])<.06*h]
    if len(leading)!=1:return None
    arrow=leading[0]
    avatars=[n for n in header if n is not arrow and
             abs(bounds(n)[0]-bounds(arrow)[2])<.015*w and .11*w<centre(n)[0]<.24*w
             and abs(centre(arrow)[1]-centre(n)[1])<.017*h]
    if len(avatars)!=1:return None
    return centre(arrow)


def douyin_chat_back(tree):
    """An unnamed back image in the leading cell of the active DM header.

    The inbox may still be exposed *behind* the conversation. Never choose
    by proximity to the screen corner or to an unread badge alone.
    """
    from .social_private_native import cls, rid, DOUYIN_CHAT_HEADERS
    w,h=size(tree)
    visible=nodes(tree,"douyin")
    lists=[n for n in visible if cls(n)=="RecyclerView" and rid(n) in DOUYIN_CHAT_HEADERS]
    if len(lists)!=1:return None
    key=DOUYIN_CHAT_HEADERS[rid(lists[0])]
    titles=[n for n in visible if cls(n)=="TextView" and rid(n)==key and label(n)
            and centre(n)[1]<.15*h and .12*w<centre(n)[0]<.85*w]
    if len(titles)!=1:return None
    title=titles[0]
    try:
        if chat_view(tree,label(title),DOUYIN) is None:return None
    except TargetUnavailable:return None
    parents={child:node for node in tree.iter() for child in node}
    header=parents.get(title)
    while header is not None and header.get("package")==DOUYIN.package:
        box=bounds(header)
        if len(box)!=4:return None
        left,top,right,bottom=box
        if left==0 and right>=.85*w:break
        header=parents.get(header)
    else:return None
    if not (0<=top<bottom<.18*h and bottom-top<.1*h and len(header)>=2):return None
    first,second=header[:2]
    if title not in second.iter("node") or len(bounds(first))!=4:return None
    if not (bounds(first)[0]==0 and 0<bounds(first)[2]<=.20*w):return None
    def enabled(n):
        return (n.get("package")==DOUYIN.package and n.get("enabled")=="true"
                and n.get("visible-to-user")!="false" and len(bounds(n))==4)
    icons=[n for n in first.iter("node") if n.get("clickable")=="true"]
    if len(icons)!=1:return None
    icon=icons[0]
    # Accessibility can change the icon role on mouse hover.
    if not enabled(icon) or cls(icon) not in ("ImageView","Button") or label(icon):return None
    l,t,r,b=bounds(icon)
    if not (l==0 and .05*w<r<=bounds(first)[2] and top<=t<centre(title)[1]<b<=bottom):return None
    # The neighboring avatar must have a separate, non-overlapping cell.
    avatars=[n for n in second.iter("node") if enabled(n) and cls(n)=="ImageView"
             and .04*w<bounds(n)[2]-bounds(n)[0]<.16*w and bounds(n)[0]>=r
             and bounds(n)[2]<=bounds(title)[0] and bounds(n)[1]<centre(title)[1]<bounds(n)[3]]
    if len(avatars)==1:return centre(icon)


def leave_chat(phone,platform,tree):
    if platform=="xhs":
        from ..device.hid_control import controller
        back=xhs_chat_back(tree) if controller(phone) is not None else None
        if back:
            activity=phone.focused_component(SPECS[platform].package)[1]
            if isinstance(activity,bytes):activity=activity.decode("ascii","replace")
            if activity.endswith(".ChatActivity"):
                phone.tap(*back)
                return
    if platform=='douyin' and getattr(phone,'hid',None) is not None:
        if getattr(phone,"cast_only",False) is True:
            point=douyin_chat_back(tree)
            if point:
                phone.tap(*point)
                return
        w,h=size(tree)
        back=[n for n in nodes(tree,platform) if n.get('class','').endswith('Button') and
              n.get('clickable')=='true' and n.get('enabled')!='false' and
              centre(n)[0]<.15*w and centre(n)[1]<.15*h and
              re.fullmatch(r'返回(?:未读[0-9]+条消息)?',label(n))]
        if len(back)==1:
            phone.tap(*centre(back[0]))
            return
    phone.key('BACK')


def _read_inbox_tab(phone,platform):
    """The first cast hierarchy during a tab transition may be empty."""
    from ..device.android import LayoutUnavailable
    require_ready(phone,platform)
    try:return phone.layout()
    except LayoutUnavailable:
        if getattr(phone,"cast_only",False) is not True:raise
        # Renew only the observation. No second tap, alternate account or draft.
        require_ready(phone,platform)
        phone.renew_window(SPECS[platform].package)
        phone._social_snapshot_fast=False
        return phone.layout()


def own_inbox(phone,platform,recipient=None,*,owned_drafts=None,sent_receipts=None):
    """Verify actual current account, then enter messages from the native tabs.

    If already in the selected chat, leave only an empty editor, an exact
    program-owned draft, or an empty native hint anchored to a durable receipt. Unknown
    foreground state is not a reason to relaunch or dismiss blindly.
    """
    spec=SPECS[platform];open_app(phone,platform);t=dismiss_private_notice(phone,platform,phone.layout())
    t=leave_idle_douyin_detail(phone,platform,t)
    if owned_drafts:t=close_owned_keyboard(phone,platform,t,owned_drafts)
    recipients=[recipient] if isinstance(recipient,str) else list(dict.fromkeys(recipient or ()))
    if recipients:
        candidates=[]
        for name in recipients:
            try:view=chat_view(t,name,spec)
            except TargetUnavailable:view=None
            if view:candidates.append((name,view))
        if len(candidates)>1:raise TargetUnavailable
        matched,view=candidates[0] if candidates else (None,None)
        if view is None and any(n.get('class','').endswith('EditText') and bounds(n)[1]>.36*size(t)[1] for n in nodes(t,platform)):
            # Douyin leaves bottom tabs behind its foreground chat. Never
            # navigate through stale tabs of an unauthorized conversation.
            raise TargetUnavailable
        if view:
            if editor_busy(view[1],spec):
                exact=(owned_drafts or {}).get(matched)
                receipt=(sent_receipts or {}).get(matched)
                def sent_hint(tree):
                    if not receipt:return False
                    from ..social_media_reply import signature,receipt_index
                    rows,editor=observed_rows(tree,matched,spec);visible=signature(rows)
                    # Only leave an empty focused editor after matching the
                    # source and exact receipt; incoming follow-up may already
                    # be on the screen and does not invalidate the old send.
                    return (receipt_index(visible,receipt[1],receipt[0]) is not None
                            and (focused_placeholder(editor,spec) or not editor_busy(editor,spec)))
                owned=bool(exact and view[1].get('text')==exact)
                if not owned and not sent_hint(t):raise TargetUnavailable
                keyboard=phone.keyboard_visible()
                if keyboard is None:raise TargetUnavailable
                if keyboard:
                    phone.guard_call(force=True);phone.key('BACK');phone.pause(.65);require_ready(phone,platform);t=phone.layout()
                    view=chat_view(t,matched,spec)
                    if (view is None or phone.keyboard_visible() is not False or
                        (view[1].get('text')!=exact if owned else not sent_hint(t))):raise TargetUnavailable
            leave_chat(phone,platform,t);phone.pause(.6);require_ready(phone,platform);t=dismiss_private_notice(phone,platform,phone.layout())
    try:own_id=account_id(t,platform,own=True)
    except TargetUnavailable:
        phone.tap(*nav(t,platform,'我'));phone.pause(.7);t=_read_inbox_tab(phone,platform);own_id=account_id(t,platform,own=True)
    phone.tap(*nav(t,platform,'消息'));phone.pause(.7);t=_read_inbox_tab(phone,platform)
    # Native reader verifies the inbox root; optional row may be absent.
    if recipients:inbox_rows(t,recipients,spec)
    return own_id,t


@dataclass(frozen=True)
class ContactProof:
    platform:str
    account:str
    contact:str
    name:str
    component:tuple

    def resolver(self,phone,tree):
        """Proof acquired from native profile this run, under the device lease.

        Current chat header/composer plus activity are revalidated here;
        the separate reply engine also verifies exact latest row snapshot.
        """
        spec=SPECS[self.platform]
        try:
            # During keyboard display the list may be compressed, but the
            # unique header and composer remain necessary.
            w,h=size(tree); visible=nodes(tree,self.platform)
            unique(n for n in visible if n.get('class','').endswith('TextView') and label(n)==self.name and centre(n)[1]<.15*h and .12*w<centre(n)[0]<.85*w)
            unique(n for n in visible if n.get('class','').endswith('EditText') and bounds(n)[1]>.20*h)
            if phone.focused_component(spec.package)!=self.component:return None
            return self.account,self.contact
        except TargetUnavailable:return None


def recover_pending_profile(phone,item,tree):
    """Return from this pending user's verified profile or its native cover only."""
    platform=item.platform
    if platform!="douyin" or getattr(phone,"hid",None) is None:return tree
    package=SPECS[platform].package
    w,h=size(tree)
    activity=phone.focused_component(package)[1]
    if isinstance(activity,bytes):activity=activity.decode("ascii","replace")
    if activity.endswith(".ProfileCoverPreviewActivity"):
        close=unique(n for n in nodes(tree,platform) if n.get("resource-id","").endswith("/cancel_btn")
                     and label(n) in {"关闭","返回"} and n.get("clickable")=="true"
                     and n.get("enabled")!="false" and centre(n)[0]<.18*w and centre(n)[1]<.15*h)
        require_ready(phone,platform)
        phone.tap(*centre(close));phone.pause(.95)
        require_ready(phone,platform);tree=phone.layout()
    elif not activity.endswith(("UserProfileActivity","ProfileActivity")):
        return tree
    if account_id(tree,platform,name=item.name)!=item.contact:raise TargetUnavailable
    button=unique(n for n in nodes(tree,platform) if label(n)=="返回" and n.get("clickable")=="true"
                  and n.get("enabled")!="false" and centre(n)[0]<.17*w and centre(n)[1]<.14*h)
    require_ready(phone,platform)
    phone.tap(*centre(button));phone.pause(.85)
    require_ready(phone,platform)
    return phone.layout()


def contact_from_chat(phone,platform,recipient,account,*,expected=None,own_draft=None):
    """Visit only the currently verified chat's native contact profile."""
    spec=SPECS[platform];require_ready(phone,platform);t=phone.layout()
    if own_draft:t=close_owned_keyboard(phone,platform,t,{recipient:own_draft})
    view=chat_view(t,recipient,spec)
    if view is None or editor_busy(view[1],spec) and (own_draft is None or view[1].get('text')!=own_draft):raise TargetUnavailable
    point=profile_entry(t,platform,recipient)
    phone.tap(*point);phone.pause(.65);require_ready(phone,platform);profile=phone.layout()
    contact=account_id(profile,platform,name=recipient)
    # Even a mismatching same-name profile is a known navigable profile;
    # return from it, then fail rather than reading or replying to it.
    # Some HID keyboards expose Escape without Android consumer Back.
    # Prefer the app's named header control on a proven contact profile.
    back=[]
    if platform=='douyin' and getattr(phone,'hid',None) is not None:
        w,h=size(profile)
        back=[n for n in nodes(profile,platform) if label(n)=='返回' and n.get('clickable')=='true'
              and n.get('enabled')!='false' and centre(n)[0]<.17*w and centre(n)[1]<.14*h]
    if len(back)==1:
        x,y=centre(back[0]);l,top,r,b=bounds(back[0])
        phone.tap(x+(r-l)//6,y+(b-top)//8)
    else:phone.key('BACK')
    phone.pause(.65);require_ready(phone,platform);returned=phone.layout()
    if contact==account or expected is not None and contact!=expected:raise TargetUnavailable
    if own_draft:returned=close_owned_keyboard(phone,platform,returned,{recipient:own_draft})
    view=chat_view(returned,recipient,spec)
    if view is None and len(back)==1:
        # The profile cover is directly behind the back control. Only close
        # its own preview and only return from the same verified profile.
        activity=phone.focused_component(spec.package)[1]
        if isinstance(activity,bytes):activity=activity.decode('ascii','replace')
        if activity.endswith('.ProfileCoverPreviewActivity'):
            close=unique(n for n in nodes(returned,platform) if n.get('resource-id','').endswith('/cancel_btn')
                         and label(n) in {'关闭','返回'} and n.get('clickable')=='true'
                         and centre(n)[0]<.18*w and centre(n)[1]<.15*h)
            phone.tap(*centre(close));phone.pause(.9);require_ready(phone,platform)
            profile=phone.layout()
            if account_id(profile,platform,name=recipient)!=contact:raise TargetUnavailable
            button=unique(n for n in nodes(profile,platform) if label(n)=='返回' and n.get('clickable')=='true'
                          and n.get('enabled')!='false' and bounds(n)==bounds(back[0]))
            phone.tap(*centre(button));phone.pause(.8);require_ready(phone,platform)
            returned=phone.layout()
            view=chat_view(returned,recipient,spec)
    if view is None or editor_busy(view[1],spec) and (own_draft is None or view[1].get('text')!=own_draft):raise TargetUnavailable
    return ContactProof(platform,account,contact,recipient,phone.focused_component(spec.package)),returned
