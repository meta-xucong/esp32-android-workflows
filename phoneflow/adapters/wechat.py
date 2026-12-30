"""Open a configured account through the Android launcher or the local chooser."""

from functools import partial
from struct import unpack

from ..device.views import centre, label
from ..device.android import LayoutUnavailable
from ..publishing import TargetUnavailable, unique
from ..runner import Action
from . import wechat_dialog
from .wechat_compose import attachment_type, compose, require_recipient
from .wechat_dialog import ProfileUnavailable


def main_instance(tree, index):
    choices = sorted(centre(n) for n in tree.iter("node") if label(n) == "微信"
                     and n.get("package") == "com.zte.cn.doubleapp")
    if len(choices) != 2 or index not in (0, 1) or choices[0][0] == choices[1][0]:
        raise ProfileUnavailable
    return choices[index]


def share_picker(phone, target, *, dialog=False):
    """On this build the picker exposes a zero-size root. Use local text locations."""
    from ..device.windows_ocr import locations
    activity = "HalfScreenTransparentActivity" if dialog else "SelectConversationUI"
    png = phone.capture("com.tencent.mm", activity=activity)
    width, height = unpack(">II", png[16:24])

    def read(language):
        return locations(png, (0, 0, 1, 1), min(4, phone.control.remaining()), language)

    labels = read("zh-Hans-CN")
    names = read("en-US") if target.isascii() else labels
    if "_" in target and target.isascii():
        # Whole-screen OCR can erase the underscore. Recrop only plausible
        # name rows; never use the approximation as a selection.
        all_names = list(names)
        for region in ((.12,.14,.58,.80),(.12,.20,.58,.70)):
            all_names.extend(locations(png,region,min(4,phone.control.remaining()),"en-US"))
        points=[]
        for name,(x,y) in all_names:
            if name not in {target,target.replace("_"," "),target.replace("_","")} or not (
                    0<x<width*.75 and .10*height<y<.95*height):
                continue
            if any(abs(y-q[1])<height*.012 for q in points):
                continue
            top=max(0,y/height-.028)
            for exact,pt in locations(png,(.10,top,.60,min(.053,1-top)),
                                      min(4,phone.control.remaining()),"en-US"):
                if exact==target and abs(pt[1]-y)<height*.022:
                    points.append(pt)
        names=[(name,point) for name,point in names if name!=target]+[(target,pt) for pt in points]
    return share_point(target, width, height, labels, names, dialog)


def share_point(target, width, height, labels, names, dialog):
    if not dialog:
        unique(p for s, p in labels if s == "选择一个聊天" and p[1] < height * .15)
        # Newer WeChat shows the same contact in a horizontal recent-forward
        # strip and again in the vertical recent-chat list. Use the explicitly
        # labelled list, and still reject multiple identical rows there.
        recent=[p for s,p in labels if s=="最近聊天" and p[0]<width*.3 and .16*height<p[1]<.60*height]
        if len(recent)>1:raise TargetUnavailable
        top=recent[0][1] if recent else .16*height
        return unique(p for s, p in names if s == target and top < p[1] < .94 * height
                      and p[0] < width * .75 and (not recent or p[0]>width*.15))
    _, top = unique(p for s, p in labels if s in {"发送给：", "发送给:"} and p[0] < width * .5)
    send = unique(p for s, p in labels if s == "发送" and p[0] > width * .5 and p[1] > top)
    unique(p for s, p in names if s == target and top < p[1] < min(send[1], top + height * .13))
    return send


def outgoing_turn_confirmed(context,rows,text):
    """Exact prior customer turn + adjacent outgoing reply, uniquely visible."""
    from .wechat_context_visual import text_anchor
    def norm(row):
        a=text_anchor(row)
        return (a[0],a[1].replace("\r","").replace("\n","")) if a else None
    prior=context.get("messages",[]) if isinstance(context,dict) else []
    if not prior or prior[-1].get("speaker")!="customer":return False
    i=len(prior)-1
    while i>0 and prior[i-1].get("speaker")=="customer":i-=1
    if i and prior[i-1].get("speaker")=="operator" and norm(prior[i-1]) is not None:i-=1
    expected=[norm(row) for row in prior[i:]]+[norm({"speaker":"operator","text":text})]
    if None in expected or len(expected)<2:return False
    actual=[norm(row) for row in rows]
    return sum(actual[j:j+len(expected)]==expected for j in range(len(actual)-len(expected)+1))==1


