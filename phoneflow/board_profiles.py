"""Opt-in board mappings. A board can only name local, read-only shortcuts."""
import json
import re
from uuid import uuid4

from . import tasks
from .catalog import presets_for
from .templates import NAMES, RequestError, Templates, launch_options, text

PRESETS = frozenset(presets_for("esp32"))
DEFAULT_SLOTS = ["douyin_feed", "cross_platform_review", "weekly_feedback"]
DEFAULT_MS = 350


def board_id(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,48}", value):
        raise RequestError("板卡标识可用 1 至 48 个英文字母、数字、短横线或下划线。")
    return value


def trigger_id(trigger):
    # Preserve older, unrestricted aliases for the wire and expose a safe UI key.
    uid = trigger.get("board_id") or "default"
    try:
        return board_id(uid)
    except RequestError:
        from .ownership import digest
        return "legacy-" + digest(uid)[:16]


def choices(work):
    result = {k: v for k, v in NAMES.items() if k in PRESETS}
    for row in Templates(work).read():
        if row.get("preset") in PRESETS:
            result["template:" + row["id"]] = row["title"]
    return result


def launch_settings(work, key):
    if key in PRESETS:
        return {"preset": key}
    if isinstance(key, str) and re.fullmatch(r"template:[a-f0-9]{32}", key):
        form = Templates(work).get(key.split(":", 1)[1])
        if form["preset"] in PRESETS:
            return launch_options(form)
    raise RequestError("按键只能选择已开放的只读任务。")


def normalize(raw, *, allowed=None):
    if (not isinstance(raw, dict) or set(raw) - {"id", "title", "enabled", "double_ms", "slots","routing"}
            or type(raw.get("enabled")) is not bool):
        raise RequestError("请使用开发板配置表单。")
    uid = board_id(raw.get("id"))
    delay = raw.get("double_ms", DEFAULT_MS)
    if type(delay) is not int or not 180 <= delay <= 650:
        raise RequestError("双击间隔范围为 180 到 650 毫秒。")
    slots = raw.get("slots")
    if (not isinstance(slots, list) or not 1 <= len(slots) <= 12
            or any(not isinstance(k, str) or (k not in PRESETS and not re.fullmatch(r"template:[a-f0-9]{32}", k))
                   or (allowed is not None and k not in allowed) for k in slots)):
        raise RequestError("请选择 1 至 12 个可用的只读预设或模板。")
    if len(set(slots)) != len(slots):
        raise RequestError("同一任务只需添加一次。")
    result=dict(id=uid,title=text(raw.get("title",uid),40),enabled=raw["enabled"],double_ms=delay,slots=list(slots))
    if "routing" in raw:
        from .board_routing import stored
        result["routing"]=stored(raw["routing"])
    return result


class Profiles:
    def __init__(self, work):
        self.work = work
        self.path = work / ".local" / "board-profiles.json"

    def read(self):
        if not self.path.exists():
            return {}
        return json.loads(self.path.read_text(encoding="utf-8"))

    def get(self, uid):
        raw = self.read().get(uid)
        return normalize(raw) if raw is not None else None

    def save(self, raw, *, remove=False, create=False):
        if not isinstance(raw, dict):
            raise RequestError("请使用开发板配置表单。")
        uid = board_id(raw.get("id"))
        with tasks.ownership(self.work, "board-profiles"):
            rows = self.read()
            if create and uid in rows:
                raise RequestError("板卡标识已存在，请在列表中编辑该开发板。")
            if remove:
                rows.pop(uid, None)
            else:
                updated=dict(raw)
                if "routing" not in updated and "routing" in rows.get(uid,{}):updated["routing"]=rows[uid]["routing"]
                rows[uid] = normalize(updated, allowed=choices(self.work))
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temp = self.path.with_suffix(".tmp-" + uuid4().hex)
            try:
                temp.write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
                temp.replace(self.path)
            finally:
                temp.unlink(missing_ok=True)
        return rows
