"""WeChat's own composer and attachment picker for enrolled physical keyboards.

The routing layer retains its existing account, recipient and submit grants.
All irreversible gestures remain in the callback returned to the publisher.
"""
import re

from ..device.android import LayoutUnavailable
from ..device.hid_control import controller, IME
from ..device.hid_profile import encode_text
from ..device.text_input import DraftInUse, prepare_text
from ..device.views import bounds, centre, label, size
from ..publishing import TargetUnavailable, unique
from .wechat_dialog import locate
from .wechat_views import Candidate, PACKAGE, chat_name, editor, visible
from .wechat_compose import AttachmentUnavailable


def _instance(phone, settings, *, chat=True):
    from .wechat import expected_android_user
    from .wechat_context_visual import CHAT_ACTIVITIES
    phone.require_focus(PACKAGE)
    user, activity = phone.focused_component(PACKAGE)
    if user != expected_android_user(settings):
        raise TargetUnavailable
    if chat and activity not in CHAT_ACTIVITIES | {b"com.tencent.mm.ui.LauncherUI", b".ui.LauncherUI"}:
        raise TargetUnavailable
    return user, activity


def _open(source, ctx, account, target, current):
    phone, settings = source.phone, source.settings
    if current:
        # An inbox read already proved this exact conversation and latest turn.
        candidate = Candidate("contact", target)
    else:
        kind = "contact" if settings.get("search_mode") == "windows_ocr" else "any"
        _, candidate, state = locate(source,ctx,account,target,kind)
        if state != "unique" or candidate is None:
            raise TargetUnavailable
        source.open(candidate)
        phone.pause(.65)
    return candidate, _instance(phone,settings)


def _native(tree, candidate, expected=None):
    chat_name(tree,candidate)
    w,h = size(tree)
    fields = [n for n in visible(tree) if editor(n) and centre(n)[1] > h*.35]
    field = unique(fields)
    if field.get("password") == "true" or field.get("enabled") != "true":
        raise TargetUnavailable
    if expected is None:
        if field.get("text","") or any(label(n)=="发送" and centre(n)[0]>w*.72 and
                abs(centre(n)[1]-centre(field)[1])<h*.05 for n in visible(tree)):
            raise DraftInUse
        return centre(field)
    if field.get("text") != expected or field.get("showing-hint-text") == "true":
        raise TargetUnavailable
    _, top, right, bottom = bounds(field)
    return unique(centre(n) for n in visible(tree) if label(n)=="发送" and not editor(n)
                  and n.get("enabled")=="true" and centre(n)[0]>max(right,w*.65)
                  and top<=centre(n)[1]<=bottom)


def _visual(phone,candidate,expected=None):
    """Only for builds exposing no usable native hierarchy at all."""
    from ..device.windows_ocr import locations,pixels
    from .wechat_context_visual import title_matches, editor_empty_pixels
    png=phone.capture(PACKAGE)
    timeout=min(4,phone.control.remaining())
    w,h,buf=pixels(png,timeout)
    if w>=h or candidate.kind!="contact":
        raise TargetUnavailable
    def read(region,lang="zh-Hans-CN"):
        return locations(png,region,min(4,phone.control.remaining()),lang)
    if not (title_matches(read((.12,.02,.76,.105)),candidate.name) or
            candidate.name.isascii() and title_matches(read((.27,.039,.46,.052),"en-US"),candidate.name)):
        raise TargetUnavailable
    top=phone.ime_top() if phone.keyboard_visible() is True else h
    if not top or not h*.35<top<=h:
        raise TargetUnavailable
    region=(.12,top/h-.065,.87,.061)
    rows=read(region)
    if expected is None:
        if any(s.strip() for s,_ in rows) or not editor_empty_pixels(w,h,buf,top,physical=True):
            raise DraftInUse
        return round(w*.42),round(top-h*.035)
    # Refuse truncated, ambiguous or reformatted OCR. Never guess a Send point.
    values=[s for s,(x,y) in rows if x < w*.78 and s]
    if values != [expected]:
        raise TargetUnavailable
    return unique(pt for s,pt in rows if s=="发送" and pt[0]>w*.8)


