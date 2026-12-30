"""Short-lived console access to a configured phone. Never persist unlock input."""
import time
from contextlib import contextmanager
from concurrent.futures import ThreadPoolExecutor
from secrets import token_urlsafe
from threading import Lock

from .. import live, runtime
from ..device import screen
from ..device.commands import HidUncertain
from ..device.hid_control import HidUnavailable
from ..device.commands import BudgetExpired, CommandError, DeviceOffline, PhoneCallActive, PhoneCallStateUnknown, PhoneOwnerActive, PhoneOwnerObserve, StopRequested
from ..device.queue import Foreground
from .catalog import RequestError

OFFLINE = "手机未连接。请打开无线调试或接好数据线。"
MANUAL = "请在手机上手动解锁，然后点“我已解锁，继续”。"
UNKNOWN = "暂时读不到手机的锁屏状态，请在手机上解锁后重试。"
CALL = "手机通话中，电话结束后继续；不会打断来电。"


class AccessError(RequestError):
    def __init__(self, status, message, token=None):
        super().__init__(message)
        self.status, self.token = status, token


class Access:
    def __init__(self, devices, *, identities=None, profiles=None, reply_profiles=None, input_modes=None, input_generations=None):
        self.devices = devices
        self.identities=identities or {}
        self.profiles=profiles or {}
        self.reply_profiles=reply_profiles or {}
        self.hid_routes={}
        self.input_modes=input_modes or {}
        self.input_generations=input_generations or {}
        self.lock = Lock()
        self.prompts = {}
        self.device_unlocks = None

    def binding(self, alias, *, read_only=False):
        if not isinstance(alias, str) or alias not in self.devices:
            raise RequestError("请选择已连接的手机。")
        path=self.devices[alias][0]
        if alias in self.identities:
            try:settings=live.binding(path,alias)[0]
            except (OSError,ValueError,KeyError,live.DeviceNotConfigured):raise AccessError("offline",OFFLINE) from None
            self.check_profile(alias,settings,read_only=read_only)
        return {"device": alias, "config": path}

    def check_profile(self,alias,settings,*,read_only=False):
        if alias in self.identities and settings["_binding"]!=self.identities[alias]:raise runtime.DeviceMismatch
        from ..device.input_port import execution_mode, mode_generation
        if alias in self.input_modes and execution_mode(settings["device"])!=self.input_modes[alias]:raise runtime.DeviceMismatch
        if alias in self.input_generations and mode_generation(settings["device"])!=self.input_generations[alias]:raise runtime.DeviceMismatch
        if read_only:return
        if alias in self.hid_routes and settings.get("ble_navigation")!=self.hid_routes[alias]:
            raise runtime.DeviceMismatch
        if alias in self.profiles:
            current={k:v["profile"] for k,v in settings.get("apps",{}).items() if k in {"wechat","xhs","douyin"} and isinstance(v,dict) and "profile" in v}
            if current!=self.profiles[alias]:raise runtime.DeviceMismatch
        if alias in self.reply_profiles and settings.get("device",{}).get("reply_profile")!=self.reply_profiles[alias]:raise runtime.DeviceMismatch

    @contextmanager
    def target(self, alias, *, writing=False, original=None, stop=None, timeout=None, allow_bound_usb=False):
        config = self.binding(alias)["config"]
        lease = None
        connected = False
        try:
            settings, serial, service = live.binding(config, alias)
            identity = settings["_binding"]
            self.check_profile(alias,settings)
            if original is not None:
                runtime.check_binding(original, identity)
            if writing:
                from ..device.input_port import require_input_ready, CapabilityUnavailable
                try:require_input_ready(settings)
                except CapabilityUnavailable:raise AccessError("hardware_pending","硬件输入尚未认证") from None
                lease = Foreground(settings["_lock_key"])
                if not lease.try_acquire():
                    raise RequestError("手机正在执行其他任务，请稍后再试。")
            options = {"stop": stop} if stop is not None else {}
            if allow_bound_usb:
                options["allow_bound_usb"] = True
            phone = screen.connected_phone(settings, serial, service,
                                           timeout=timeout if timeout is not None else (24 if writing else 4),
                                           **options)
            connected = True
            if writing:
                from ..device.human_priority import observe
                with observe(phone,settings["_lock_key"]):
                    yield phone,identity
            else:
                yield phone,identity
        except StopRequested:
            raise AccessError("cancelled","本次授权已停止。") from None
        except PhoneOwnerObserve:
            raise AccessError("observe","短暂停顿 · 正在观察") from None
        except PhoneOwnerActive:
            raise AccessError("human","人工使用 · 已暂停") from None
        except PhoneCallActive:
            raise AccessError("call",CALL) from None
        except PhoneCallStateUnknown:
            raise AccessError("unknown","暂时无法确认手机是否通话，请稍后重试。") from None
        except DeviceOffline:
            raise AccessError("offline", OFFLINE) from None
        except HidUncertain:
            raise AccessError("hid_unknown", "蓝牙操作结果不明，已保留进度，不会重复执行这一步。") from None
        except HidUnavailable:
            raise AccessError("hid_unavailable", "无法在指定手机上执行蓝牙操作，请检查当前应用和已绑定的键鼠。") from None
        except (OSError, ValueError, live.DeviceNotConfigured):
            # Failures in the caller's business logic are not transport failures.
            if connected:raise
            raise AccessError("offline", OFFLINE) from None
        except (BudgetExpired, CommandError):
            raise AccessError("unknown", UNKNOWN) from None
        finally:
            if lease:
                lease.release()

    def status(self, alias):
        try:
            with self.target(alias) as (phone, _):
                phone.guard_call(force=True)
                return screen.read_screen(phone).status
        except AccessError as exc:
            return exc.status
        except runtime.DeviceMismatch:
            return "changed"

    def phones(self):
        names=list(self.devices)
        if len(names)<2:return [{"alias":name,"status":self.status(name)} for name in names]
        with ThreadPoolExecutor(max_workers=min(8,len(names))) as pool:
            return [{"alias":name,"status":status} for name,status in zip(names,pool.map(self.status,names))]

    def require_connection(self):
        for alias in self.devices:
            try:
                with self.target(alias):
                    return
            except (AccessError, runtime.DeviceMismatch):
                # A changed/disconnected profile must not block another phone.
                continue
        raise AccessError("offline", OFFLINE)

    def ready(self, alias, original=None, stop=None, *, background=False):
        with self.target(alias, writing=True, original=original, stop=stop, timeout=40 if self.device_unlocks else None) as (phone, identity):
            if background:
                from ..device.human_priority import State,admission
                if isinstance(getattr(phone,"owner_state",None),State):
                    phone.guard_call(force=True)
                    admission(phone,phone.owner_state,"com.tencent.mm")
            state = screen.prepare(phone)
            if state.status == "ready":
                return identity
            if not state.awake or state.obstructed or not identity["stable"]:
                raise AccessError("manual", MANUAL)
            if self.device_unlocks and self.device_unlocks.configured(alias,identity):
                # enter_pin itself verifies the actual empty system PIN screen.
                # A separate UI dump here previously delayed the first entry,
                # and could let the lock screen expire between the two reads.
                if self.device_unlocks.attempt(alias,identity,phone,stop):
                    return identity
                # Android may have become ready during a pre-entry transition.
                if screen.read_screen(phone).status=="ready":return identity
                raise AccessError("manual","系统锁屏界面未准备好；未输入密码，等待自动恢复。")
            if not screen.recognize_pin_screen(phone, require_empty=True):
                raise AccessError("manual", MANUAL)
            token = token_urlsafe(24)
            with self.lock:
                self.prompts[alias] = (token, identity, time.monotonic() + 90)
            raise AccessError("locked", "手机已锁屏，解锁后才能开始。", token)

    def unlock(self, body, stop=None, *, on_attempt=None):
        alias = body.get("device")
        try:self.binding(alias)
        except runtime.DeviceMismatch:
            with self.lock:self.prompts.pop(alias,None)
            raise RequestError("手机或账号配置已变化，请重开控制台后重新发起解锁。") from None
        pin = body.pop("pin", None)
        if not isinstance(pin, str) or not pin.isascii() or not pin.isdigit() or not 4 <= len(pin) <= 16:
            raise RequestError("请输入 4 至 16 位数字锁屏密码。")
        with self.lock:
            prompt = self.prompts.get(alias)
            if not prompt or prompt[0] != body.get("challenge") or prompt[2] < time.monotonic():
                raise AccessError("manual", "解锁请求已失效。" + MANUAL)
            del self.prompts[alias]
        with self.target(alias, writing=True, stop=stop, timeout=40) as (phone, identity):
            if identity != prompt[1]:
                raise RequestError("手机设置已经改变，请重新选择。")
            stage = "wake"
            def record(value):
                nonlocal stage
                stage=value
            labels={"wake":"未确认手机已唤醒","recognize_pin":"未确认空白系统密码界面",
                    "credential_input":"密码输入未确认","confirm_pin":"系统确认未完成",
                    "verify_unlock":"系统未确认解锁成功"}
            try:
                state = screen.prepare(phone, prompted=True)
                if state.status == "ready":
                    return {"ready": True}
                if state.awake and state.locked and not state.obstructed and screen.enter_pin(phone, pin, on_stage=record, **({"on_attempt":on_attempt} if on_attempt is not None else {})):
                    return {"ready": True}
            except DeviceOffline:
                raise
            except (BudgetExpired,CommandError):
                raise AccessError("unknown", labels[stage]+"（通信或状态读取失败）。不会重试密码。"+MANUAL) from None
            raise AccessError("manual", labels[stage]+"，任务尚未开始。不会重试密码。"+MANUAL)
