"""Shared parameter templates for the local console, CLI and explicitly assigned queues."""
import json
import tomllib
from pathlib import Path
from threading import RLock
from uuid import uuid4

from . import entry, tasks, workflows

ROOT = Path(__file__).resolve().parents[1]
NAMES = {
    "cross_platform_review": "双平台调研", "xhs_note_review": "小红书调研",
    "weekly_feedback": "双平台反馈周报",
    "xhs_feedback": "小红书评价分析",
    "douyin_interests": "抖音兴趣浏览", "douyin_creator": "抖音博主作品",
    "douyin_feedback": "抖音评价分析", "cross_platform_feedback": "双平台评价分析",
    "douyin_review": "抖音调研", "xhs_visible_posts": "小红书热门作品",
    "douyin_feed": "抖音限量浏览", "bounded_review": "限量调研与补采",
    "open_primary_wechat": "打开主微信",
}
SOURCES = {"cross_platform_review": ["xhs", "douyin"], "xhs_note_review": ["xhs"],
           "douyin_review": ["douyin"]}
EXTRA = {"batch_review": "多关键词调研", "repair_gaps": "定向补采", "recollect_post": "单篇重采"}
RANGES = {"comment_limit": (-1, 10000), "posts": (1, 100), "screens": (1, 60), "comment_screens": (1, 60),
          "repair_limit": (0, 100), "reserve_s": (0, 7200), "draft": (0, 1),
          "hit_ms": (0, 60000), "miss_ms": (0, 60000), "collect_limit": (0, 100),
          "threads": (0, 12), "min_likes": (0, 1000000000),
          "first_screens": (1, 60), "extra_screens": (1, 60), "dwell_ms": (100, 60000),
          "seconds": (0, 7200), "count": (1, 1000), "budget_s": (0, 7200)}
DEFAULTS = {name: dict(workflows.load(entry.EXAMPLES / entry.PRESETS[name]).get("params", {}))
            for name in NAMES}
for key in SOURCES:
    DEFAULTS[key]["budget_s"] = 0


class RequestError(Exception):
    """Safe to display to the local user."""


def text(value, max_len, *, optional=False):
    if not isinstance(value, str) or len(value) > max_len or (not optional and not value.strip()):
        raise RequestError("请填写有效的名称或关键词。")
    return value.strip()


def normalize(raw, overrides=None):
    key = raw.get("preset")
    if not isinstance(key, str) or key not in NAMES:
        raise RequestError("请重新选择一个只读模板。")
    params = raw.get("params", {})
    if not isinstance(params, dict) or set(params) - DEFAULTS[key].keys():
        raise RequestError("模板字段已变化，请重新选择。")
    values = {**DEFAULTS[key], **(overrides or {}).get(key, {}), **params}
    for name, value in values.items():
        if name in RANGES:
            lo, hi = RANGES[name]
            if name == "count" and key == "douyin_interests":
                lo = 0
            if name == "seconds" and key == "weekly_feedback":
                lo = 1
            if type(value) is not int or not lo <= value <= hi:
                if name == "comment_limit":
                    raise RequestError("每篇评论数请填 1 到 10000 之间的整数，或选择尽量采全。")
                raise RequestError(f"请输入 {lo} 到 {hi} 之间的整数。")
        else:
            values[name] = text(value, 256, optional=name in {"match", "include", "exclude", "account"})
    if key == "douyin_creator" and values["sort"] not in {"likes", "visible"}:
        raise RequestError("请选择页面顺序或点赞最多。")
    if key == "douyin_interests" and not (values["seconds"] or values["count"]):
        raise RequestError("条数和时限至少填写一项正数。")
    if key == "xhs_feedback":
        from .adapters.xhs_ranking import SORTS
        if values["sort"] not in SORTS:
            raise RequestError("请选择可用的排序方式。")
    if key in SOURCES:
        words = keywords(values)
        if not 1 <= len(words) <= 20:
            raise RequestError("每次可使用 1 至 20 个关键词。")
        values["keyword"] = "，".join(words)
    return {"preset": key, "params": values}


