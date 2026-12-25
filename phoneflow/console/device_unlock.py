"""Operator-enrolled per-device PIN, protected by the current Windows account."""
import base64,json,time
from threading import RLock
from uuid import uuid4
from ..assistant.model import dpapi
from .. import live
from .catalog import RequestError

class DeviceUnlocks:
    def __init__(self,work):
        self.path=work/"device-unlock.json"
        self.lock=RLock()
        self.last={}

    def _data(self):
        if not self.path.exists():return {}
        return json.loads(self.path.read_text(encoding="utf-8"))

    def _write(self,values):
        self.path.parent.mkdir(parents=True,exist_ok=True)
        temp=self.path.with_name("device-unlock-"+uuid4().hex+".tmp")
        try:
            temp.write_text(json.dumps(values),encoding="utf-8")
            temp.replace(self.path)
        finally:temp.unlink(missing_ok=True)

    def identity(self,access,alias):
        config=access.binding(alias)["config"]
        identity=live.binding(config,alias)[0]["_binding"]
        if not identity.get("stable"):raise RequestError("手机身份未确认，无法设置自动解锁")
        return identity

    def _entropy(self,alias,identity):
        return "device-unlock/"+alias+"/"+json.dumps(identity,sort_keys=True,separators=(",",":"))

    def configured(self,alias,identity):
        with self.lock:
            item=self._data().get(alias)
            return bool(item and item.get("identity")==identity)

    def view(self,access,alias):
        try:identity=self.identity(access,alias)
        except Exception:return {"device":alias,"configured":False,"available":False}
        return {"device":alias,"configured":self.configured(alias,identity),"available":True,"last":self.last.get(alias)}

    def change(self,access,body):
        alias=body.get("device")
        if not isinstance(alias,str) or alias not in access.devices:raise RequestError("请选择手机")
        with self.lock:
            values=self._data()
            if set(body)=={"device","op"} and body["op"]=="clear":values.pop(alias,None)
            elif set(body)=={"device","op","pin"} and body["op"]=="save":
                pin=body.pop("pin")
                from .session_unlock import valid_pin
                if not valid_pin(pin):raise RequestError("请输入4至16位数字锁屏密码")
                identity=self.identity(access,alias)
                values[alias]={"identity":identity,"protected":base64.b64encode(dpapi(pin.encode("ascii"),self._entropy(alias,identity))).decode("ascii")}
            else:raise RequestError("无效的自动解锁配置")
            self._write(values)
        return self.view(access,alias)

    def attempt(self,alias,identity,phone,stop):
        """Call only with the original phone's exclusive foreground lease."""
        from ..device import screen
        from .access import AccessError
        with self.lock:
            item=self._data().get(alias)
            if not item or item.get("identity")!=identity:return False
            if stop is not None and stop.is_set():raise AccessError("cancelled","任务已取消")
            pin=None;attempted=False;phase="credential_prepare";started=time.monotonic()
            def stage(value):
                nonlocal phase
                phase=value
            def record(outcome):
                self.last[alias]={"result":outcome,"stage":phase,"entry_started":attempted,"duration_ms":round((time.monotonic()-started)*1000),"time":time.time()}
            def mark():
                nonlocal attempted
                attempted=True
            try:
                pin=dpapi(base64.b64decode(item["protected"],validate=True),self._entropy(alias,identity),decrypt=True).decode("ascii")
                success=screen.enter_pin(phone,pin,on_attempt=mark,on_stage=stage)
                if success:record("ready");return True
                if not attempted:record("not_entered");return False
            except Exception:
                if not attempted:record("pre_entry_error");raise
            finally:
                pin=None
            # Never retry a rejected or uncertain credential. Re-enroll explicitly.
            record("entry_unconfirmed")
            values=self._data()
            if values.get(alias)==item:
                values.pop(alias,None);self._write(values)
            raise AccessError("unlock_failed","系统未确认解锁成功，已撤销该手机的自动解锁密码，请重新设置。")