def prepare_send(source, ctx, account, target, text, *, current=False):
    phone, settings = source.phone, source.settings
    hid=controller(phone)
    if hid is None:
        raise TargetUnavailable
    write=prepare_text(phone,PACKAGE,text,focused=True)
    candidate,instance=_open(source,ctx,account,target,current)
    tree=phone.layout()
    visual=next(visible(tree),None) is None
    if visual:
        if (settings.get("search_mode")!="windows_ocr" or hid.link.get("keyboard")!="phoneflow"
                or (not phone.state()["decoder"] if getattr(phone,"cast_only",False) is True else
                    phone.shell("settings","get","secure","default_input_method").strip()!=IME.encode())):
            raise TargetUnavailable
        point=_visual(phone,candidate)
    else:
        point=_native(tree,candidate)
    phone.tap(*point)
    phone.pause(.35)
    if visual:
        # A zero-area editor needs the visual proof above and the same account.
        if _instance(phone,settings)!=instance:
            raise TargetUnavailable
        hid.run(encode_text(text,"phoneflow"))
    else:
        write()
    phone.pause(.45)

    def submit():
        if _instance(phone,settings)!=instance:
            raise TargetUnavailable
        pt=_visual(phone,candidate,text) if visual else _native(phone.layout(),candidate,text)
        phone.tap(*pt)
    return submit


def _metadata(phone,uri):
    # Filename alone is not an identity. Bind the exact MediaStore row to
    # the only matching file on that volume before entering the picker.
    if not isinstance(uri,str) or not re.fullmatch(
            r"content://media/(?:external|external_primary)/(?:file|images/media|downloads)/[1-9]\d*",uri):
        raise AttachmentUnavailable
    projection="_id:mime_type:_size:_display_name"
    def query(path,*where):
        raw=phone.shell("content","query","--uri",path,"--projection",projection,*where)
        rows=raw.decode("utf8","replace").strip().splitlines()
        if len(rows)!=1:
            raise AttachmentUnavailable
        m=re.fullmatch(r"Row: \d+ _id=(\d+), mime_type=([^,]+), _size=([1-9]\d*), _display_name=([\w .()_-]{1,160})",rows[0])
        if not m or m[4].strip()!=m[4]:
            raise AttachmentUnavailable
        return m.groups()
    row=query(uri)
    collection="/".join(uri.split("/")[:4])+"/file"
    if row[0]!=uri.rsplit("/",1)[1] or query(collection,"--where","_display_name = '"+row[3]+"'")!=row:
        raise AttachmentUnavailable
    return row


def attachment(source,ctx,account,target,uri,mime,*,image):
    """Address a unique visible local file. Never assume gallery order."""
    phone,settings=source.phone,source.settings
    row=_metadata(phone,uri)
    if row[1]!=mime:
        raise AttachmentUnavailable
    candidate,_=_open(source,ctx,account,target,False)
    tree=phone.layout()
    _native(tree,candidate)
    w,h=size(tree)
    plus=unique(centre(n) for n in visible(tree) if label(n) in {"更多功能按钮，已折叠","更多功能","更多功能按钮","加号"}
                and centre(n)[0]>w*.70 and centre(n)[1]>h*.68)
    phone.tap(*plus)
    phone.pause(.5)
    panel=phone.layout()
    chat_name(panel,candidate)
    option="相册" if image else "文件"
    phone.tap(*unique(centre(n) for n in visible(panel) if label(n)==option and centre(n)[1]>h*.48))
    phone.pause(.6)
    picker=_instance(phone,settings,chat=False)
    def locate_file():
        if _instance(phone,settings,chat=False)!=picker:
            raise AttachmentUnavailable
        nodes=list(visible(phone.layout()))
        if not any(label(n) in ({"图片和视频","图片和视频(原图)","最近项目","相册","所有图片"}
                              if image else {"选择文件","手机文件","手机存储","文件"}) and centre(n)[1]<h*.22 for n in nodes):
            raise AttachmentUnavailable
        if any(n.get("checked")=="true" or n.get("selected")=="true" and label(n)==row[3]
               or re.fullmatch(r"发送[（(][1-9]\d*[)）]",label(n)) for n in nodes):
            raise AttachmentUnavailable
        return unique(centre(n) for n in nodes if label(n)==row[3] and n.get("enabled")=="true"
                      and not editor(n) and centre(n)[1]>h*.10)
    locate_file()
    def submit():
        if _metadata(phone,uri)!=row:
            raise AttachmentUnavailable
        phone.tap(*locate_file())
        phone.pause(.45)
        _instance(phone,settings,chat=False)
        selected=list(visible(phone.layout()))
        if not any(label(n)==row[3] for n in selected):
            raise AttachmentUnavailable
        checks=[n for n in selected if n.get("checked")=="true"]
        if len(checks)!=1 or not any(label(n)==row[3] and abs(centre(n)[1]-centre(checks[0])[1])<h*.035 for n in selected):
            raise AttachmentUnavailable
        point=unique(centre(n) for n in selected if n.get("enabled")=="true"
                     and label(n) in {"发送(1)","发送（1）"} and centre(n)[0]>w*.6)
        phone.tap(*point)
    return submit