def keywords(values):
    raw = values["keyword"].replace("，", ",").replace("\n", ",")
    return list(dict.fromkeys(w.strip() for w in raw.split(",") if w.strip()))


def launch_options(form):
    preset, params = form["preset"], dict(form["params"])
    if preset in SOURCES:
        seconds = params.pop("budget_s")
        words = keywords(params)
        if len(words) > 1 or seconds:
            params.pop("keyword")
            return {"batch_plan": dict(params, keywords=words, platforms=SOURCES[preset],
                                       seconds=seconds or 180)}
    return {"preset": preset, "params": params}


def copied(snapshot):
    """Read public parameters only. A repair, publish or custom flow is not a template."""
    flow = snapshot["flow"]
    key = flow.get("name")
    if key == "batch_review":
        batch = snapshot["batch"]
        parts = batch["parts"]
        sources = {p["platform"] for p in parts}
        key = next(k for k, s in SOURCES.items() if set(s) == sources)
        p = parts[0]["params"]
        if any(any(part["params"][n] != p[n] for n in ("screens", "limit", "comment_screens"))
               for part in parts):
            return None
        if any(part["params"].get("comment_limit", 0) != p.get("comment_limit", 0) for part in parts):
            return None
        values = {"comment_limit": p.get("comment_limit", 0), "keyword": "，".join(dict.fromkeys(i["params"]["keyword"] for i in parts)),
                  "posts": p["limit"], "screens": p["screens"], "comment_screens": p["comment_screens"],
                  "budget_s": batch["seconds"]}
    elif key in NAMES and "permit_digest" not in snapshot:
        values = {k: v for k, v in flow.get("params", {}).items() if k in DEFAULTS[key]}
    else:
        return None
    return normalize({"preset": key, "params": values})


def profile_overrides(obj):
    """Validate only this profile's configured, supported preset fields."""
    configured=obj.get("presets", {})
    if not isinstance(configured,dict):raise ValueError("预设配置不是表")
    result={}
    for preset,values in configured.items():
        if preset not in DEFAULTS:continue  # CLI-only workflows have their own schema.
        if not isinstance(values,dict) or set(values)-DEFAULTS[preset].keys():
            raise ValueError("任务默认参数不完整或存在未知字段")
        normalized=normalize({"preset":preset,"params":values})["params"]
        result[preset]={key:normalized[key] for key in values}
    return result