def restore_sent_dialog(phone, target, *, go_home=True, expected_user=None, on_receipt=None,receipt_context=None,receipt_text=None):
    """Only dismiss the verified post-send success dialog; never send again.

    Recovery is best effort and independent of the already-submitted result.
    If WeChat opens the exact recipient chat, leave it once for the message list.
    """
    from ..device.windows_ocr import locations,pixels
    from .wechat_context_visual import title_matches,CHAT_ACTIVITIES,embedded_composer
    from .wechat_inbox_visual import button
    pkg="com.tencent.mm"
    def focus():
        user,activity=phone.focused_component(pkg)
        if expected_user is not None and user!=expected_user:raise LayoutUnavailable
        return activity
    def words(png,region,lang="zh-Hans-CN"):
        return locations(png,region,min(4,phone.control.remaining()),lang)
    def confirm_visible(png):
        if on_receipt is None or receipt_context is None or not receipt_text:return
        from .wechat_context_visual import extract
        w,h,buf=pixels(png,min(4,phone.control.remaining()))
        rows,missed=extract(w,h,words(png,(.10,.10,.80,.845)),buf)
        if not missed and outgoing_turn_confirmed(receipt_context,rows,receipt_text):on_receipt()
    activity=focus()
    if activity.endswith(b"SendAppMessageWrapperUI"):
        png=phone.capture(pkg,activity="SendAppMessageWrapperUI")
        labels=words(png,(0,.35,1,.4));stay=[p for t,p in labels if t=="留在微信"]
        if not any(t=="已发送" for t,_ in labels) or len(stay)!=1:return False
        if on_receipt is not None:on_receipt()
        phone.require_focus(pkg,activity="SendAppMessageWrapperUI")
        phone.tap(*stay[0]);phone.pause(.65)
        activity=focus()
    if activity in CHAT_ACTIVITIES and go_home:
        activity_name=activity.decode("ascii")
        png=phone.capture(pkg,activity=activity_name)
        if not (title_matches(words(png,(.27,.039,.46,.052),"en-US"),target) or title_matches(words(png,(.12,.02,.76,.105)),target)):
            return False
        confirm_visible(png)
        if phone.keyboard_visible() is True:return False
        phone.require_focus(pkg,activity=activity_name);phone.key("BACK");phone.pause(.5)
        activity=focus()
    if activity.endswith(b"LauncherUI"):
        png=phone.capture(pkg,activity="LauncherUI")
        w,h,buf=pixels(png,min(4,phone.control.remaining()))
        footer=words(png,(0,.89,1,.11))
        try:button(footer,w,h,lambda region:words(png,region))
        except LayoutUnavailable:
            if not go_home or not embedded_composer(footer,w,h,buf):return False
            if not (title_matches(words(png,(.27,.039,.46,.052),"en-US"),target) or title_matches(words(png,(.12,.02,.76,.105)),target)):return False
            confirm_visible(png)
            if phone.keyboard_visible() is not False:return False
            phone.require_focus(pkg,activity="LauncherUI");phone.key("BACK");phone.pause(.5)
            png=phone.capture(pkg,activity="LauncherUI")
            w,h,_=pixels(png,min(4,phone.control.remaining()))
            button(words(png,(0,.89,1,.11)),w,h)
        return True
    return not go_home and activity in CHAT_ACTIVITIES


def expected_android_user(settings):
    # Primary Android profile is known. A non-primary instance may be
    # reused only with an explicitly configured Android user identity.
    configured=settings.get("android_user_id")
    if type(configured) is int and configured>=0:return str(configured).encode("ascii")
    if settings.get("profile","main")=="main" and settings.get("share_chooser_index",0)==0:return b"0"
    return None


