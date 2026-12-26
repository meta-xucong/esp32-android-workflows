"""Desktop commands backed by the existing workflow, archive and task APIs."""
import json
import os
import sqlite3
import tomllib
from contextlib import closing
from pathlib import Path
from threading import Lock, Thread
from uuid import uuid4

from .. import archive, entry, quality, repair, tasks
from ..storage import open_store
from ..templates import device_catalog, profile_overrides
from ..resident_keepalive import CONFIG_ERRORS, Resident
from .access import Access
from .catalog import (NAMES, EXTRA, DEFAULTS, RANGES, RequestError, Templates,
                      copied, devices, launch_options, normalize, text)

ACTIVE = {"running", "stop_requested"}
KNOWN = {**NAMES, **EXTRA, "wechat_inbox_scan": "微信未读扫描", "wechat_inbox_context": "微信会话读取"}
ERRORS = {
    "DeviceMismatch": "手机、账号或控制方式已改变，原记录仍保留。请核对设置后继续，或新建读取任务。",
    "DeviceNotConfigured": "手机设置不可用，请检查本机配置。",
    "AlreadyRunning": "任务已在执行。", "LookupError": "没有可操作的目标，已保留原有结果。",
    "PermissionError": "无法写入，请关闭占用文件的程序或检查工作目录。",
    "OperationalError": "本地任务库正忙，请稍后重试。",
    "NoObservations": "尚无可导出的采集数据。",
}


def description(exc):
    if isinstance(exc, RequestError):
        return str(exc)
    kind = type(exc).__name__
    return ERRORS.get(kind, "这次操作没完成。请稍后再试，其他任务不受影响。")


def display(row, keyword):
    name = KNOWN.get(row["workflow"], "其他任务")
    state = row["status"]
    if state == "completed" and row.get("posts") == 0 and not row.get("saved_posts") and row["workflow"] not in (
            "open_primary_wechat", "douyin_feed", "douyin_interests"):
        state = "empty"
    return {**{k: row[k] for k in ("run_id", "workflow", "created_at", "device", "mode", "status",
                                   "rows", "comments", "posts", "gaps", "saved_posts", "collect_limit", "comment_limit") if k in row},
            "label": name, "title": keyword or name,
            "state": "partial" if state == "completed" and row.get("gaps") else state,
            "has_data": state != "empty" and bool(row.get("saved_posts") or row.get("posts") or row.get("rows") or row.get("path"))}


