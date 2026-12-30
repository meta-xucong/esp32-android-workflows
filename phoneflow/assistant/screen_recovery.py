"""Bounded exception-only visual recovery. Never owns a business dispatch."""
import base64
from contextlib import nullcontext
import time
from ..device.android import LayoutUnavailable
from ..device.commands import BudgetExpired,StopRequested,UserActionRequired,DeviceOffline,HidUncertain,CommandTimeout
from ..device.views import bounds,label
from ..publishing import TargetUnavailable
from ..adapters.forward import option
from . import model

PACKAGES={"wechat":"com.tencent.mm","douyin":"com.ss.android.ugc.aweme","xhs":"com.xingin.xhs"}
LATER={"稍后再说","以后再说","暂不更新","暂不升级","下次再说","暂不","Not now","Later"}
UPGRADE={"免流量升级","立即安装","稍后再说"}
NOTICE={"允许通知","打开推送通知","及时收到你更多感兴趣的内容","取消","确认"}
NOTICE_PRIVATE={"允许通知","打开推送通知","及时收到你的私信消息","取消","确认"}
INTERRUPT=(StopRequested,BudgetExpired,UserActionRequired,DeviceOffline,HidUncertain)
PUBLIC_READS={"douyin.browse","douyin.read_feed","douyin.search","douyin.comments",
              "douyin.review","douyin.interests","douyin.author","douyin.creator",
              "douyin.feed","douyin.read_list","xhs.feed","xhs.read_list",
              "xhs.search","xhs.comments","xhs.review","xhs.author"}
PUBLIC_PREPARATIONS={"douyin.prepare_comment","douyin.prepare_reply","douyin.comment","douyin.reply",
                     "douyin.like","douyin.favorite","xhs.comment","xhs.reply","xhs.like"}


def view_words(tree,package):
    if tree is None:return set()
    return {label(n) for n in tree.iter("node") if n.get("package")==package and len(bounds(n))==4 and label(n)}


def candidates(tree,package):
    words=view_words(tree,package)
    possible=LATER&words
    # Generic cancel/close may discard an edit. Offer only when a visible
    # optional update/notification dialog is indicated, not in a chat composer.
    if any(v in w for w in words for v in ("升级提示","版本更新","发现新版本","允许通知")):
        possible=possible|({"取消","关闭"}&words)
    result={}
    for word in sorted(possible):
        try:result[word]=option(tree,package,word)
        except TargetUnavailable:pass
    return result


def back_allowed(tree,package):
    if tree is None:return False
    words=view_words(tree,package)
    protected=("\u652f\u4ed8","\u8f6c\u8d26","\u5bc6\u7801","\u9a8c\u8bc1\u7801","\u786e\u8ba4","\u53d1\u9001","\u63d0\u4ea4","\u5220\u9664","\u767b\u5f55","\u6388\u6743")
    if not words or any(v in word for word in words for v in protected):return False
    return not any(n.get("package")==package and n.get("class","").endswith("EditText")
                   and len(bounds(n))==4 for n in tree.iter("node"))


def known(tree,package):
    if package!=PACKAGES["xhs"]:return None
    words=view_words(tree,package)
    for expected,choice in ((UPGRADE,"稍后再说"),(NOTICE,"取消"),(NOTICE_PRIVATE,"取消")):
        if expected<=words:
            try:return choice,option(tree,package,choice)
            except TargetUnavailable:pass
    return None


def image_url(phone,package,*,cap=80000):
    from ..device.windows_ocr import recovery_jpeg
    raw=phone.capture(package)
    # Exception-only model transfer must not disclose a window that became
    # foreground after the initial metadata check.
    from ..device.human_priority import State
    if isinstance(getattr(phone,"owner_state",None),State):
        phone.owner_state.guard(getattr(phone,"owner_stamp",None))
        phone.require_focus(package)
    jpeg=recovery_jpeg(raw,min(5,phone.control.remaining()),cap=cap)
    return "data:image/jpeg;base64,"+base64.b64encode(jpeg).decode("ascii")