def registry(phone, settings, inbox_device=None):
    def foreground_account():
        try:
            focused=phone.focused_component("com.tencent.mm")
        except LayoutUnavailable:return False
        expected=expected_android_user(settings)
        return bool(expected is not None and isinstance(focused,tuple) and len(focused)==2 and focused[0]==expected and isinstance(focused[1],bytes) and focused[1].startswith(b"com.tencent.mm."))
    def chooser_visible():
        try:phone.require_focus("com.zte.cn.doubleapp");return True
        except LayoutUnavailable:return False
    def choose_instance(*,share=False):
        if not chooser_visible():
            if not foreground_account():raise ProfileUnavailable
            return
        if settings.get("share_chooser_index") in (0,1):
            phone.tap(*main_instance(phone.layout(),settings["share_chooser_index"]))
        elif not share and settings.get("chooser_tap"):
            phone.tap(*settings["chooser_tap"])
        else:raise ProfileUnavailable
        phone.pause(.45)
        phone.require_focus("com.tencent.mm")
        if expected_android_user(settings) is not None and not foreground_account():raise ProfileUnavailable
    def open_wechat(ctx, *, account):
        if account != settings.get("profile", "main"):
            raise ProfileUnavailable
        fixed = settings.get("chooser") == "fixed"
        # The caller verifies the current page independently. Never launch
        # another instance merely because the current page is not a chat.
        if foreground_account():return {"status":"submitted"}
        if not (fixed and chooser_visible()):
            phone.start("-n", settings.get("component", "com.tencent.mm/.ui.LauncherUI"))
            if fixed:phone.pause(settings.get("chooser_wait_s", 0.8))
        if fixed:choose_instance()
        return {"status": "submitted"}

    def share(target, *payload, receipt_required=False,receipt_context=None,receipt_text=None):
        phone.start("-a", "android.intent.action.SEND", *payload, "-n", "com.tencent.mm/.ui.tools.ShareImgUI")
        if settings.get("chooser") == "fixed":
            phone.pause(settings.get("chooser_wait_s", 0.8))
            choose_instance(share=True)
        phone.pause(1.2)
        phone.tap(*share_picker(phone, target))
        phone.pause(0.95)
        send_button = share_picker(phone, target, dialog=True)
        instance=phone.focused_component("com.tencent.mm")
        if not isinstance(instance,tuple) or len(instance)!=2:raise TargetUnavailable
        expected=expected_android_user(settings)
        if expected is not None and instance[0]!=expected:raise TargetUnavailable
        def submit():
            # The dispatch permit is claimed immediately before this callback.
            # Recheck the *live* account, target and exact confirmation control,
            # never use a coordinate left over from a user or page transition.
            phone.guard_call(force=True)
            if phone.focused_component("com.tencent.mm")!=instance or phone.keyboard_visible() is True:raise TargetUnavailable
            if share_picker(phone,target,dialog=True)!=send_button:raise TargetUnavailable
            phone.guard_call(force=True)
            if phone.focused_component("com.tencent.mm")!=instance:raise TargetUnavailable
            phone.tap(*send_button)
            confirmed=False
            def receipt():
                nonlocal confirmed
                confirmed=True
            # A verified success receipt is independent of optional UI cleanup.
            # Unknown result is never a reason to tap Send again.
            for attempt in range(2 if receipt_required else 1):
                try:
                    phone.pause(.65 if attempt==0 else 1.0)
                    restore_sent_dialog(phone,target,expected_user=instance[0],on_receipt=receipt,receipt_context=receipt_context,receipt_text=receipt_text)
                except Exception:
                    pass
                if confirmed:break
            if receipt_required and not confirmed:
                # The receiver and draft were verified, but delivery wasn't.
                # Runner records unknown because the actual dispatch was claimed.
                raise TargetUnavailable
        return submit

    def prepare_send(ctx, *, account, target, text, receipt_required=False,receipt_context=None,customer_scope=False):
        if customer_scope:
            from .wechat_inbox import service_scope
            if not inbox_device or account!=settings.get("profile","main") or target not in service_scope(ctx.output_dir.parent.parent,inbox_device,account,settings):
                raise TargetUnavailable
        else:require_recipient(settings, account, target)
        if not text.strip():
            raise TargetUnavailable
        from ..device.hid_control import controller
        if controller(phone) is not None:
            from . import wechat_hid
            return wechat_hid.prepare_send(source,ctx,account,target,text,current=receipt_context is not None)
        return share(target, "-t", "text/plain", "--es", "android.intent.extra.TEXT", text,receipt_required=receipt_required,receipt_context=receipt_context,receipt_text=text)

    def attachment(image, /, ctx, *, account, target, uri, mime):
        require_recipient(settings, account, target)
        resolved = attachment_type(phone, uri, mime, image=image)
        from ..device.hid_control import controller
        if controller(phone) is not None:
            from . import wechat_hid
            return wechat_hid.attachment(source,ctx,account,target,uri,resolved,image=image)
        return share(target, "-t", resolved, "--eu", "android.intent.extra.STREAM", uri,
                     "--grant-read-uri-permission")

    source = wechat_dialog.Handset(phone, open_wechat, settings)
    from . import wechat_inbox
    return {**wechat_dialog.registry(source),
            **({"wechat.inbox_scan": wechat_inbox.action(phone, open_wechat, settings, inbox_device),
                "wechat.inbox_context": wechat_inbox.context_action(phone, open_wechat, settings, inbox_device),
                "wechat.inbox_send": wechat_inbox.send_action(phone, open_wechat, settings, inbox_device, partial(prepare_send,receipt_required=True))}
               if inbox_device else {}),
            "wechat.open": Action(open_wechat, device=True, retry_safe=False),
            "wechat.draft": Action(partial(compose, source, settings, False),
                                   device=True, publish=True, draft=True),
            "wechat.send_draft": Action(partial(compose, source, settings, True),
                                        device=True, publish=True),
            "wechat.share_image": Action(partial(attachment, True), device=True, publish=True),
            "wechat.share_file": Action(partial(attachment, False), device=True, publish=True),
            "wechat.send": Action(prepare_send, device=True, publish=True)}
