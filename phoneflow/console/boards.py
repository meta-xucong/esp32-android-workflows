"""Console settings and status for physical buttons only."""
import tomllib
from threading import Lock

from .. import board_profiles as profiles, board_status,board_routing
from ..templates import RequestError,device_catalog


def configured_details(configs):
    """One physical board maps to one phone. Never disclose raw ports."""
    candidates=[]
    for path in configs:
        try:
            local=tomllib.loads(path.read_text(encoding="utf-8"));options=local.get("trigger",{})
            if options.get("enabled") is False or not options.get("port") or options.get("workflow") not in profiles.PRESETS:continue
            device=local.get("device",{})
            candidates.append((profiles.trigger_id(options),options["port"],options["workflow"],
                               device.get("label") or device.get("alias") or "手机"))
        except (OSError, ValueError, AttributeError, TypeError):
            continue
    ids={};ports={}
    for ident,port,_,_ in candidates:
        ids[ident]=ids.get(ident,0)+1;ports[port]=ports.get(port,0)+1
    wires={};assignments={};errors=[]
    for ident,port,workflow,label in candidates:
        if ids[ident]>1 or ports[port]>1:
            errors.append({"board":ident,"phone":label,"message":"开发板标识或连接重复，不能用于多个手机配置"})
            continue
        wires[ident]=workflow;assignments[ident]=label
    return wires,assignments,errors


def configured(configs):
    return configured_details(configs)[0]


class Boards:
    def __init__(self, work, configs=()):
        self.work = work
        configs=tuple(configs)
        self.devices,self.metadata,_=device_catalog(configs)
        self.wires,self.assignments,self.errors=configured_details(configs)
        self.anchors={}
        for alias,(path,_) in self.devices.items():
            trigger=tomllib.loads(path.read_text(encoding="utf8")).get("trigger",{})
            uid=profiles.trigger_id(trigger)
            if uid in self.wires and trigger.get("enabled") is not False and trigger.get("port"):self.anchors[uid]=alias
        self.profiles = profiles.Profiles(work)
        self.lock = Lock()

    def overview(self):
        data = board_status.overview(self.work)
        data["states"] = [s for s in data["states"] if s["channel"] == "serial" and s["mode"] == "adb"]
        data["profiles"] = [p for p in data["profiles"] if not p["id"].startswith("trial-") or p["id"] in self.wires]
        return dict(data, wires=self.wires, assignments=self.assignments, board_errors=self.errors, board_anchors=self.anchors, phones=[{"alias":alias,"label":info["label"]} for alias,info in self.metadata.items()], defaults=profiles.DEFAULT_SLOTS, double_ms=profiles.DEFAULT_MS)

    def change(self, action, body):
        if not isinstance(body, dict):
            raise RequestError("请使用开发板配置表单。")
        uid = profiles.board_id(body.get("id"))
        with self.lock:
            if action=="board-stop-batch":
                if set(body)!={"id","batch_id"}:raise RequestError("请选择当前按键批次。")
                state=next((s for s in self.overview()["states"] if s["id"]==uid),None)
                if (not state or not state.get("batch_active") or state.get("batch_id")!=body["batch_id"] or not any(
                        c.get("status") in {"waiting","running","stop_requested"} for c in state.get("children",[]))):
                    raise RequestError("这一批任务已结束或已更换，请刷新。")
                board_routing.request_stop(self.work,body["batch_id"])
                return {"id":uid,"status":"stop_requested"}
            if action not in ("board-create", "board-save", "board-remove"):
                raise RequestError("未知开发板操作。")
            payload=dict(body)
            if action!="board-remove" and "routing" in payload:
                if uid not in self.anchors:raise RequestError("请先配置此实体按键的连接。")
                routing=board_routing.capture(payload["routing"],self.devices)
                for target in routing["targets"]:
                    info=self.metadata[target["alias"]]
                    configured={"wechat":"main","xhs":"current","douyin":"current",**info["profiles"]}
                    if target["binding"]!=info["identity"] or target["profiles"]!=configured:
                        raise RequestError("选定手机的身份或账号已变更，请重新打开控制台再绑定。")
                payload["routing"]=routing
            self.profiles.save(payload, remove=action == "board-remove", create=action == "board-create")
            return {"id": uid}