def device_catalog(configs):
    """Reject duplicate aliases/physical routes together; keep unrelated phones available."""
    from .ownership import route
    from .device.android import bound_service
    from .device.input_port import execution_mode, mode_generation
    from .device.hardware_capabilities import status as hardware_status
    from .device.hardware_lab import lab_progress
    import re
    candidates=[];errors=[]
    def problem(path,message):
        errors.append({"profile":path.name,"message":message})
    for path in configs:
        try:
            obj=tomllib.loads(path.read_text(encoding="utf-8"))
            dev=obj.get("device",{})
            if not isinstance(dev,dict) or dev.get("driver") not in ("adb","cast"):
                raise ValueError("需要有效的手机配置")
            if dev["driver"]=="cast":
                from .device.cast_transport import validate
                try:validate(obj)
                except (KeyError,TypeError,AttributeError,ValueError):
                    raise ValueError("本地投屏和蓝牙绑定不完整") from None
            elif "cast_pin" in dev or "cast_host" in dev:
                raise ValueError("请先恢复完整的原手机配置")
            mode=execution_mode(dev)
            generation=mode_generation(dev)
            alias=dev.get("alias"); serial=dev.get("serial")
            if not isinstance(alias,str) or not alias.strip() or len(alias)>80 or alias!=alias.strip():
                raise ValueError("设备别名无效")
            if not isinstance(serial,str) or not serial.strip():raise ValueError("缺少连接信息")
            for key in ("usb_serial","wireless_service","device_id"):
                if key in dev and (not isinstance(dev[key],str) or not dev[key].strip()):
                    raise ValueError("设备绑定信息无效")
            _,service,lock,identity=route(dev)
            if not identity["stable"]:
                raise ValueError("旧式无线连接必须绑定物理序列号；不能仅凭 IP 操作手机")
            label=dev.get("label") or alias
            if not isinstance(label,str) or not label.strip() or len(label)>80:raise ValueError("设备显示名称无效")
            apps=obj.get("apps",{})
            if not isinstance(apps,dict):raise ValueError("应用配置无效")
            profiles={k:v["profile"] for k,v in apps.items() if k in {"wechat","xhs","douyin"} and isinstance(v,dict) and "profile" in v}
            if any(not isinstance(v,str) or not v.strip() or len(v)>100 for v in profiles.values()):
                raise ValueError("应用账号标识无效")
            reply_profile=dev.get("reply_profile")
            if reply_profile is not None and (not isinstance(reply_profile,str) or not reply_profile.strip() or len(reply_profile)>80):raise ValueError("人设名称无效")
            overrides=profile_overrides(obj)
            legacy=bool(re.search(r":\d+$",serial) and not service)
            transport="wireless" if service else "legacy_tcp" if legacy else "usb"
            claims={("alias",alias.casefold()),("identity",identity["device_id"]),("route",serial),("lock",lock)}
            if dev["driver"]=="cast":
                transport="cast"
                claims.add(("cast",dev["cast_pin"]))
            radio=obj.get("ble_navigation")
            if isinstance(radio,dict) and isinstance(radio.get("peer"),str):
                claims.add(("hid_peer",radio["peer"]))
            physical=dev.get("usb_serial") or (serial if not service and not legacy else None)
            if physical:claims.add(("physical",physical))
            if service:
                claims.add(("service",service))
                if match:=re.fullmatch(r"adb-([A-Za-z0-9]+)-[A-Za-z0-9]+",service):
                    claims.add(("physical",match[1]))
            candidates.append((path,alias,profiles,{"alias":alias,"label":label,"profiles":profiles,
                    "transport":transport,"esp32_configured":isinstance(radio,dict),"input_mode":mode,"input_generation":generation,"hardware_ready":False,"hardware_capabilities":hardware_status()["capabilities"] if mode=="hardware" else {},
                    "hardware_lab":lab_progress() if mode=="hardware" else None,"defaults":overrides,"reply_profile":reply_profile,"identity":identity},claims))
        except FileNotFoundError:
            problem(path,"配置文件不存在")
        except (OSError,ValueError,TypeError,AttributeError,RequestError) as exc:
            problem(path,str(exc) if isinstance(exc,(RequestError,ValueError)) and not isinstance(exc,tomllib.TOMLDecodeError) else "配置无法读取或格式无效")
    counts={}
    for _,_,_,_,claims in candidates:
        for claim in claims:counts[claim]=counts.get(claim,0)+1
    found={};meta={}
    for path,alias,profiles,info,claims in candidates:
        if any(counts[claim]>1 for claim in claims):
            problem(path,"设备别名、连接或物理身份重复，请只保留一个独立配置")
            continue
        found[alias]=(path,profiles);meta[alias]=info
    labels={}
    for info in meta.values():labels[info["label"]]=labels.get(info["label"],0)+1
    for alias,info in meta.items():
        if labels[info["label"]]>1:info["label"]+=f"（{alias}）"
    return found,meta,errors


def devices(configs):
    return device_catalog(configs)[0]


