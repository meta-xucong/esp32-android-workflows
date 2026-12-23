"""Console settings and status for physical buttons only."""
import tomllib
from threading import Lock

from .. import board_profiles as profiles, board_status
from ..templates import RequestError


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
        self.wires,self.assignments,self.errors=configured_details(configs)
        self.profiles = profiles.Profiles(work)
        self.lock = Lock()

    def overview(self):
        data = board_status.overview(self.work)
        data["states"] = [s for s in data["states"] if s["channel"] == "serial" and s["mode"] == "adb"]
        data["profiles"] = [p for p in data["profiles"] if not p["id"].startswith("trial-") or p["id"] in self.wires]
        return dict(data, wires=self.wires, assignments=self.assignments, board_errors=self.errors, defaults=profiles.DEFAULT_SLOTS, double_ms=profiles.DEFAULT_MS)

    def change(self, action, body):
        if not isinstance(body, dict):
            raise RequestError("请使用开发板配置表单。")
        uid = profiles.board_id(body.get("id"))
        with self.lock:
            if action not in ("board-create", "board-save", "board-remove"):
                raise RequestError("未知开发板操作。")
            self.profiles.save(body, remove=action == "board-remove", create=action == "board-create")
            return {"id": uid}