def optional_private_dialog(tree,package):
    """Only a positively scoped native optional modal, never the conversation list."""
    if tree is None:return None
    roots=[]
    root_ids={"parentPanel","alert_dialog","dialog_root","dialog_container","popup_root"}
    for node in tree.iter("node"):
        if node.get("package")!=package:continue
        cls=node.get("class","");rid=node.get("resource-id","").rsplit("/",1)[-1]
        if not (cls.endswith(("Dialog","PopupWindow")) or rid in root_ids):continue
        rect=bounds(node)
        if len(rect)!=4 or rect[0]>=rect[2] or rect[1]>=rect[3]:continue
        words=view_words(node,package)
        if not words or not candidates(node,package):continue
        # A dialog is not by itself permission to expose another chat or
        # payment/login content. Only an optional interruption with visible
        # navigation controls is a suitable scoped recovery observation.
        if not any(marker in w for w in words for marker in ("升级提示","发现新版本","版本更新","更新版本","立即更新","免流量升级","系统更新","应用更新","开启通知","允许通知","通知设置","网络异常","连接失败","加载失败","软件更新","Update available","Enable notifications")):continue
        if any(marker in w for w in words for marker in ("支付","转账","银行卡","密码","验证码","登录","授权","发送","提交","删除","好友请求","未读消息","新消息","发来消息","语音消息")):continue
        if any(n.get("class","").endswith("EditText") and len(bounds(n))==4 for n in node.iter("node")):continue
        roots.append((rect,node))
    # Nested wrappers may describe the same dialog; retain the innermost
    # bounded subtree only. Two genuinely different candidates are ambiguous.
    inner=[pair for pair in roots if not any(pair[1] is not other[1] and any(n is other[1] for n in pair[1].iter("node")) for other in roots)]
    return inner[0][1] if len(inner)==1 else None


def dialog_fingerprint(dialog,package):
    return None if dialog is None else (bounds(dialog),frozenset(view_words(dialog,package)),tuple(candidates(dialog,package).items()))


def private_dialog_image(phone,package,tree,read_tree,verify):
    """In-memory local crop of the verified modal only; no surrounding chat rows."""
    from ..device.windows_ocr import pixels,region_jpeg
    found=optional_private_dialog(tree,package)
    previous=dialog_fingerprint(found,package)
    if previous is None:return None
    verify();fresh=optional_private_dialog(read_tree(),package)
    if dialog_fingerprint(fresh,package)!=previous:return None
    png=phone.capture(package)
    verify()
    if dialog_fingerprint(optional_private_dialog(read_tree(),package),package)!=previous:return None
    w,h,data=pixels(png,min(4,phone.control.remaining()))
    l,t,r,b=previous[0]
    # Refuse full-screen wrappers, overlapping root backgrounds or clipped
    # dialogs rather than accidentally sending an authorized app's inbox.
    if not (0<l<r<w and 0<t<b<h and .10*w<=r-l<=.96*w and .05*h<=b-t<=.85*h):return None
    jpeg=region_jpeg(w,h,data,(l,t,r,b),min(5,phone.control.remaining()),22000)
    if not isinstance(jpeg,bytes) or not jpeg.startswith(b"\xff\xd8") or len(jpeg)>22000:return None
    return "data:image/jpeg;base64,"+base64.b64encode(jpeg).decode("ascii")