class Templates:
    def __init__(self, work):
        self.work = work
        self.path = work / ".local" / "console-templates.json"
        self.lock = RLock()

    def read(self):
        with self.lock:
            if not self.path.exists():
                return []
            return json.loads(self.path.read_text(encoding="utf-8"))

    def get(self, uid):
        for row in self.read():
            if row["id"] == uid:
                return {**normalize(row), "id": uid, "title": row["title"], "pinned": row.get("pinned", False)}
        raise RequestError("模板已不存在，请刷新。")

    def update(self, raw, *, remove=False):
        with self.lock, tasks.ownership(self.work, "template-edit"):
            rows = self.read()
            uid = raw.get("id")
            if (uid or remove) and not any(x["id"] == uid for x in rows):
                raise RequestError("模板已不存在，请刷新。")
            rows = [x for x in rows if x["id"] != uid]
            if not remove:
                form = normalize(raw)
                rows.insert(0, dict(form, id=uid or uuid4().hex, title=text(raw.get("title"), 40),
                                    pinned=raw.get("pinned") is True))
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temp = self.path.with_suffix(".tmp-" + uuid4().hex)
            try:
                temp.write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
                temp.replace(self.path)
            finally:
                temp.unlink(missing_ok=True)
            return rows


def configure(form, supplied):
    """Merge a partial override into one parameter set, never into the stored template."""
    current = form["params"]
    if not isinstance(supplied, dict) or set(supplied) - current.keys():
        raise RequestError("存在不属于该模板的参数。")
    return normalize({"preset": form["preset"], "params": entry.parameters(current, supplied)})


def command(args):
    library = Templates(args.work_dir)
    if args.operation == "list":
        return {"status": "ok", "templates": [{k: row[k] for k in ("id", "title", "preset")}
                                                 for row in library.read()]}
    if args.operation == "save":
        if args.id or not args.preset:
            raise RequestError("新建时请指定只读预设。")
        base = normalize({"preset": args.preset})
    else:
        if args.preset or not args.id:
            raise RequestError("请提供原模板编号。")
        base = library.get(args.id)
    options = configure(base, dict(pair.split("=", 1) for pair in args.param))
    if args.operation == "run":
        return entry.launch(args.work_dir, **launch_options(options), device=args.device, config=args.config)
    if args.operation == "show":
        return {"status": "ok", "template": base}
    title = args.title
    if args.operation == "edit":
        options.update(id=args.id, pinned=base["pinned"])
        title = title or base["title"]
    elif args.operation == "copy" and not title:
        title = base["title"][:35] + " · 副本"
    return {"status": "ok", "template": library.update(dict(options, title=title))[0]}


def split(work_dir, devices, spec, allowed):
    """Generate independent jobs before fleet freezing. Aliases come only from this plan."""
    if (not isinstance(spec, dict) or set(spec) - {"template_id", "preset", "params", "keywords", "allocation"}
            or ("preset" in spec) == ("template_id" in spec) or not isinstance(devices, dict) or not devices):
        raise ValueError("Specify one template or preset and the participating devices")
    base = (Templates(work_dir).get(spec["template_id"]) if "template_id" in spec
            else normalize({"preset": spec["preset"]}))
    if base["preset"] not in allowed or "keyword" not in base["params"]:
        raise ValueError("A keyword-enabled fleet preset is required")
    form = configure(base, spec.get("params", {}))
    words = spec.get("keywords", keywords(form["params"]))
    if not isinstance(words, list) or not words:
        raise ValueError("Expected a non-empty keyword list")
    words = list(dict.fromkeys(text(w, 256) for w in words))
    mode = spec.get("allocation", "distribute")
    aliases = list(devices)
    if mode not in {"distribute", "all"} or len(words) * (len(aliases) if mode == "all" else 1) > 10000:
        raise ValueError("Invalid split allocation or plan size")
    jobs = []
    for index, word in enumerate(words):
        options = launch_options(configure(form, {"keyword": word}))
        if "batch_plan" in options:
            options = {"batch": options["batch_plan"]}
        for alias in (aliases if mode == "all" else [aliases[index % len(aliases)]]):
            jobs.append({"device": alias, **options})
    return jobs
