"""Per-board routing and one bounded, cancellable batch of independent phone tasks."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from pathlib import Path
from threading import Event,Lock
import time
import re
from uuid import uuid4

from .templates import RequestError
MAX_TARGETS=32
MAX_PARALLEL=4


def account_profiles(settings):
    return {k:settings.get("apps",{}).get(k,{}).get("profile",default)
            for k,default in (("wechat","main"),("xhs","current"),("douyin","current"))}


def selection(raw):
    if not isinstance(raw,dict) or set(raw)!={"mode","targets"} or raw["mode"] not in ("single","multi"):
        raise RequestError("请选择一芯一机或一芯多机。")
    aliases=raw["targets"]
    if (not isinstance(aliases,list) or not 1<=len(aliases)<=MAX_TARGETS
            or any(not isinstance(a,str) or not a.strip() or len(a)>80 for a in aliases)
            or len(set(aliases))!=len(aliases)
            or (raw["mode"]=="single" and len(aliases)!=1)
            or (raw["mode"]=="multi" and len(aliases)<2)):
        raise RequestError("一芯一机选择一台；一芯多机选择2至32台不同手机。")
    return raw["mode"],list(aliases)


def capture(raw,devices):
    """Resolve only server-configured targets; the browser never submits paths or bindings."""
    from . import live
    mode,aliases=selection(raw);targets=[];seen=set()
    for alias in aliases:
        if alias not in devices:raise RequestError("所选手机未配置或绑定有冲突，请刷新。")
        path=devices[alias][0]
        try:settings,_,_=live.binding(path,alias)
        except (OSError,ValueError,KeyError,live.DeviceNotConfigured):raise RequestError("所选手机配置已变化，请刷新。") from None
        binding=settings["_binding"]
        if not binding["stable"] or settings["_lock_key"] in seen:
            raise RequestError("只能选择身份明确且互不重复的实体手机。")
        seen.add(settings["_lock_key"])
        from .device.input_port import execution_mode, mode_generation
        targets.append({"alias":alias,"config":str(path.resolve()),"binding":binding,
                        "profiles":account_profiles(settings),
                        "input":{"mode":execution_mode(settings["device"]),
                                 "generation":mode_generation(settings["device"])}})
    return {"mode":mode,"targets":targets}


def stored(raw):
    if not isinstance(raw,dict) or set(raw)!={"mode","targets"} or not isinstance(raw["targets"],list):
        raise RequestError("开发板设备绑定不完整。")
    rows=raw["targets"]
    for t in rows:
        if (not isinstance(t,dict) or set(t) not in ({"alias","config","binding","profiles"},
                                                     {"alias","config","binding","profiles","input"})):
            raise RequestError("开发板设备绑定不完整。")
        if not isinstance(t["config"],str) or not Path(t["config"]).is_absolute():
            raise RequestError("开发板设备配置不完整。")
        b=t["binding"]
        if not isinstance(b,dict) or set(b)!={"device_id","revision","stable"} or b["stable"] is not True or any(not isinstance(b[k],str) or not b[k] for k in ("device_id","revision")):
            raise RequestError("手机身份未确认。")
        if (not isinstance(t["profiles"],dict) or set(t["profiles"])!={"wechat","xhs","douyin"}
                or any(not isinstance(v,str) for v in t["profiles"].values())):
            raise RequestError("手机应用账号配置不完整。")
        if "input" in t:
            from .device.input_port import ADB_COMPAT, HARDWARE
            scope=t["input"]
            if (type(scope) is not dict or set(scope)!={"mode","generation"}
                    or type(scope["mode"]) is not str or scope["mode"] not in {ADB_COMPAT,HARDWARE}
                    or type(scope["generation"]) is not int or scope["generation"]<1):
                raise RequestError("手机控制模式绑定不完整。")
    selection({"mode":raw["mode"],"targets":[t["alias"] for t in rows]})
    if len({t["binding"]["device_id"] for t in rows})!=len(rows):
        raise RequestError("不能重复选择同一实体手机。")
    return deepcopy(raw)


def public(raw):
    return {"mode":raw["mode"],"targets":[t["alias"] for t in raw["targets"]]}


def public_profile(profile):
    out={k:v for k,v in profile.items() if k!="routing"}
    if "routing" in profile:
        out["routing"]=public(profile["routing"])
        out["requires_rebind"]=any("input" not in target for target in profile["routing"]["targets"])
    return out


def batch_marker(work,batch_id):
    if not isinstance(batch_id,str) or not re.fullmatch(r"[a-f0-9]{32}",batch_id):
        raise RequestError("按键批次标识不正确。")
    return Path(work)/".local"/"board-batches"/(batch_id+".stop")


def request_stop(work,batch_id):
    marker=batch_marker(work,batch_id)
    marker.parent.mkdir(parents=True,exist_ok=True)
    marker.touch(exist_ok=True)


class BatchStop:
    """Physical stop and the console's exact-batch marker."""
    def __init__(self,parent,marker):
        self.parent=parent;self.marker=marker

    def is_set(self):
        return self.parent.is_set() or self.marker.exists()