class ScreenRecovery:
    def __init__(self,phone,work,*,provider=None,capture=image_url,foreground=None,agent=False,private_dialog=False,guard=lambda:None):
        self.phone,self.work,self.provider,self.capture=phone,work,provider,capture
        self.foreground=foreground
        self.agent=agent
        self.private_dialog=private_dialog
        self.guard=guard
        if private_dialog and not agent:raise ValueError("private dialog scope requires agent recovery")
        self.attempted=set()
        self.limit=2

    def _tree(self):
        try:return self.phone.layout(timeout=6)
        except (LayoutUnavailable,CommandTimeout):return None

    def _yielding(self,provider):
        p=self.phone
        class Yield:
            def complete(_,message,until):
                self.guard()
                p.control.metrics["screen_ai_requests"]+=1
                if self.foreground:self.foreground.release()
                try:return provider.complete(message,until)
                finally:
                    if self.foreground:self.foreground.acquire(p.control)
                    self.guard()
        return Yield()

    def _physical_visual(self,action,*,position=None):
        from . import visual_interruptions as vision
        from ..adapters.hid_navigation import RELOCATE
        if action not in PUBLIC_READS|PUBLIC_PREPARATIONS or self.phone.control.remaining()<12:return False
        self.attempted.add(action)
        p=self.phone
        provider=self.provider or vision.configured(self.work,p.control.stop)
        toolbar=RELOCATE.get()==("request",action)
        result=vision.review(lambda:nullcontext(p),action.split(".")[0],self._yielding(provider),
            operation=action,trigger=position or ("target_unavailable" if toolbar else "unexpected_view"),stop=p.control.stop,
            deadline=time.monotonic()+min(120,p.control.remaining()-3))
        if result.get("navigation")!="continue":return False
        if toolbar and result.get("relocate"):RELOCATE.set(tuple(action.split(".")))
        p.control.metrics["screen_ai_recoveries"]+=1
        return True

    def _keyboard(self,action,package):
        # Only the normal IME dismiss gesture. No typing, clearing, or
        # generic Back when the keyboard is not confirmed visible.
        phone=self.phone
        visible=getattr(phone,"keyboard_visible",None)
        component=getattr(phone,"focused_component",None)
        if not callable(visible) or not callable(component) or visible() is not True:return None
        # Consume this recovery opportunity before any possible Android key.
        self.attempted.add(action)
        before=component(package)
        phone.guard_call(force=True)
        if component(package)!=before or visible() is not True:return False
        phone.key("BACK");phone.pause(.45)
        if component(package)!=before or visible() is not False:return False
        phone.control.metrics["screen_keyboard_recoveries"]+=1
        return True

    def _physical_dialog(self,action,package,scene):
        """M52 uses the same scoped choices in native tasks and BLE browsing."""
        from . import ble_interruptions as popup
        from ..device.ble_navigation import LinkError
        p=self.phone
        # Two different interruptions may occur in one continuous feed.
        # Keep the run budget and do not repeatedly operate the same dialog.
        key=(action,scene.geometry)
        if key in self.attempted:return False
        self.attempted.add(key)
        component=p.focused_component(package)
        def verify():
            self.guard()
            p.control.remaining()
            if p.focused_component(package)!=component:
                raise LinkError("dialog_changed")

        def observation(current):
            return {"status":"ok","observation":current.evidence(),"scene":current}

        def request(*,choice=None,ticket=None):
            verify()
            if choice is not None:
                return popup.activate(p,package,ticket,choice,guard=verify)
            current=popup.inspect(p,package)
            if current is None:
                return {"status":"unavailable","reason":"no_optional_dialog"}
            return observation(current)

        if p.control.remaining()<12:return False
        provider=self.provider
        if provider is None:
            config=model.load_settings(self.work)
            model.require_social_private(config)
            provider=model.create_provider(self.work,config,active=lambda:not p.control.stop.is_set())

        try:
            result=popup.decide(action.split(".")[0],self._yielding(provider),request,observation(scene),operation=action,
                                deadline=time.monotonic()+min(120,p.control.remaining()-3),stop=p.control.stop)
        except LinkError as exc:
            # A labelled close button can still be unreachable by keyboard.
            # No SPACE was issued on either path. Never retry an unknown press.
            if str(exc) not in ("no_safe_focus","focus_ambiguous"):raise
            return self._physical_visual(action)
        if result.get("navigation")!="dismiss_requested":return False
        p.control.metrics["screen_ai_recoveries"]+=1
        return True

    def _agent_recover(self,action,package,tree,provider,deadline):
        """Candidate: AI chooses to observe, inspect, wait or navigate.

        Known deterministic recoveries remain outside the model. No coordinates,
        generic buttons, account/permission changes or business effects exposed.
        """
        from . import orchestrator
        from uuid import uuid4
        p=self.phone
        current=[tree]
        def verify():
            self.guard()
            p.guard_call(force=True);p.require_focus(package)
            if self.private_dialog and getattr(p,"keyboard_visible",lambda:None)() is not False:
                from ..device.commands import PhoneOwnerActive
                raise PhoneOwnerActive
        def scoped(tree):
            return optional_private_dialog(tree,package) if self.private_dialog else tree
        def describe():
            actual=scoped(current[0])
            return {"labels":sorted(view_words(actual,package))[:120],
                    "dismiss_candidates":list(candidates(actual,package)),
                    "back_allowed":back_allowed(actual,package),
                    **({"scope":"verified_optional_dialog" if actual is not None else "unverified_page; no private content or navigation authorized"} if self.private_dialog else {})}
        def observe():
            verify();current[0]=self._tree()
            return {"status":"ok","observation":describe()}
        def inspect():
            verify()
            image=(private_dialog_image(p,package,current[0],self._tree,verify) if self.private_dialog else
                   self.capture(p,package,cap=22000) if self.capture is image_url else self.capture(p,package))
            if not isinstance(image,str) or len(image)>36000 or not image.startswith("data:image/jpeg;base64,"):
                return {"status":"unavailable","reason":"No bounded visual evidence"}
            return {"status":"ok","image":image}
        def wait():
            verify();p.pause(1);current[0]=self._tree()
            return {"status":"ok","observation":describe()}
        def dismiss(label):
            verify();old=scoped(current[0]);raw=self._tree();fresh=scoped(raw)
            old_opt=candidates(old,package);new_opt=candidates(fresh,package)
            if label not in old_opt or new_opt.get(label)!=old_opt[label] or view_words(old,package)!=view_words(fresh,package) or self.private_dialog and dialog_fingerprint(old,package)!=dialog_fingerprint(fresh,package):
                current[0]=raw
                return {"status":"blocked","reason":"Screen changed; observe again"}
            verify();p.tap(*new_opt[label]);p.pause(.6)
            return {"status":"ok","navigation":"dismissed"}
        def back():
            verify();old=scoped(current[0]);raw=self._tree();fresh=scoped(raw)
            if not back_allowed(old,package) or not back_allowed(fresh,package) or view_words(old,package)!=view_words(fresh,package) or self.private_dialog and dialog_fingerprint(old,package)!=dialog_fingerprint(fresh,package):
                current[0]=raw
                return {"status":"blocked","reason":"Back not verified; observe again"}
            verify();p.key("BACK");p.pause(.6)
            return {"status":"ok","navigation":"back"}
        def retry_original():
            # Read-only native retry, never dispatch. Useful when an observed
            # loading screen resolved on its own without any click.
            verify();current[0]=self._tree()
            return {"status":"ok","navigation":"retry_original_read"}
        app=action.split(".",1)[0]
        tools=[orchestrator.Tool("ui.observe","Re-read the current authorized app screen", "read",(),observe,retry_safe=True),
               orchestrator.Tool("ui.inspect","Request visual evidence only if labels are unclear; no action","read",(),inspect),
               orchestrator.Tool("ui.wait","Wait once and re-read a transient screen","read",(),wait),
               orchestrator.Tool("ui.dismiss","Dismiss only a listed optional interruption using its exact label","navigation",(("label","string"),),dismiss,terminal=True),
               orchestrator.Tool("ui.back","Return from an observed disposable page only when back_allowed","navigation",(),back,terminal=True)]
        if self.private_dialog and action in {"wechat.inbox_scan","wechat.inbox_context","douyin.private_inbox","xhs.private_inbox"}:
            tools.append(orchestrator.Tool("ui.retry_original","Retry the SAME original authorized native read once, after observing a transient interruption clear. No arbitrary UI or send.","navigation",(),retry_original,terminal=True))
        host=orchestrator.Commander(task_id=uuid4().hex,epoch=0,goal="Recover the interrupted authorized operation "+action+". Choose observation if uncertain; never modify accounts, approve updates, enter text, or act outside this app.",
            platform=app,tools=tools,provider=self._yielding(provider),active=lambda:not p.control.stop.is_set(),deadline=deadline,max_decisions=3,
            private=True,private_scope="wechat" if app=="wechat" else "social",context={"observation":describe()})
        try:result=host.run()
        except (orchestrator.Invalid,orchestrator.Stopped):return False
        if result["status"]=="navigated":
            p.control.metrics["screen_ai_recoveries"]+=1
            return True
        return False

    def __call__(self,action,error):
        from ..device.hid_control import PointerMiss,controller
        miss=isinstance(error,PointerMiss)
        if miss:
            # Only a single public navigation step can be re-resolved. Never
            # repeat a whole task, an editor operation or an external send.
            from ..adapters.hid_navigation import TARGETS
            platform,_,target=action.partition(".")
            if (self.private_dialog or not controller(self.phone) or getattr(self.phone,"_social_private",False)
                    or action not in PUBLIC_READS or
                    (action!="douyin.browse" and target not in TARGETS.get(platform,{}))):return False
        elif not isinstance(error,(LayoutUnavailable,TargetUnavailable)):return False
        package=PACKAGES.get(action.split(".",1)[0])
        if package is None or action in self.attempted or len(self.attempted)>=self.limit:return False
        p=self.phone
        from .scheduler import Cancelled,ScopeChanged
        except_guard=(Cancelled,ScopeChanged)
        try:
            self.guard()
            p.guard_call(force=True)
            p.require_focus(package)
            # Customer-service recovery must never close an editor the
            # task did not open, even if Android reports the same package.
            from ..device.commands import PhoneOwnerActive
            private_entry=action.startswith("wechat.inbox_") or action.endswith((".private_inbox",".media_inspect"))
            if private_entry and (getattr(p,"keyboard_visible",lambda:None)() is True or self.private_dialog and getattr(p,"keyboard_visible",lambda:None)() is not False):
                raise PhoneOwnerActive
            from ..device.hid_control import DialogInterrupted
            tree=error.tree if isinstance(error,DialogInterrupted) and error.tree is not None else self._tree()
            if action.endswith((".private_inbox",".media_inspect")) and tree is not None and any(
                    n.get("package")==package and n.get("class","").endswith("EditText") and len(bounds(n))==4
                    for n in tree.iter("node")):
                # An arbitrary chat or owner draft is not an interruption prompt.
                raise PhoneOwnerActive
            scoped=optional_private_dialog(tree,package) if self.private_dialog else tree
            if controller(p) and package in (PACKAGES["xhs"],PACKAGES["douyin"]) and not self.private_dialog:
                # A private task without the dedicated crop policy must not
                # fall through to legacy, full-window visual recovery.
                if private_entry or action.endswith((".private_send",".message_note",".forward")):return False
                from .public_evidence import surface,visible
                nodes=visible(tree,package) if tree is not None else []
                kind=surface(nodes,getattr(p,"_hid_modal_hint",False))
                if kind=="protected":return False
                if kind=="recipient_sheet":
                    if action not in PUBLIC_READS:return False
                    self.attempted.add(action)
                    p.key("ESCAPE")
                    p.pause(.45)
                    return True
                if action in PUBLIC_PREPARATIONS:
                    # This hook runs before claiming a dispatch. An editor may
                    # already contain text, so never re-enter a write from it.
                    if tree is None or p.keyboard_visible() is not False:return False
                    if (kind not in ("content","overlay")
                            or any(n.get("class","").endswith("EditText") and n.get("focused")=="true"
                                   for n in nodes)):return False
                from . import ble_interruptions as popup
                scene=popup.inspect(p,package,tree=tree) if tree is not None else None
                if scene is not None and scene.buttons:
                    return self._physical_dialog(action,package,scene)
                keyboard=self._keyboard(action,package)
                if kind=="editor" and keyboard is None:return False
                if keyboard is not None:return bool(keyboard)
                if miss:return self._physical_visual(action,position=str(error))
                return self._physical_visual(action)
            recognized=known(scoped,package)
            options=candidates(scoped,package)
            if recognized:
                # Established exact structure is cheap, needs no LLM. For
                # private Agent reads it must still be a scoped native dialog,
                # not matching words in a conversation preview.
                self.attempted.add(action)
                raw=self._tree();fresh=optional_private_dialog(raw,package) if self.private_dialog else raw
                if known(fresh,package)!=recognized:return False
                if self.private_dialog and dialog_fingerprint(scoped,package)!=dialog_fingerprint(fresh,package):return False
                self.guard()
                p.guard_call(force=True);p.require_focus(package)
                if self.private_dialog and getattr(p,"keyboard_visible",lambda:None)() is not False:raise PhoneOwnerActive
                p.tap(*recognized[1]);p.pause(.6)
                p.control.metrics["screen_rule_recoveries"]+=1
                return True
            keyboard=None if self.private_dialog else self._keyboard(action,package)
            if keyboard is not None:return keyboard
            # The normal adapter has failed; only this exceptional path may
            # ask AI, with two intervention attempts per live run.
            if p.control.remaining()<12:return False
            config=model.load_settings(self.work) if self.provider is None else None
            app_name=action.split(".")[0]
            private_scope="social" if app_name in model.SOCIAL_APPS else "wechat"
            if config is not None:
                if private_scope=="social":model.require_social_private(config)
                elif not config.allow_private:return False
            self.attempted.add(action)
            provider=self.provider or model.create_provider(self.work,config,active=lambda:not p.control.stop.is_set())
            if self.agent:
                # One shared deadline for up to three bounded decisions.
                deadline=time.monotonic()+min(120,p.control.remaining()-3)
                return self._agent_recover(action,package,tree,provider,deadline)
            req={"phase":"screen_recovery","private":True,"private_scope":private_scope,"items":[{"number":1,"app":app_name,
                 "interrupted_action":action,"error":type(error).__name__,"dismiss_candidates":list(options),
                 "back_allowed":back_allowed(tree,package)}],
                 "image":self.capture(p,package)}
            p.control.metrics["screen_ai_requests"]+=1
            # API calls retain a short visual-recovery budget. A local
            # harness is a polled mailbox; give it the remaining bounded
            # run budget, not an arbitrary 32-second deadline.
            local=bool(config is not None and config.provider=="harness")
            deadline=time.monotonic()+min(270 if local else 32,p.control.remaining()-3)
            # An independent model need not monopolize the phone. Release only
            # during the decision, then acquire the same lease and re-identify
            # the original screen before making a recovery gesture.
            if self.foreground:self.foreground.release()
            try:
                ans=model.validate(provider.complete(req,deadline),"screen_recovery",{1})[0]
            finally:
                if self.foreground:self.foreground.acquire(p.control)
            if ans["choice"]=="hold":return False
            p.guard_call(force=True);p.require_focus(package)
            if ans["choice"]=="wait":
                p.pause(1)
            elif ans["choice"]=="back":
                fresh=self._tree()
                if not back_allowed(tree,package) or not back_allowed(fresh,package) or view_words(fresh,package)!=view_words(tree,package):return False
                p.guard_call(force=True);p.require_focus(package);p.key("BACK");p.pause(.6)
            else:
                word=ans["label"]
                fresh=self._tree()
                if (word not in options or candidates(fresh,package).get(word)!=options[word]
                        or view_words(fresh,package)!=view_words(tree,package)):return False
                p.guard_call(force=True);p.require_focus(package);p.tap(*options[word]);p.pause(.6)
            p.control.metrics["screen_ai_recoveries"]+=1
            return True
        except INTERRUPT+except_guard:raise
        except (OSError,ValueError,model.ModelUnavailable,model.ModelTimeout,model.ModelInvalid,model.ModelCancelled,
                LayoutUnavailable,TargetUnavailable,ImportError):
            return False
        except Exception:
            # Recovery failure cannot convert an ordinary action into a dispatch.
            return False