class Console:
    def __init__(self, work, configs=()):
        from .boards import Boards
        self.work = work.resolve()
        configs = tuple(configs)
        self.devices,self.device_metadata,self.device_errors=device_catalog(configs)
        self.device_labels={alias:info["label"] for alias,info in self.device_metadata.items()}
        self.access=Access(self.devices, identities={alias:info["identity"] for alias,info in self.device_metadata.items()},
                           profiles={alias:info["profiles"] for alias,info in self.device_metadata.items()},
                           input_modes={alias:info["input_mode"] for alias,info in self.device_metadata.items()},
                           input_generations={alias:info["input_generation"] for alias,info in self.device_metadata.items()})
        from .session_unlock import SessionUnlocks
        self.session_unlocks=SessionUnlocks()
        from .device_unlock import DeviceUnlocks
        self.access.device_unlocks=DeviceUnlocks(self.work)
        self.unlock_broker_url=None
        self.keepalive = Resident(self.work)
        self.board_panel = Boards(self.work, [path for path,_ in self.devices.values()])
        self.templates = Templates(self.work)
        self.lock = Lock()
        self.busy = {}
        self.social_jobs = {}
        self.social_last = {}
        self.failures = {}
        self.files = {}
        with open_store(self.work):
            pass
        from ..assistant.reply_context import pause_legacy_plans
        pause_legacy_plans(self.work)

    def device_info(self, alias, *, include_defaults=False):
        out={k:v for k,v in self.device_metadata[alias].items() if k!="identity" and (include_defaults or k!="defaults")}
        from ..assistant import reply_context
        try:
            b=reply_context.for_alias(self,alias)
            out.update(reply_profile=b["profile_name"],ai_binding_state="ready",knowledge_scope=b["knowledge_scope"])
        except (LookupError,ValueError,OSError,RequestError):
            out.update(reply_profile=None,ai_binding_state="unconfigured",knowledge_scope=None)
        return out

    def keepalive_states(self):
        return {alias: self.keepalive.status(config, alias) for alias, (config, _) in self.devices.items()}

    def toggle_keepalive(self, body):
        alias, enabled = body.get("device"), body.get("enabled")
        if not isinstance(alias, str) or alias not in self.devices or type(enabled) is not bool:
            raise RequestError("请选择手机并指定开启或关闭。")
        try:
            if enabled:self.access.binding(alias)
            return self.keepalive.toggle(self.devices[alias][0], alias, enabled)
        except CONFIG_ERRORS:
            raise RequestError("这台手机没有可用的无线配对配置。") from None

    def options(self):
        defaults = {k: {n: "" if n in ("keyword", "creator", "include") else v for n, v in params.items()}
                    for k, params in DEFAULTS.items()}
        return {"names": NAMES, "defaults": defaults, "ranges": RANGES, "assistant": True,
                "devices": [self.device_info(k,include_defaults=True) for k in self.devices], "device_errors":self.device_errors,
                "templates": self.templates.read()}

    def boards(self):
        return self.board_panel.overview()

    def history(self, before=None):
        # Page through the same database as CLI tasks. Never send a snapshot to the browser.
        cursor, answer = before, []
        while True:
            page = archive.history(self.work, before=cursor, limit=50)["runs"]
            if not page:
                return {"runs": answer, "next": None}
            ids = [r["run_id"] for r in page]
            with closing(sqlite3.connect(self.work / ".local/runs.sqlite3", timeout=3)) as db:
                topics = {rid: (topic, cap, limit) for rid, topic, cap, limit in db.execute("""
                    SELECT run_id, coalesce(json_extract(snapshot,'$.flow.params.keyword'),
                                           json_extract(snapshot,'$.flow.params.creator'),
                                           json_extract(snapshot,'$.flow.params.include'),
                                           json_extract(snapshot,'$.repair.base.keyword')),
                           json_extract(snapshot,'$.flow.params.collect_limit'),
                           json_extract(snapshot,'$.flow.params.comment_limit')
                      FROM runs WHERE run_id IN (SELECT value FROM json_each(?))
                      AND json_type(snapshot,'$.permit_digest') IS NULL
                    """, (json.dumps(ids),))}
            for item in page:
                rid = item["run_id"]
                if item["mode"] == "adb" and rid in topics and item["workflow"] in KNOWN:
                    topic, cap, limit = topics[rid]
                    if limit:
                        item["comment_limit"] = limit
                    if cap is not None:
                        item["collect_limit"] = cap
                    answer.append({**display(item,topic),"device_label":self.device_labels.get(item.get("device"),item.get("device"))})
                    if len(answer) == 50:
                        return {"runs": answer, "next": rid}
            if len(page) < 50:
                return {"runs": answer, "next": None}
            cursor = ids[-1]

    def _load(self, rid):
        with open_store(self.work) as store:
            snapshot = store.snapshot(rid)
            if snapshot.get("mode") != "adb" or snapshot["flow"]["name"] not in KNOWN or "permit_digest" in snapshot:
                raise RequestError("此任务不在控制台的只读范围内。")
            info = next(tasks.records(store, self.work, rid))[0]
            created, updated = store.db.execute("SELECT created_at,updated_at FROM runs WHERE run_id=?",
                                                (rid,)).fetchone()
            info.update(mode="adb", device=snapshot["device"],
                        created_at=created, updated_at=updated)
            return info, snapshot

    def detail(self, rid):
        with self.lock:
            failure = self.failures.get(rid)
            pending = next((dict(v) for v in self.busy.values() if v["run_id"] == rid), None)
        try:
            info, snapshot = self._load(rid)
        except LookupError:
            if failure:
                raise RequestError(failure) from None
            if pending:
                return {"waiting": True, **pending}
            raise RequestError("任务已不在当前工作区。") from None
        try:
            form = copied(snapshot)
        except (KeyError, ValueError, StopIteration, IndexError, RequestError):
            form = None
        collected, columns, parent = [], {}, snapshot.get("source_run_id")
        try:
            saved = archive.snapshot(self.work, rid)
        except archive.NoObservations:
            saved = None
        if saved:
            if "coverage" in saved["data"]:
                columns["coverage"] = saved["data"]["coverage"]
            decisions = {(i["platform"], str(i["ref"])): i.get("decision") for i in saved.get("detail", [])}
            for note in quality.notes(saved["data"]):
                item = {k: note[k] for k in ("title", "keyword", "platform", "ref", "author_name",
                                             "author_ref", "likes", "comments_total", "gaps", "pinned",
                                             "ranked_by", "interest_hits", "sample_requested",
                                             "comment_limit", "comment_stop", "comment_scope", "read") if k in note}
                from ..adapters.cards import addressable
                item["interaction_available"] = bool(snapshot.get("mode") == "adb" and "permit_digest" not in snapshot
                    and addressable(note))
                if note.get("comment_limit") or note.get("comment_scope"):
                    from ..comment_sampling import stop_label
                    item["comment_reason"] = stop_label(note, len(note["comments"]))
                decision = decisions.get((item["platform"], str(item["ref"])))
                item["decision"] = repair.LABELS.get(decision, "")
                item["eligible"] = bool(quality.repairable_issues(item["gaps"]) and decision in (None, "pending", "budget")
                                        and "interest_hits" not in item)
                item["comments"] = [{k: r[k] for k in ("id", "text", "likes", "sample_origin",
                                     "commenter_name", "commenter_ref", "reply_to", "parent_id") if k in r}
                                    for r in note["comments"]]
                collected.append(item)
            if saved.get("style") == "feedback":
                from ..feedback import analyse, load
                rules = load()
                for post in collected:
                    for comment in post["comments"]:
                        state, topics = analyse(comment.get("text", ""), rules)
                        comment.update(opinion=state, topics=[t["topic"] for t in topics],
                                       evidence=" · ".join(dict.fromkeys(t["hits"] for t in topics if t["hits"])),
                                       negators=" · ".join(dict.fromkeys(t["negators"] for t in topics if t["negators"])))
            columns.update(saved.get("repair", {}))
            info["gaps"] = sum(bool(n["gaps"]) for n in collected)
            if collected:
                # An in-progress or paused task may not have a final report yet.
                info.update(posts=len(collected), comments=sum(len(n["comments"]) for n in collected))
        keyword = (saved or {}).get("keyword") or snapshot["flow"].get("params", {}).get("keyword")
        row = {**display(info, keyword),"device_label":self.device_labels.get(info["device"],info["device"])}
        with open_store(self.work) as store:
            history_resume_ready,repair_ready=self._history_readiness(store,snapshot,{n["platform"] for n in collected if n["eligible"]})
            for item in collected:
                item["eligible"]=item["eligible"] and repair_ready.get(item["platform"],False)
            events = [dict(action=act, status=s, count=n) for act, s, n in store.db.execute(
                "SELECT action,status,count(*) FROM steps WHERE run_id=? GROUP BY action,status ORDER BY min(rowid)",
                (rid,))]
        return {**row, "updated_at": info["updated_at"], "items": collected, "form": form, "parent": parent,
                "history_resume_ready":history_resume_ready,
                "available": saved is not None, "events": events, "feedback": (saved or {}).get("style") == "feedback",
                "added": columns.get("added"), "visited": info.get("visited"),
                "coverage": columns.get("coverage"), "has_draft": bool(info.get("draft_path")),
                **{k: info[k] for k in ("matched", "excluded", "passed", "collected", "with_comments",
                                        "shortfall") if k in info},
                "reason": failure or info.get("reason") or info.get("error") or next(iter(info.get("errors", {})), None)}

    def _history_readiness(self,store,snapshot,platforms):
        """Pure local metadata; one scope check per eligible platform, no device probe."""
        from .. import live,runtime
        from ..board_routing import account_profiles
        from ..device.input_port import execution_mode,mode_generation
        alias=snapshot.get("device")
        try:
            config=self.access.binding(alias,read_only=True)["config"]
            current,_,_=live.binding(config,alias)
            accounts=account_profiles(current)
            scope={"mode":execution_mode(current["device"]),"generation":mode_generation(current["device"])}
        except (OSError,ValueError,KeyError,RequestError,live.DeviceNotConfigured,runtime.DeviceMismatch):
            return False,{}
        def ready(apps=None):
            try:
                runtime.check_history_chain(store,snapshot,current["_binding"],accounts,scope,alias,apps)
                return True
            except runtime.DeviceMismatch:return False
        return ready(),{p:ready({p}) for p in platforms if p in {"xhs","douyin"}}

    def _enqueue(self, rid, alias, callback, original=None):
        with self.lock:
            if alias in self.busy:
                raise RequestError("这台手机已有任务在运行。请先等它完成，或到“我的任务”停止当前任务。")
            self.busy[alias] = {"run_id": rid, "device": alias,"device_label":self.device_labels.get(alias,alias)}
            self.failures.pop(rid, None)

        def run():
            try:
                result = callback(identity)
                if result.get("run_id") != rid:
                    raise RequestError("没有可以补看的新作品，原报告已保留。")
            except Exception as exc:
                with self.lock:
                    if len(self.failures) >= 32:
                        self.failures.pop(next(iter(self.failures)))
                    self.failures[rid] = description(exc)
            finally:
                with self.lock:
                    self.busy.pop(alias, None)

        try:
            # No task, worker or durable record while waiting for the owner.
            identity = self.access.ready(alias, original)
            Thread(target=run, name="console-" + rid[:8], daemon=False).start()
        except BaseException:
            with self.lock:
                self.busy.pop(alias, None)
            raise
        return {"run_id": rid}

    def start(self, body):
        alias=body.get("device")
        opts=self.access.binding(alias)
        settings=tomllib.loads(opts["config"].read_text(encoding="utf8"))
        form = normalize(body,profile_overrides(settings))
        params = body.get("params", {})
        for name in ("keyword", "creator"):
            if name in form["params"] and name not in params:
                raise RequestError("请填写要搜索的主题或博主昵称。")
        opts = launch_options(form)
        if set(body) - {"preset", "params", "device"}:
            raise RequestError("请重新打开任务表单。")
        opts.update(self.access.binding(alias))
        # Freeze the same account/mode scope used to build this admitted form.
        # Access.ready can finish before the worker thread starts; a config
        # edit in that gap must not be silently adopted by this task.
        from ..board_routing import account_profiles
        from ..device.input_port import execution_mode, mode_generation
        scope={"mode":execution_mode(settings["device"]),"generation":mode_generation(settings["device"])}
        accounts=account_profiles(settings)
        rid = uuid4().hex
        return self._enqueue(rid, alias, lambda identity: entry.launch(
            self.work, reserved_id=rid, expected_binding=identity, expected_profiles=accounts,
            expected_input=scope, **opts))

    def action(self, action, body):
        rid = text(body.get("run_id"), 100)
        info, snapshot = self._load(rid)
        state, alias = info["status"], info["device"]
        if action == "stop":
            if state not in ACTIVE:
                raise RequestError("任务已结束，列表已更新。")
            outcome = tasks.stop(self.work, rid, device=alias)
            if outcome["status"] not in {"stop_requested", "too_late", "not_running"}:
                raise RequestError("停止请求未登记，请刷新查看。")
            return {"run_id": rid, "status": outcome["status"]}
        if action == "export":
            fmt = body.get("format", "xlsx")
            if fmt not in ("xlsx", "json", "feedback") and not (fmt == "draft" and info["workflow"] == "weekly_feedback"):
                raise RequestError("请选择 Excel 或 JSON。")
            report = archive.export(self.work, rid, fmt=fmt)
            if report["status"] == "failed":
                raise RequestError(ERRORS.get(report.get("error"), "无法导出，请检查任务结果。"))
            path = archive_output(self.work, rid, report["path"])
            token = uuid4().hex
            with self.lock:
                if len(self.files) >= 64:
                    self.files.pop(next(iter(self.files)))
                self.files[token] = path
            return {"token": token, "name": path.name, "path": str(path)}
        if body.get("device") != alias:
            raise RequestError("请明确选择原设备，无法切换执行目标。")
        binding = self.access.binding(alias)
        resume_ok=action == "resume" and state == "interrupted" and info.get("workflow") not in {"wechat_inbox_scan","wechat_inbox_context"}
        repair_ok=action == "repair" and state in ("completed", "partial")
        if resume_ok or repair_ok:
            from .. import live, runtime
            from ..board_routing import account_profiles
            from ..device.input_port import execution_mode, mode_generation
            target=(text(body.get("platform"),20),text(body.get("ref"),512)) if repair_ok else None
            if target and target[0] not in {"xhs","douyin"}:raise RequestError("请选择原作品所在的平台。")
            try:
                current,_,_=live.binding(binding["config"],alias)
                accounts=account_profiles(current)
                scope={"mode":execution_mode(current["device"]),"generation":mode_generation(current["device"])}
                with open_store(self.work) as store:
                    runtime.check_history_chain(store,snapshot,current["_binding"],accounts,scope,alias,{target[0]} if target else None)
            except (OSError,ValueError,KeyError,live.DeviceNotConfigured,runtime.DeviceMismatch):
                raise RequestError("旧任务的手机、账号或控制方式无法核对。原记录仍可查看和导出，请新建读取任务。") from None
            if resume_ok:
                return self._enqueue(rid, alias, lambda identity: entry.launch(
                    self.work, run_id=rid, expected_binding=identity, expected_profiles=accounts, expected_input=scope, **binding), snapshot)
            child = uuid4().hex
            return self._enqueue(child, alias, lambda identity: repair.start(
                self.work, rid, limit=1, only_target=target, screens=3, reserved_id=child,
                expected_binding=identity, expected_profiles=accounts, expected_input=scope, **binding), snapshot)
        raise RequestError("任务状态已变化，请刷新后再操作。")

    def file(self, token, *, launch=False):
        with self.lock:
            path = self.files.get(token)
        if not path or not path.is_file() or path.resolve() != path:
            raise RequestError("当前文件已不可用，请重新导出。")
        if launch:
            if os.name != "nt":
                raise RequestError("请使用下载按钮打开报告。")
            os.startfile(str(path))
        return path


def archive_output(work, rid, name):
    path = Path(name).resolve()
    if (not path.is_relative_to(work / "outputs" / rid / "exports")
            or path.suffix not in (".xlsx", ".json") and path.name != "weekly.txt"):
        raise RequestError("无法打开这个输出文件。")
    return path