class ChildStop:
    """Each run's StopSignal may set its event; only the board owns the parent."""
    def __init__(self,parent):
        self.parent=parent;self.local=Event()

    def set(self):
        self.local.set()

    def is_set(self):
        return self.local.is_set() or self.parent.is_set()

    def wait(self,seconds):
        deadline=time.monotonic()+max(0,seconds)
        while not self.is_set():
            remaining=deadline-time.monotonic()
            if remaining<=0:break
            self.local.wait(min(.05,remaining))
        return self.is_set()


TERMINAL={"completed","partial","failed","interrupted","not_started"}


def aggregate(rows,cancelled=False):
    states=[row.get("status") for row in rows]
    if not states or any(s not in TERMINAL for s in states):return None
    if all(s=="completed" for s in states):return "completed"
    if cancelled or any(row.get("reason")=="stopped" for row in rows) or all(s=="interrupted" for s in states):return "interrupted"
    if any(s in {"completed","partial","interrupted"} for s in states):return "partial"
    return "failed"


class Dispatch:
    """One press owns exactly its original children and one stop signal."""
    def __init__(self,work,routing,run_id):
        self.work=work
        self.batch_id=run_id
        self.marker=batch_marker(work,run_id)
        self.stop_source=None
        self.routing=stored(routing)
        self.lock=Lock()
        self.rows=[{"device":t["alias"],"run_id":run_id if i==0 else uuid4().hex,"status":"waiting"}
                   for i,t in enumerate(self.routing["targets"])]

    def update(self,i,**values):
        with self.lock:self.rows[i].update(values)

    def state(self):
        with self.lock:return [dict(row) for row in self.rows]

    def stopping(self):
        return bool(self.stop_source and self.stop_source.is_set())

    def run(self,choice,stop,launcher=None):
        self.stop_source=BatchStop(stop,self.marker)
        try:return self._run(choice,self.stop_source,launcher)
        finally:
            try:self.marker.unlink(missing_ok=True)
            except OSError:pass  # cleanup failure never changes a completed batch outcome

    def _run(self,choice,stop,launcher=None):
        from . import entry, live, runtime
        from .board_profiles import launch_settings
        runner=launcher or entry.launch
        options=launch_settings(self.work,choice)  # one immutable template selection for this press
        def execute(i,target):
            if stop.is_set():
                self.update(i,status="not_started",reason="stopped");return
            try:
                config=Path(target["config"])
                current,_,_=live.binding(config,target["alias"])
                from .device.input_port import execution_mode, mode_generation
                scope={"mode":execution_mode(current["device"]),"generation":mode_generation(current["device"])}
                if (current["_binding"]!=target["binding"] or account_profiles(current)!=target["profiles"]
                        or target.get("input")!=scope):
                    self.update(i,status="not_started",reason="binding_changed");return
                if stop.is_set():
                    self.update(i,status="not_started",reason="stopped");return
                self.update(i,status="running")
                child_stop=ChildStop(stop)
                result=runner(self.work,**deepcopy(options),config=config,device=target["alias"],
                              reserved_id=self.rows[i]["run_id"],stop=child_stop,expected_binding=target["binding"],
                              expected_profiles=target["profiles"],expected_input=target["input"])
                data={"status":result.get("status","failed")}
                if result.get("run_id"):data["run_id"]=result["run_id"]
                if result.get("error"):data["reason"]=result["error"]
                self.update(i,**data)
            except runtime.DeviceMismatch:
                self.update(i,status="not_started",reason="binding_changed")
            except Exception as exc:
                self.update(i,status="failed",reason=type(exc).__name__)
        with ThreadPoolExecutor(max_workers=min(MAX_PARALLEL,len(self.rows))) as pool:
            jobs=[pool.submit(execute,i,t) for i,t in enumerate(self.routing["targets"])]
            for job in jobs:job.result()
        rows=self.state()
        return {"status":aggregate(rows,stop.is_set()),"run_id":rows[0]["run_id"],
                "routing_mode":self.routing["mode"],"children":rows}
