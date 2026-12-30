"""Explicit, process-local unlock grants for an active, device-bound plan.

The worker requests a normal unlock; it never receives the password.
No password is written to the scheduler, files, environment or logs.
"""
from threading import RLock,Timer
import time
from .access import AccessError
from ..assistant import wechat_watch

def perform_managed(sch,access,run):
    """Customer-service switch uses the shared device enrollment, not a plan PIN."""
    from ..assistant import mobile_agent
    from ..assistant.scheduler import ScopeChanged
    from ..runtime import DeviceMismatch
    if not sch.current(run):return "cancelled"
    stop=wechat_watch.Stop(lambda:sch.current(run),time.monotonic()+50)
    def verify_parent():
        if "parent_spec" in run:mobile_agent.unchanged(sch.work,run["parent_spec"])
    try:
        verify_parent()
        settings,_,_=wechat_watch.unchanged(sch.work,run["spec"])
        access.ready(run["spec"]["device"],original={"mode":"adb","binding":settings["_binding"]},stop=stop,background=True)
        if stop.is_set():return "cancelled"
        verify_parent()
        return "ready"
    except (ScopeChanged,DeviceMismatch):
        return "unlock_binding_changed"
    except AccessError as exc:
        if exc.status=="locked":return "authorization_required"
        if exc.status=="manual":return "lock_screen_unavailable"
        return exc.status if exc.status in {"call","offline","unknown","cancelled","unlock_failed","human","observe"} else "unlock_internal_error"
    except Exception:
        return "unlock_internal_error"

def valid_pin(pin):
    return isinstance(pin,str) and pin.isascii() and pin.isdigit() and 4<=len(pin)<=16

class SessionUnlocks:
    def __init__(self,clock=time.time):
        self.clock=clock
        self._lock=RLock()
        self._grants={}

    def authorize(self,plan,epoch,alias,binding,pin,end):
        if not valid_pin(pin) or end<=self.clock():raise ValueError("本次锁屏授权无效")
        with self._lock:
            self.revoke(plan)
            timer=Timer(max(0,end-self.clock()),self._expire,(plan,epoch))
            timer.daemon=True
            self._grants[plan]={"epoch":epoch,"alias":alias,"binding":dict(binding),"pin":bytearray(pin.encode("ascii")),"end":end,"busy":False,"timer":timer}
            try:timer.start()
            except Exception:
                self.revoke(plan)
                raise

    def _expire(self,plan,epoch):
        with self._lock:
            g=self._grants.get(plan)
            if g and g["epoch"]==epoch and self.clock()>=g["end"]:self.revoke(plan)

    def revoke(self,plan):
        with self._lock:
            g=self._grants.pop(plan,None)
            if g is not None:
                g["timer"].cancel()
                g["pin"][:]=b"\0"*len(g["pin"])

    def clear(self):
        with self._lock:
            for plan in list(self._grants):self.revoke(plan)

    def authorized(self,plan,epoch):
        with self._lock:
            g=self._grants.get(plan)
            if not g:return False
            if g["end"]<=self.clock():
                self.revoke(plan);return False
            return g["epoch"]==epoch

    def prune(self,sch):
        # Do not rely on a dashboard GET to erase a completed plan's PIN.
        # Read current epochs while holding the memory lock; a stale view
        # must never revoke a newly enrolled authorization.
        with self._lock:
            if not self._grants:return
            active={p["id"]:p["epoch"] for p in sch.list() if p["enabled"] and p.get("session_unlock")}
            for plan,grant in list(self._grants.items()):
                if active.get(plan)!=grant["epoch"] or grant["end"]<=self.clock():
                    self.revoke(plan)

    def perform(self,sch,access,run):
        plan,epoch=run["plan"],run["epoch"]
        spec=run["spec"]
        if not spec.get("session_unlock") or not sch.current(run):
            return "authorization_required"
        with self._lock:
            if not self.authorized(plan,epoch):return "authorization_required"
            grant=self._grants[plan]
            if grant["busy"]:return "busy"
            grant["busy"]=True
        # Do not hold the memory lock during a device operation. Revocation stops
        # the operation at the next guarded command; no password is returned.
        def active():
            with self._lock:
                return self._grants.get(plan) is grant and self.authorized(plan,epoch) and sch.current(run)
        stop=wechat_watch.Stop(active,time.monotonic()+50)
        try:
            if spec["kind"] in ("mobile_agent","public_review"):
                from ..assistant.dispatch import unlock_target
                access,binding=unlock_target(sch.work,spec)
            else:
                settings,_,_=wechat_watch.unchanged(sch.work,spec)
                binding=settings["_binding"]
            if spec["device"]!=grant["alias"] or binding!=grant["binding"]:
                self.revoke(plan);return "unlock_binding_changed"
            if stop.is_set():return "cancelled"
            try:
                access.ready(grant["alias"],original={"mode":"adb","binding":grant["binding"]},stop=stop)
                return "ready" if not stop.is_set() else "cancelled"
            except AccessError as e:
                if e.status=="call":return "call"
                if e.status=="cancelled":return "cancelled"
                if e.status in {"offline","unknown"}:return e.status
                if e.status!="locked" or not e.token:
                    # No credential was entered; wait for the original system UI.
                    return "lock_screen_unavailable"
                if stop.is_set():return "cancelled"
                # One credential entry, one ordinary challenge, no guessing.
                with self._lock:
                    if self._grants.get(plan) is not grant or not self.authorized(plan,epoch):return "authorization_required"
                    pin=grant["pin"].decode("ascii")
                attempted=False
                def started():
                    nonlocal attempted
                    attempted=True
                try:
                    result=access.unlock({"device":grant["alias"],"challenge":e.token,"pin":pin},stop=stop,on_attempt=started)
                except AccessError as failure:
                    if not attempted:
                        if failure.status in {"call","offline","unknown","cancelled"}:return failure.status
                        return "lock_screen_unavailable"
                    # A credential may have been entered. Never repeat it.
                    self.revoke(plan);return "unlock_failed"
                except Exception:
                    self.revoke(plan);return "unlock_failed" if attempted else "unlock_internal_error"
                finally:
                    pin=None
                if result.get("ready") is True and not stop.is_set():return "ready"
                if not attempted:return "lock_screen_unavailable"
                self.revoke(plan);return "unlock_failed"
        except Exception:
            self.revoke(plan);return "unlock_internal_error"
        finally:
            with self._lock:
                if self._grants.get(plan) is grant:grant["busy"]=False
