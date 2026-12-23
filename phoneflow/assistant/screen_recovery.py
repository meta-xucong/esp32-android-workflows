"""Bounded exception-only visual recovery. Never owns a business dispatch."""
import base64
import time
from ..device.android import LayoutUnavailable
from ..device.commands import BudgetExpired,StopRequested,UserActionRequired,DeviceOffline
from ..device.views import bounds,label
from ..publishing import TargetUnavailable
from ..adapters.forward import option
from . import model

PACKAGES={"wechat":"com.tencent.mm","douyin":"com.ss.android.ugc.aweme","xhs":"com.xingin.xhs"}
LATER={"稍后再说","以后再说","暂不更新","暂不升级","下次再说","暂不","Not now","Later"}
UPGRADE={"免流量升级","立即安装","稍后再说"}
NOTICE={"允许通知","打开推送通知","及时收到你更多感兴趣的内容","取消","确认"}
INTERRUPT=(StopRequested,BudgetExpired,UserActionRequired,DeviceOffline)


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
    for expected,choice in ((UPGRADE,"稍后再说"),(NOTICE,"取消")):
        if expected<=words:
            try:return choice,option(tree,package,choice)
            except TargetUnavailable:pass
    return None


def image_url(phone,package):
    from ..device.windows_ocr import recovery_jpeg
    raw=phone.capture(package)
    jpeg=recovery_jpeg(raw,min(5,phone.control.remaining()))
    return "data:image/jpeg;base64,"+base64.b64encode(jpeg).decode("ascii")


class ScreenRecovery:
    def __init__(self,phone,work,*,provider=None,capture=image_url,foreground=None):
        self.phone,self.work,self.provider,self.capture=phone,work,provider,capture
        self.foreground=foreground
        self.attempted=set()
        self.limit=2

    def _tree(self):
        try:return self.phone.layout(timeout=6)
        except LayoutUnavailable:return None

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

    def __call__(self,action,error):
        if not isinstance(error,(LayoutUnavailable,TargetUnavailable)):return False
        package=PACKAGES.get(action.split(".",1)[0])
        if package is None or action in self.attempted or len(self.attempted)>=self.limit:return False
        p=self.phone
        try:
            p.guard_call(force=True)
            p.require_focus(package)
            # Customer-service recovery must never close an editor the
            # task did not open, even if Android reports the same package.
            from ..device.commands import PhoneOwnerActive
            if action.startswith("wechat.inbox_") and getattr(p,"keyboard_visible",lambda:None)() is True:
                raise PhoneOwnerActive
            tree=self._tree()
            recognized=known(tree,package)
            options=candidates(tree,package)
            if recognized:
                # Established exact structure is cheap, needs no LLM.
                self.attempted.add(action)
                fresh=self._tree()
                if known(fresh,package)!=recognized:return False
                p.guard_call(force=True);p.require_focus(package);p.tap(*recognized[1]);p.pause(.6)
                p.control.metrics["screen_rule_recoveries"]+=1
                return True
            keyboard=self._keyboard(action,package)
            if keyboard is not None:return keyboard
            # The normal adapter has failed; only this exceptional path may
            # ask AI, with two intervention attempts per live run.
            if p.control.remaining()<12:return False
            config=model.load_settings(self.work) if self.provider is None else None
            if config is not None and not config.allow_private:return False
            self.attempted.add(action)
            provider=self.provider or model.create_provider(self.work,config,active=lambda:not p.control.stop.is_set())
            req={"phase":"screen_recovery","private":True,"items":[{"number":1,"app":action.split(".")[0],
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
        except INTERRUPT:raise
        except (OSError,ValueError,model.ModelUnavailable,model.ModelTimeout,model.ModelInvalid,model.ModelCancelled,
                LayoutUnavailable,TargetUnavailable,ImportError):
            return False
        except Exception:
            # Recovery failure cannot convert an ordinary action into a dispatch.
            return False
