"""Durable bounded model plans; default local drafts, exact authorized sends only."""
from contextlib import closing,contextmanager
from datetime import datetime,timezone,timedelta
from dataclasses import asdict
from pathlib import Path
from uuid import uuid4
import json
import sqlite3
import time

from . import api,records,model,dispatch
from ..device.commands import PhoneCallActive,PhoneCallStateUnknown,PhoneOwnerActive,PhoneOwnerObserve

SCHEMA="""
CREATE TABLE IF NOT EXISTS plans(
 id TEXT PRIMARY KEY, spec TEXT NOT NULL, resource TEXT NOT NULL,
 enabled INTEGER NOT NULL DEFAULT 0, epoch INTEGER NOT NULL DEFAULT 0,
 due REAL, state TEXT NOT NULL DEFAULT 'paused', last_run TEXT);
CREATE TABLE IF NOT EXISTS occurrences(
 id TEXT PRIMARY KEY, plan TEXT NOT NULL, due REAL NOT NULL, epoch INTEGER NOT NULL,
 resource TEXT NOT NULL, status TEXT NOT NULL, lease REAL, used_items INTEGER NOT NULL DEFAULT 0,
 used_calls INTEGER NOT NULL DEFAULT 0, reason TEXT NOT NULL DEFAULT '',
 UNIQUE(plan,due),FOREIGN KEY(plan) REFERENCES plans(id));
CREATE TABLE IF NOT EXISTS card_position(
 plan TEXT PRIMARY KEY REFERENCES plans(id),epoch INTEGER NOT NULL, request TEXT NOT NULL,
 owner INTEGER NOT NULL,touch INTEGER NOT NULL,phase TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS public_wait_budget(
 plan TEXT PRIMARY KEY REFERENCES plans(id),calls INTEGER NOT NULL,items INTEGER NOT NULL,seconds REAL NOT NULL);
CREATE TABLE IF NOT EXISTS public_turns(
 resource TEXT PRIMARY KEY,source TEXT NOT NULL,source_epoch INTEGER NOT NULL,occurrence TEXT NOT NULL,
 target TEXT NOT NULL,target_epoch INTEGER NOT NULL,expires REAL NOT NULL,ticket TEXT);
CREATE TABLE IF NOT EXISTS goal_steps(
 occurrence TEXT NOT NULL, platform TEXT NOT NULL, step INTEGER NOT NULL,
 coverage TEXT NOT NULL DEFAULT 'unverified', processed INTEGER NOT NULL DEFAULT 0,
 drafted INTEGER NOT NULL DEFAULT 0, review INTEGER NOT NULL DEFAULT 0,
 parked INTEGER, PRIMARY KEY(occurrence,platform), UNIQUE(occurrence,step),
 FOREIGN KEY(occurrence) REFERENCES occurrences(id));
CREATE TABLE IF NOT EXISTS send_grants(
 id TEXT PRIMARY KEY,plan TEXT NOT NULL, occurrence TEXT NOT NULL, target TEXT NOT NULL,
 context_revision TEXT NOT NULL,status TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 1, UNIQUE(plan,target,context_revision));
CREATE TABLE IF NOT EXISTS wechat_service_events(
 plan TEXT NOT NULL,target TEXT NOT NULL,revision TEXT NOT NULL,kind TEXT NOT NULL,
 content TEXT NOT NULL, recorded REAL NOT NULL, grant_id TEXT,
 PRIMARY KEY(plan,target,revision,kind));
CREATE INDEX IF NOT EXISTS plan_due ON plans(enabled,due);
CREATE INDEX IF NOT EXISTS lease_active ON occurrences(status,resource,lease);
"""

class Cancelled(Exception):pass
class ScopeChanged(PermissionError):pass

DEVICE_WAIT_REASONS={
    "locked":"手机需要解锁，等待处理；尚未读取消息。",
    "sleeping":"手机仍在熄屏，等待恢复；尚未读取消息。",
    "offline":"手机未连接，等待重连；尚未读取消息。",
    "busy":"手机正忙，等待空闲；尚未读取消息。",
    "human":"人工使用 · 已暂停，等待空闲；保留待办。",
    "observe":"短暂停顿 · 正在观察；保留待办。",
    "call":"手机通话中，等待电话结束；保留待办。",
    "manual":"手机需要恢复正常解锁状态；尚未读取消息。",
    "lock_screen_unavailable":"系统锁屏界面暂无法确认；未输入密码，保留本次授权等待恢复。",
    "authorization_required":"尚未配置本机自动解锁密码或授权已失效；请在上方手机选项旁设置。",
    "unlock_failed":"正常解锁未成功确认；本次授权已撤销，不会再次输入密码。",
    "unlock_internal_error":"后台解锁检查发生异常，授权已撤销；未读取消息。",
    "unknown":"暂无法确认手机状态，等待恢复；尚未读取消息。",
}


def integer(value,low,high,name):
    if type(value) is not int or not low<=value<=high:raise ValueError(name+"超出范围")
    return value

def encode(value):return json.dumps(value,ensure_ascii=False,separators=(",",":"),sort_keys=True)

def params(obj,now,*,public=False,media=False):
    period=integer(obj.get("interval_minutes",15),1,1440,"间隔")*60
    lifespan=integer(obj.get("days",1),1,31,"计划有效天数")*86400
    start=integer(obj.get("window_start",0),0,1439,"开始时段")
    end=integer(obj.get("window_end",1440),1,1440,"结束时段")
    if start>=end:raise ValueError("执行时间窗口需要在同一天内")
    zone=integer(obj.get("offset_minutes",480),-720,840,"时区偏移")
    return {"interval_seconds":period,"start":now,"end":now+lifespan,"duration_seconds":lifespan,"activated_at":None,"window_start":start,"window_end":end,
            "offset_minutes":zone,"max_runs":integer(obj.get("max_runs",8),1,100,"最大运行次数"),
            "max_items":integer(obj.get("max_items",20),1,100,"每轮条目数"),
            "max_calls":integer(obj.get("max_calls",3),1,260 if public else 10,"每轮模型调用次数"),
            "seconds":integer(obj.get("seconds",90),10,1800 if public else 600 if media else 300,"每轮最长秒数")}

def until_stopped(spec):
    auto=spec.get("auto") or {}
    return (spec.get("kind")=="mobile_agent" and spec.get("platforms")==["xhs"]
            and auto.get("max_sends")=="until_stopped" and auto.get("decider")=="codex_session"
            and bool(auto.get("xhs_incoming")) and auto.get("targets")==[])


def run_seconds(spec,now):
    if until_stopped(spec):return spec["seconds"]
    return min(spec["seconds"],max(0,spec["end"]-now))


def public_spent(db,plan):
    row=db.execute("SELECT calls,items,seconds FROM public_wait_budget WHERE plan=?",(plan,)).fetchone()
    return tuple(row) if row else (0,0,0)


def public_wait(db,run,item,now):
    """Charge actual work across reconnects. Pure offline polling does not start a new round."""
    spec=run["spec"]
    calls,items,seconds=public_spent(db,run["plan"])
    completed=run.get("public_items",0)
    if item["used_calls"] or item["used_items"] or completed or run.get("public_actions") or run.get("public_resume"):
        calls+=item["used_calls"]
        items+=max(item["used_items"],completed)
        seconds+=max(0,now-run["public_started"])
        if calls>=spec["max_calls"] or items>=spec["max_items"] or seconds>=spec["seconds"]:
            return False
        db.execute("INSERT OR REPLACE INTO public_wait_budget VALUES(?,?,?,?)",(run["plan"],calls,items,seconds))
    return True


def attempt_limit(run,target,revision):
    # The exact on-screen draft can continue once without typing again.
    # Only the same unsent turn can consume the final continuation. The
    # normal policy, one-time publisher fence and grant CAS still apply.
    if run.get("_written_cast_editor")==(target,revision):
        spec=run.get("spec",{})
        if (spec.get("kind")=="mobile_agent" and spec.get("platforms")==["douyin"]
                and target in (spec.get("auto") or {}).get("media_targets",[])):return 3
    # One final in-place continuation for a proven unsent XHS draft only.
    item=run.get("_arrival")
    if item is not None and getattr(item,"resume_written",False):
        from .xhs_incoming import claimed
        if claimed(run,target,revision):return 3
    return 2


def inside(spec,t):
    if until_stopped(spec):return t>=spec["start"]
    local=datetime.fromtimestamp(t,timezone(timedelta(minutes=spec["offset_minutes"])))
    minute=local.hour*60+local.minute
    return spec["window_start"]<=minute<spec["window_end"] and t<=spec["end"]

def slot(spec,after):
    continuous=until_stopped(spec)
    if not continuous and after>spec["end"]:return None
    period=spec["interval_seconds"]
    first=spec["start"]
    # Keep anchored intervals instead of drifting after delayed workers.
    n=max(0,int((after-first)//period))
    t=first+n*period
    if t<after:t+=period
    if continuous:return t
    while t<=spec["end"]:
        if inside(spec,t):return t
        t+=period
    return None

@contextmanager
def database(work,write=False):
    folder=Path(work)/".local";folder.mkdir(parents=True,exist_ok=True)
    with closing(sqlite3.connect(folder/"assistant-plans.sqlite3",timeout=5)) as db:
        db.row_factory=sqlite3.Row
        db.executescript(SCHEMA)
        with db:
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            if "attempts" not in {r[1] for r in db.execute("PRAGMA table_info(send_grants)")}:
                db.execute("ALTER TABLE send_grants ADD COLUMN attempts INTEGER NOT NULL DEFAULT 1")
            yield db

def task_spec(work,task_id):
    with records.database(work) as db:
        row=records.job(db,task_id)
        summary=records.summary(db,task_id)
    if summary["kind"] not in {"post","comment"} or summary["phase"] not in {"discover","draft"} or summary["paused"]:
        raise ValueError("只支持已存在且尚未完成的公开内容分析或拟稿任务")
    source=row["source"]
    resource=encode([source["device"],source["origin"],source.get("profiles")])
    return {"kind":"assistant","task":task_id,"name":summary["goal"],"mode":summary["mode"],
            "device":summary["device"],"origin":source["origin"]},resource

class Scheduler:
    def __init__(self,work,clock=time.time,unlock_broker=None):
        from .thread_context import ThreadContext
        self.thread_context=ThreadContext()
        self.work=Path(work).resolve();self.clock=clock;self.unlock_broker=unlock_broker

    def create(self,obj):
        if not isinstance(obj,dict):raise ValueError("计划信息缺失")
        task,resource=task_spec(self.work,obj.get("task"))
        return self.create_spec(task,resource,obj)

    def create_mobile_agent(self,config,alias,platforms,obj,*,auto=None):
        from .mobile_agent import make_spec
        task,resource=make_spec(self.work,config,alias,platforms,auto=auto)
        return self.create_spec(task,resource,{"seconds":300,"max_calls":8,**obj})

    def create_spec(self,task,resource,obj):
        if task.get("kind")=="mobile_agent":
            from .mobile_agent import unchanged
            bound=unchanged(self.work,task)
            if resource!="mobile-agent/"+bound["physical_key"]:raise ScopeChanged()
        public=task.get("kind")=="public_review"
        if public:
            from .public_plan import unchanged
            unchanged(self.work,task)
            if resource!="mobile-agent/"+task["physical_key"]:raise ScopeChanged()
        task=dispatch.enroll(task)
        interactive_media=task.get("kind")=="mobile_agent" and bool(
            "test_card" in task or (task.get("auto") or {}).get("media_targets") or (task.get("auto") or {}).get("xhs_incoming"))
        now=int(self.clock()); spec={**task,**params(obj,now,public=public,media=interactive_media)}
        if until_stopped(spec):
            if set(obj)&{"minutes","days","max_runs","window_start","window_end"}:
                raise ValueError("持续值守不能同时设置截止时间或总轮数")
            spec.update(duration_seconds=None,end=None,max_runs=None)
        elif interactive_media and "minutes" in obj:
            duration=integer(obj["minutes"],1,1440,"值守分钟数")*60
            spec.update(duration_seconds=duration,end=now+duration)
        if "goal" in spec:
            from .goal_plan import validate
            validate(spec)
        ident=uuid4().hex
        with database(self.work,True) as db:
            for row in db.execute("SELECT id,spec,state,enabled FROM plans WHERE state NOT IN ('completed','expired','cancelled')"):
                old=json.loads(row["spec"])
                duplicate=(spec["kind"]==old["kind"] and (old["task"]==spec["task"] if spec["kind"]=="assistant"
                           else old["identity"]==spec["identity"] and (old.get("platforms")==spec.get("platforms") if spec["kind"] in {"mobile_agent","public_review"} else old["names"]==spec["names"])))
                # The switch-managed service must not be blocked by a saved
                # legacy paused draft plan. Enable below prevents concurrent
                # service and legacy plans for the same physical conversation scope.
                service_replacement=((spec.get("customer_service") and not old.get("customer_service"))
                                     or (spec.get("service_plan") and not old.get("service_plan")))
                if spec.get("kind")=="mobile_agent" and ("goal" in spec)!=("goal" in old):duplicate=False
                if (duplicate and row["state"]=="paused" and not row["enabled"]
                        and ("test_card" in spec)!=("test_card" in old)):duplicate=False
                if (duplicate and row["state"]=="paused" and not row["enabled"]
                        and dispatch.separate_inbox_versions(old,spec)
                        and not db.execute("SELECT 1 FROM occurrences WHERE plan=? AND status='running'",(row["id"],)).fetchone()):
                    continue
                if duplicate and not service_replacement:
                    raise ValueError("已有该内容的计划，请直接查看或暂停原计划")
            db.execute("INSERT INTO plans(id,spec,resource) VALUES(?,?,?)",(ident,encode(spec),resource))
        return self.get(ident)

    def _view(self,db,row):
        spec=json.loads(row["spec"])
        last=db.execute("SELECT status,reason,used_items,used_calls,due FROM occurrences WHERE id=?",
                        (row["last_run"],)).fetchone()
        return {"id":row["id"],"enabled":bool(row["enabled"]),"state":row["state"],"next":row["due"],
                **{k:spec[k] for k in ("kind","task","name","mode","device","end","interval_seconds","max_runs",
                                       "max_items","max_calls","seconds","offset_minutes","window_start","window_end")},
                **({"platforms":spec["platforms"],"service_plan":bool(spec.get("service_plan"))} if spec.get("kind")=="mobile_agent" else {}),
                **({"platforms":spec["platforms"],"review":spec["review"],"local_codex":spec.get("decider")=="codex_session"} if spec["kind"]=="public_review" else {}),
                "session_capable":dispatch.session_capable(spec),
                **({"goal":spec["goal"],"local_codex":spec.get("goal_decider")=="codex_session","goal_steps":[dict(x) for x in db.execute(
                    "SELECT platform,coverage,processed,drafted,review,parked FROM goal_steps WHERE occurrence=? ORDER BY step",(row["last_run"],))]} if "goal" in spec else {}),
                "auto":spec.get("auto"),"wake_on_due":bool(spec.get("wake_on_due",False)),"session_unlock":bool(spec.get("session_unlock",False)),"epoch":row["epoch"],
                "sent_attempts":db.execute("SELECT count(*) FROM send_grants WHERE plan=?",(row["id"],)).fetchone()[0],
                "send_status":dict(db.execute("SELECT status,count(*) FROM send_grants WHERE plan=? GROUP BY status",(row["id"],))),
                "last":dict(last) if last else None,
                "recent":[dict(r) for r in db.execute("SELECT status,reason,used_items,used_calls,due FROM occurrences WHERE plan=? ORDER BY due DESC LIMIT 8",(row["id"],))],
                "runs":db.execute("SELECT count(*) FROM occurrences WHERE plan=? AND status NOT IN ('missed','device_wait')",(row["id"],)).fetchone()[0]}

    def get(self,ident):
        with database(self.work) as db:
            row=db.execute("SELECT * FROM plans WHERE id=?",(ident,)).fetchone()
            if not row:raise LookupError("计划不存在")
            return self._view(db,row)

    def spec(self,ident):
        with database(self.work) as db:
            row=db.execute("SELECT spec FROM plans WHERE id=?",(ident,)).fetchone()
            if not row:raise LookupError("计划不存在")
            return json.loads(row["spec"])

    def list(self):
        with database(self.work) as db:
            return [self._view(db,row) for row in db.execute("SELECT * FROM plans ORDER BY rowid DESC")]

    def enable(self,ident,enabled,*,authorized=False,configuration=None,session_unlock=False):
        if type(enabled) is not bool or type(session_unlock) is not bool:raise ValueError("计划状态错误")
        now=self.clock()
        with database(self.work,True) as db:
            row=db.execute("SELECT * FROM plans WHERE id=?",(ident,)).fetchone()
            if not row:raise LookupError("计划不存在")
            if enabled and row["state"] in {"completed","expired","cancelled"}:raise ValueError("计划已结束，请新建计划")
            if enabled and not authorized:raise ValueError("请确认将指定内容与本次任务要求交给所选模型")
            if enabled and not row["enabled"]:
                spec=json.loads(row["spec"])
                if spec["kind"] in {"mobile_agent","wechat"}:
                    from .mobile_agent import conflicting, unchanged
                    if spec["kind"]=="mobile_agent":
                        unchanged(self.work,spec)
                        spec=dispatch.enroll(spec)
                    for other in db.execute("SELECT spec FROM plans p WHERE id<>? AND (enabled=1 OR EXISTS("
                            "SELECT 1 FROM occurrences o WHERE o.plan=p.id AND o.status='running' AND o.lease>?))",(ident,now)):
                        if conflicting(self.work,spec,json.loads(other["spec"])):
                            raise ValueError("This phone already has an enabled or stopping messaging plan")
                if spec["kind"]=="wechat":
                    for other in db.execute("SELECT spec FROM plans WHERE enabled=1 AND id<>?",(ident,)):
                        existing=json.loads(other["spec"])
                        if (existing.get("kind")=="wechat" and existing.get("identity")==spec["identity"]
                                and (spec.get("customer_service") or existing.get("customer_service"))):
                            raise ValueError("这台手机已有微信客服计划运行，请先关闭")
                # Bind each enabled plan to the exact model destination, not a mutable global default.
                if configuration is None:raise model.ModelUnavailable("尚未配置模型")
                if spec["kind"]=="wechat" and not configuration.allow_private:raise ValueError("请先明确允许将选定微信会话用于该模型拟稿")
                if spec["kind"]=="mobile_agent":
                    from .mobile_agent import SOCIAL
                    if ((spec.get("auto") or {}).get("decider")=="codex_session" or
                            spec.get("service_decider")=="codex_session") and configuration.provider!="harness":
                        raise ValueError("本机 Codex 需要本机交接配置")
                    if "goal" in spec and configuration.provider!="harness":raise ValueError("目标任务仅支持本机助手")
                    if "wechat" in spec["platforms"] and not configuration.allow_private:raise ValueError("请先明确允许微信私聊内容用于模型拟稿")
                    if any(p in SOCIAL for p in spec["platforms"]):model.require_social_private(configuration)
                if spec["kind"]=="public_review":
                    from .public_plan import authorize
                    configuration=authorize(self.work,spec,configuration)
                    spec=dispatch.enroll(spec)
                elif spec["kind"] not in {"wechat","mobile_agent"} and configuration.allow_private:
                    configuration=model.Settings(configuration.endpoint,configuration.model,configuration.max_output,False,configuration.provider,configuration.credential_revision)
                spec["model"]=asdict(configuration)
                if session_unlock and not (dispatch.session_capable(spec) or spec["kind"]=="wechat" and spec.get("wake_on_due")):
                    raise ValueError("当前计划未开启锁屏恢复")
                spec["session_unlock"]=session_unlock
                count=db.execute("SELECT count(*) FROM occurrences WHERE plan=? AND status NOT IN ('missed','device_wait')",(ident,)).fetchone()[0]
                fresh=spec.get("activated_at") is None
                if fresh:
                    if not until_stopped(spec):
                        duration=spec.get("duration_seconds",spec["end"]-spec["start"])
                        spec["end"]=int(now)+duration
                    spec["start"]=int(now)
                    spec["activated_at"]=spec["start"]
                due=slot(spec,int(now) if fresh else now)
                if due is None or (not until_stopped(spec) and count>=spec["max_runs"]):raise ValueError("该计划已到期或达到运行次数")
                db.execute("UPDATE plans SET enabled=1,epoch=epoch+1,due=?,state='waiting',spec=? WHERE id=?",
                           (due,encode(spec),ident))
            elif not enabled and row["enabled"]:
                db.execute("UPDATE plans SET enabled=0,epoch=epoch+1,due=NULL,state='paused' WHERE id=?",(ident,))
                self.thread_context.forget(ident)
        return self.get(ident)

    def set_recovery(self,ident,enabled):
        if type(enabled) is not bool:raise ValueError("锁屏恢复开关无效")
        with database(self.work,True) as db:
            row=db.execute("SELECT * FROM plans WHERE id=?",(ident,)).fetchone()
            if not row:raise LookupError("计划不存在")
            spec=json.loads(row["spec"])
            if row["enabled"] or row["state"]!="paused" or spec["kind"]!="wechat":
                raise ValueError("请暂停微信值守计划后再调整锁屏恢复")
            spec["wake_on_due"]=enabled
            db.execute("UPDATE plans SET spec=? WHERE id=?",(encode(spec),ident))
        return self.get(ident)

    def call_wait_since(self,run):
        # Only consecutive call waits or abandoned runs on THIS plan can carry
        # forward its discovered pending unread marker; old unrelated records
        # are not replayed.
        since=None
        with database(self.work) as db:
            for row in db.execute("SELECT due,status,reason FROM occurrences WHERE plan=? AND id<>? ORDER BY due DESC",
                                  (run["plan"],run["id"])):
                call_wait=row["status"]=="device_wait" and row["reason"].startswith("手机通话中")
                abandoned=row["status"]=="interrupted" and row["reason"] in {"工作进程重启","工作进程已中断"}
                if not (call_wait or abandoned):break
                since=row["due"]
        return since

    def unclaimed_context(self,run,target,revision):
        from .mobile_agent import ledger_target
        target=ledger_target(run,target)
        with database(self.work) as db:
            return db.execute("SELECT 1 FROM send_grants WHERE plan=? AND target=? AND context_revision=?",
                              (run["plan"],target,revision)).fetchone() is None

    def resume_device_wait(self,ident):
        """A confirmed ready phone may start a NEW slot now; never replay a prior occurrence."""
        now=self.clock()
        with database(self.work,True) as db:
            row=db.execute("SELECT * FROM plans WHERE id=?",(ident,)).fetchone()
            if not row or not row["enabled"] or row["state"]!="waiting" or row["due"] is None:return False
            spec=json.loads(row["spec"])
            if spec["kind"] not in {"wechat","mobile_agent"} or not spec.get("wake_on_due") or not inside(spec,now):return False
            previous=db.execute("SELECT status,due,used_items,used_calls FROM occurrences WHERE id=?",(row["last_run"],)).fetchone()
            if not previous or previous["status"]!="device_wait" or previous["used_items"] or previous["used_calls"]:return False
            due=max(int(now),int(previous["due"])+1)
            if due>=row["due"] or (not until_stopped(spec) and due>spec["end"]):return False
            db.execute("UPDATE plans SET due=? WHERE id=?",(due,ident))
        return True

    def _recover_public(self,db,old,now):
        # Only the exclusive worker startup can prove that the old process is
        # gone. Ordinary lease expiry, late results and send grants stay final.
        if not old["used_calls"] or not old["lease"] or old["lease"]<=now+10:return False
        row=db.execute("SELECT * FROM plans WHERE id=? AND epoch=? AND enabled=1 AND last_run=?",
                       (old["plan"],old["epoch"],old["id"])).fetchone()
        if not row:return False
        spec=json.loads(row["spec"])
        if (spec["kind"]!="public_review" or not inside(spec,now) or
                db.execute("SELECT 1 FROM send_grants WHERE occurrence=?",(old["id"],)).fetchone()):return False
        from .public_plan import interrupted_progress,waiting_message
        run=interrupted_progress(self.work,spec,old)
        if not run:return False
        # The persisted lease includes ten seconds to release the phone.
        # Use its remaining time even if the task ends earlier than a full run.
        spent=public_spent(db,old["plan"])[2]
        run.update(plan=old["plan"],spec=spec,public_started=old["lease"]-10-(spec["seconds"]-spent))
        if not public_wait(db,run,old,now):return False
        if not dispatch.reschedule(db,row,spec,now,3) and row["due"] is None:
            db.execute("DELETE FROM public_wait_budget WHERE plan=?",(old["plan"],))
            return False
        reason=waiting_message("后台已重启，原进度已保留",run)
        db.execute("UPDATE occurrences SET status='device_wait',reason=?,used_items=? WHERE id=?",
                   (reason,max(old["used_items"],run["public_items"]),old["id"]))
        db.execute("UPDATE plans SET state='waiting' WHERE id=?",(row["id"],))
        return True

    def recover_abandoned_worker(self):
        """Call only after acquiring exclusive background worker ownership.
        Previous in-flight work is interrupted, not replayed; unknown sends
        keep their original allowance and the next scheduled slot remains intact.
        """
        with database(self.work,True) as db:
            lost=db.execute("SELECT * FROM occurrences WHERE status='running'").fetchall()
            for old in lost:
                if dispatch.recover_idle(db,old,self.clock()):continue
                if self._recover_public(db,old,self.clock()):continue
                db.execute("UPDATE occurrences SET status='interrupted',reason='工作进程重启' WHERE id=?",(old["id"],))
                db.execute("UPDATE send_grants SET status='unknown' WHERE occurrence=? AND status='reserved'",(old["id"],))
                row=db.execute("SELECT * FROM plans WHERE id=?",(old["plan"],)).fetchone()
                if not row or not row["enabled"] or row["epoch"]!=old["epoch"]:continue
                spec=json.loads(row["spec"])
                count=db.execute("SELECT count(*) FROM occurrences WHERE plan=? AND status NOT IN ('missed','device_wait')",(old["plan"],)).fetchone()[0]
                finished=row["due"] is None or (not until_stopped(spec) and (self.clock()>spec["end"] or count>=spec["max_runs"]))
                if finished:db.execute("UPDATE plans SET enabled=0,due=NULL,state='expired' WHERE id=?",(old["plan"],))
                else:db.execute("UPDATE plans SET state='waiting' WHERE id=?",(old["plan"],))
        return len(lost)

    def claim(self,plan_id=None):
        now=self.clock()
        with database(self.work,True) as db:
            # A crashed worker must not replay its occurrence. Future intervals may process unfinished local work.
            stale=db.execute("SELECT * FROM occurrences WHERE status='running' AND lease<=?",(now,)).fetchall()
            for r in stale:
                if dispatch.recover_idle(db,r,now):continue
                db.execute("UPDATE occurrences SET status='interrupted',reason='工作进程已中断' WHERE id=?",(r["id"],))
                db.execute("UPDATE send_grants SET status='unknown' WHERE occurrence=? AND status='reserved'",(r["id"],))
                db.execute("UPDATE plans SET enabled=CASE WHEN due IS NULL THEN 0 ELSE enabled END,state=CASE WHEN due IS NULL THEN 'expired' WHEN enabled=1 THEN 'waiting' ELSE 'paused' END WHERE id=? AND epoch=?",
                           (r["plan"],r["epoch"]))
            for row,spec in dispatch.candidates(db,now,plan_id):
                due=row["due"];ident=row["id"]
                # Another worker may poll while this very occurrence exceeds
                # its scan interval. Do not mark a future slot missed, expire
                # the plan, or replace last_run while an active lease exists.
                if db.execute("SELECT 1 FROM occurrences WHERE status='running' AND (resource=? OR plan=?)",
                              (row["resource"],ident)).fetchone():continue
                future=slot(spec,max(due+1,now+1))
                count=db.execute("SELECT count(*) FROM occurrences WHERE plan=? AND status NOT IN ('missed','device_wait')",(ident,)).fetchone()[0]
                if not until_stopped(spec) and (now>spec["end"] or count>=spec["max_runs"]):
                    db.execute("UPDATE plans SET enabled=0,due=NULL,state='expired' WHERE id=?",(ident,));continue
                if (not dispatch.board(spec) and now-due>min(60,spec["interval_seconds"]/2)) or not inside(spec,now):
                    rid=uuid4().hex
                    db.execute("INSERT OR IGNORE INTO occurrences(id,plan,due,epoch,resource,status,reason) VALUES(?,?,?,?,?,'missed','错过时间，本次不补跑')",
                               (rid,ident,due,row["epoch"],row["resource"]))
                    db.execute("UPDATE plans SET due=?,enabled=?,state=?,last_run=? WHERE id=?",
                               (future,int(future is not None),"waiting" if future is not None else "expired",rid,ident))
                    continue
                rid=uuid4().hex
                run={"id":rid,"plan":ident,"epoch":row["epoch"],"spec":spec}
                dispatch.take_turn(db,row,run,now)
                duration=run_seconds(spec,now)
                if spec["kind"]=="public_review":
                    duration=min(duration,spec["seconds"]-public_spent(db,ident)[2])
                    run.update(public_started=now,public_seconds=duration)
                db.execute("INSERT INTO occurrences(id,plan,due,epoch,resource,status,lease) VALUES(?,?,?,?,?,'running',?)",
                           (rid,ident,due,row["epoch"],row["resource"],now+duration+10))
                db.execute("UPDATE plans SET due=?,state='running',last_run=? WHERE id=?",(future,rid,ident))
                return run
        return None

    def platform_order(self,run):
        """Rotate by actual claimed occurrences, not wall-clock slot parity."""
        from .mobile_agent import projection_matches
        spec=run["spec"]
        if spec.get("kind")!="mobile_agent" or "parent_spec" in run:raise ScopeChanged()
        with database(self.work) as db:
            row=db.execute("SELECT o.rowid AS occurrence_row,o.lease,o.status,o.epoch AS occurrence_epoch,p.spec,p.enabled,p.epoch "
                           "FROM occurrences o JOIN plans p ON p.id=o.plan WHERE o.id=? AND p.id=?",
                           (run["id"],run["plan"])).fetchone()
            if (not row or row["status"]!="running" or not row["enabled"]
                    or row["lease"]<=self.clock() or row["epoch"]!=run["epoch"] or row["occurrence_epoch"]!=run["epoch"]):
                raise Cancelled()
            if not projection_matches(run,json.loads(row["spec"])):raise ScopeChanged()
            prior=db.execute("SELECT count(*) FROM occurrences WHERE plan=? AND rowid<? AND status<>'missed'",
                             (run["plan"],row["occurrence_row"])).fetchone()[0]
        platforms=spec["platforms"];offset=prior%len(platforms)
        return platforms[offset:]+platforms[:offset]

    def configuration_valid(self,run):
        try:
            active=model.load_settings(self.work)
            frozen=model.settings(run.get("parent_spec",run["spec"])["model"])
            return (active.endpoint==frozen.endpoint and active.model==frozen.model
                    and active.max_output==frozen.max_output and active.provider==frozen.provider
                    and active.credential_revision==frozen.credential_revision
                    and (not frozen.allow_private or active.allow_private)
                    and (run.get("parent_spec",run["spec"])["kind"] not in {"mobile_agent","public_review"} or not frozen.allow_social_private or active.allow_social_private))
        except (ValueError,KeyError,TypeError,OSError,model.ModelUnavailable):return False

    def cancel(self,ident):
        self.thread_context.forget(ident)
        with database(self.work,True) as db:
            row=db.execute("SELECT state FROM plans WHERE id=?",(ident,)).fetchone()
            if not row:raise LookupError("计划不存在")
            if row["state"] not in {"completed","expired","cancelled"}:db.execute("UPDATE plans SET enabled=0,epoch=epoch+1,due=NULL,state='cancelled' WHERE id=?",(ident,))
            db.execute("DELETE FROM public_wait_budget WHERE plan=?",(ident,))
        return self.get(ident)

    def cancel_managed_service(self,ident,device,*,unified):
        """Stop the exact task card the user chose, not a replacement by alias."""
        with database(self.work,True) as db:
            row=db.execute("SELECT enabled,spec FROM plans WHERE id=?",(ident,)).fetchone()
            if not row or not row["enabled"]:return False
            spec=json.loads(row["spec"])
            kind,flag=("mobile_agent","service_plan") if unified else ("wechat","customer_service")
            if spec.get("device")!=device or spec.get("kind")!=kind or spec.get(flag) is not True:return False
            return bool(db.execute("UPDATE plans SET enabled=0,epoch=epoch+1,due=NULL,state='cancelled' WHERE id=? AND enabled=1",(ident,)).rowcount)

    def pause_all(self):
        with database(self.work,True) as db:
            cur=db.execute("UPDATE plans SET enabled=0,epoch=epoch+1,due=NULL,state='paused' WHERE enabled=1")
            return cur.rowcount

    def pause_changed_model(self):
        with database(self.work,True) as db:
            for row in db.execute("SELECT id,spec,epoch FROM plans WHERE enabled=1").fetchall():
                if not self.configuration_valid({"spec":json.loads(row["spec"])}):
                    db.execute("UPDATE plans SET enabled=0,epoch=epoch+1,due=NULL,state='paused' WHERE id=?",(row["id"],))

    def active_run(self,plan,occurrence,epoch):
        if not isinstance(plan,str) or not isinstance(occurrence,str) or type(epoch) is not int:return None
        with database(self.work) as db:
            row=db.execute("SELECT p.spec,p.epoch,o.epoch AS occurrence_epoch FROM plans p JOIN occurrences o ON p.id=o.plan WHERE p.id=? AND o.id=?",(plan,occurrence)).fetchone()
        if not row or row["epoch"]!=epoch or row["occurrence_epoch"]!=epoch:return None
        run={"plan":plan,"id":occurrence,"epoch":epoch,"spec":json.loads(row["spec"])}
        return run if self.current(run) else None

    def current(self,run):
        if not self.configuration_valid(run):return False
        with database(self.work) as db:
            row=db.execute("SELECT p.enabled,p.epoch,p.spec,o.status,o.lease,o.epoch AS occurrence_epoch FROM plans p JOIN occurrences o ON o.plan=p.id WHERE p.id=? AND o.id=?",
                          (run["plan"],run["id"])).fetchone()
            from .mobile_agent import projection_matches
            return bool(row and row["enabled"] and row["epoch"]==run["epoch"]==row["occurrence_epoch"]
                        and row["status"]=="running" and row["lease"]>self.clock()
                        and projection_matches(run,json.loads(row["spec"])) and inside(run["spec"],self.clock()))

    def reserve_call(self,run,items):
        if type(items) is not int or items<0:raise ValueError("本轮预算已用完")
        if not self.configuration_valid(run):raise ScopeChanged()
        with database(self.work,True) as db:
            row=db.execute("SELECT p.enabled,p.epoch,p.spec,o.status,o.lease,o.epoch AS occurrence_epoch,o.used_items,o.used_calls FROM plans p JOIN occurrences o ON o.plan=p.id WHERE p.id=? AND o.id=?",
                          (run["plan"],run["id"])).fetchone()
            spec=run["spec"]
            if not row or not row["enabled"] or row["epoch"]!=run["epoch"] or row["status"]!="running" or row["lease"]<=self.clock() or not inside(run["spec"],self.clock()):raise Cancelled()
            from .mobile_agent import projection_matches
            if row["occurrence_epoch"]!=run["epoch"] or not projection_matches(run,json.loads(row["spec"])):raise ScopeChanged()
            calls,done,_=public_spent(db,run["plan"]) if spec["kind"]=="public_review" else (0,0,0)
            if row["used_items"]+items+done>spec["max_items"] or row["used_calls"]+calls>=spec["max_calls"]:
                raise ValueError("本轮预算已用完")
            db.execute("UPDATE occurrences SET used_items=used_items+?,used_calls=used_calls+1 WHERE id=?",(items,run["id"]))

    def apply(self,run,operation,payload):
        return self.commit(run,lambda:api.execute(self.work,operation,payload))

    def commit(self,run,fn):
        if not self.configuration_valid(run):raise ScopeChanged()
        # Hold only a short local transaction while committing, never during model work.
        with database(self.work,True) as db:
            row=db.execute("SELECT p.enabled,p.epoch,p.spec,o.status,o.lease,o.epoch AS occurrence_epoch FROM plans p JOIN occurrences o ON o.plan=p.id WHERE p.id=? AND o.id=?",(run["plan"],run["id"])).fetchone()
            if not row or not row["enabled"] or row["epoch"]!=run["epoch"] or row["status"]!="running" or row["lease"]<=self.clock() or not inside(run["spec"],self.clock()):raise Cancelled()
            from .mobile_agent import projection_matches
            if row["occurrence_epoch"]!=run["epoch"] or not projection_matches(run,json.loads(row["spec"])):raise ScopeChanged()
            return fn()

    def platform_progress(self,run,platform):
        """One coarse update per selected native adapter, not per handset click."""
        from .mobile_agent import projection_matches
        labels={"wechat":"微信","douyin":"抖音","xhs":"小红书"}
        spec=run["spec"]
        if spec.get("kind")!="mobile_agent" or platform not in labels or platform not in spec["platforms"]:raise ScopeChanged()
        with database(self.work,True) as db:
            row=db.execute("SELECT p.spec,p.enabled,p.epoch,o.epoch AS occurrence_epoch,o.lease,o.status FROM plans p JOIN occurrences o ON o.plan=p.id "
                "WHERE p.id=? AND o.id=?",(run["plan"],run["id"])).fetchone()
            if not row or not row["enabled"] or row["epoch"]!=run["epoch"] or row["occurrence_epoch"]!=run["epoch"] or row["status"]!="running" or row["lease"]<=self.clock():raise Cancelled()
            if not projection_matches(run,json.loads(row["spec"])):raise ScopeChanged()
            db.execute("UPDATE occurrences SET reason=? WHERE id=?",("正在处理"+labels[platform]+"消息",run["id"]))

    def retry_state(self,run,target,revision):
        """A draft waiting for a first attempt / bounded safe retry, not a new send."""
        from .mobile_agent import ledger_target
        target=ledger_target(run,target)
        with database(self.work) as db:
            row=db.execute("SELECT status,attempts FROM send_grants WHERE plan=? AND target=? AND context_revision=?",
                           (run["plan"],target,revision)).fetchone()
            if row is not None:
                if row["status"]=="submitted":return "submitted"
                if row["status"] in {"reserved","unknown"}:return "unknown"
                return "ready" if row["status"]=="not_submitted" and row["attempts"]<attempt_limit(run,target,revision) else "exhausted"
            if until_stopped(run["spec"]):return "ready"
            count=db.execute("SELECT count(*) FROM send_grants WHERE plan=?",(run["plan"],)).fetchone()[0]
            return "ready" if count<(run["spec"].get("auto") or {}).get("max_sends",0) else "exhausted"

    def recover_mobile_pre_submit(self,run,target,revision,text,reply_kind,refs):
        """Only interruption BEFORE the native one-time fence is a proved unsent attempt."""
        from . import mobile_agent
        spec=run["spec"]
        if spec.get("kind")!="mobile_agent" or target not in (spec.get("auto") or {}).get("targets",[]):return False
        if (not self.current(run) or not mobile_agent.validate_preview(self.work,run,target,revision,text,reply_kind,refs,True)
                or not mobile_agent.fence_available(self.work,spec["bound"]["binding"],revision)):
            return False
        with database(self.work,True) as db:
            row=db.execute("SELECT p.enabled,p.epoch,p.spec,o.status,o.lease FROM plans p JOIN occurrences o ON o.plan=p.id "
                           "WHERE p.id=? AND o.id=?",(run["plan"],run["id"])).fetchone()
            if not row or not row["enabled"] or row["epoch"]!=run["epoch"] or row["status"]!="running" or row["lease"]<=self.clock() or json.loads(row["spec"])!=spec:return False
            # Never revive a reservation belonging to another live worker.
            change=db.execute("UPDATE send_grants SET status='not_submitted' WHERE plan=? AND target=? AND context_revision=? "
                "AND status='unknown' AND attempts<2 AND occurrence IN (SELECT id FROM occurrences WHERE status='interrupted')",
                (run["plan"],target,revision))
            return bool(change.rowcount)


    def reserve_send(self,run,target,revision,text,*,reply_kind=None,refs=None,auto_eligible=False,retry=False):
        """Reserve an explicitly scoped reply; unknown/crash consumes the allowance."""
        from .mobile_agent import projection_matches,ledger_target,unchanged
        if not self.configuration_valid(run):raise ScopeChanged()
        spec=run["spec"];auto=spec.get("auto")
        if spec["kind"]=="public_review":return None
        if "parent_spec" in run:
            if not self.current(run):raise ScopeChanged()
            unchanged(self.work,run["parent_spec"])
        if not auto:return None
        if target not in auto["targets"]:
            from .xhs_incoming import claimed
            if spec["kind"]!="mobile_agent" or not claimed(run,target,revision):return None
        if spec["kind"]=="mobile_agent":
            from . import mobile_agent
            if (auto.get("mode")!="social_dynamic" or not mobile_agent.validate_preview(self.work,run,target,revision,text,reply_kind,refs,auto_eligible)
                    or not mobile_agent.fence_available(self.work,spec["bound"]["binding"],revision)):return None
        elif auto.get("mode")=="dynamic":
            from . import knowledge,wechat_reply
            from ..adapters import wechat_inbox as wx
            if (auto_eligible is not True or not isinstance(reply_kind,str) or reply_kind not in wechat_reply.REPLY_KINDS
                    or not isinstance(text,str) or not text.strip() or len(text)>500
                    or not isinstance(refs,list) or reply_kind=="grounded" and not refs
                    or any(not isinstance(ref,dict) or ref.get("scope")!=spec.get("knowledge_scope") for ref in refs)
                    or not knowledge.references_valid(self.work,refs)):
                return None
            cur=wx.get_context(self.work,spec["identity"],spec["account"],target)
            intent=wx.automatic_intent(self.work,spec["identity"],spec["account"],target,revision,run["plan"],run["epoch"]) if spec.get("agent_mode") else None
            if "parent_spec" in run and (not intent or intent.get("reply_kind")!=reply_kind):return None
            media_receipts=intent.get("media_receipts") if intent else None
            if (not cur or cur["revision"]!=revision or cur["draft"]!=text or cur["draft_stale"]
                    or cur["refresh_required"] or cur["knowledge_refs"]!=refs
                    or not wechat_reply.customer_auto_ready(cur,managed=bool(spec.get("customer_service")),reply_kind=reply_kind,media_receipts=media_receipts)):
                return None
        elif text not in auto["texts"]:return None
        if retry and spec["kind"]!="mobile_agent":
            from ..adapters import wechat_inbox as wx
            from ..console.wechat_inbox import request_id
            from ..storage import open_store
            intent=wx.automatic_intent(self.work,spec["identity"],spec["account"],target,revision,run["plan"],run["epoch"])
            if not intent or intent.get("reply_kind")!=reply_kind:return None
            with open_store(self.work) as st:
                if st.dispatched("adb",request_id(spec["identity"],spec["account"],target,revision)):return None
        native_target=target
        attempts=attempt_limit(run,target,revision)
        target=ledger_target(run,target)
        with database(self.work,True) as db:
            row=db.execute("SELECT p.enabled,p.epoch,p.spec,o.status,o.lease,o.epoch AS occurrence_epoch FROM plans p JOIN occurrences o ON o.plan=p.id WHERE p.id=? AND o.id=?",
                           (run["plan"],run["id"])).fetchone()
            if not row or not row["enabled"] or row["epoch"]!=run["epoch"] or row["status"]!="running" or row["lease"]<=self.clock():raise Cancelled()
            if row["occurrence_epoch"]!=run["epoch"] or not projection_matches(run,json.loads(row["spec"])):raise ScopeChanged()
            if not inside(spec,self.clock()):raise Cancelled()
            if retry:
                prior=db.execute("SELECT id,status,attempts FROM send_grants WHERE plan=? AND target=? AND context_revision=?",(run["plan"],target,revision)).fetchone()
                if prior:
                    if prior["status"]!="not_submitted" or prior["attempts"]>=attempts:return None
                    changed=db.execute("UPDATE send_grants SET occurrence=?,status='reserved',attempts=attempts+1 WHERE id=? AND status='not_submitted'",(run["id"],prior["id"]))
                    return prior["id"] if changed.rowcount else None
            if not until_stopped(spec):
                count=db.execute("SELECT count(*) FROM send_grants WHERE plan=?",(run["plan"],)).fetchone()[0]
                if count>=auto["max_sends"]:return None
            ident=uuid4().hex
            result=db.execute("INSERT OR IGNORE INTO send_grants(id,plan,occurrence,target,context_revision,status) VALUES(?,?,?,?,?,'reserved')",
                              (ident,run["plan"],run["id"],target,revision))
            if result.rowcount and spec.get("customer_service"):
                db.execute("INSERT INTO wechat_service_events VALUES(?,?,?,?,?,?,?)",
                           (run["plan"],native_target,revision,"send",text,self.clock(),ident))
            return ident if result.rowcount else None

    def record_service_read(self,run,target,current):
        if not run["spec"].get("customer_service") or target not in run["spec"]["names"]:return
        if not self.current(run):raise Cancelled()
        messages=current.get("messages",[])
        start=current.get("current_turn_start")
        rows=messages[start:] if type(start) is int and 0<=start<len(messages) else messages[-12:]
        visible=[{"speaker":m.get("speaker"),"type":m.get("type","text"),
                  "text":str(m.get("text") or "")[:1500]} for m in rows if isinstance(m,dict)]
        from .mobile_agent import projection_matches
        with database(self.work,True) as db:
            row=db.execute("SELECT p.enabled,p.epoch,p.spec,o.status,o.lease,o.epoch AS occurrence_epoch "
                           "FROM plans p JOIN occurrences o ON o.plan=p.id WHERE p.id=? AND o.id=?",
                           (run["plan"],run["id"])).fetchone()
            if (not row or not row["enabled"] or row["epoch"]!=run["epoch"] or row["occurrence_epoch"]!=run["epoch"]
                    or row["status"]!="running" or row["lease"]<=self.clock() or not inside(run["spec"],self.clock())):
                raise Cancelled()
            if not projection_matches(run,json.loads(row["spec"])):raise ScopeChanged()
            db.execute("INSERT OR IGNORE INTO wechat_service_events VALUES(?,?,?,?,?,?,NULL)",
                       (run["plan"],target,current["revision"],"read",encode(visible),self.clock()))

    def goal_step(self,run,platform,receipt=None):
        """Persist only host-confirmed aggregate stages, never message data or model claims."""
        if not self.configuration_valid(run):raise ScopeChanged()
        from .mobile_agent import projection_matches
        from .goal_plan import validate
        spec=run["spec"];validate(spec)
        if "parent_spec" in run or platform not in spec["platforms"]:raise ScopeChanged()
        if receipt is not None:
            if (not isinstance(receipt,dict) or set(receipt)!={"platform","coverage","processed","drafted","review","parked"}
                    or receipt["platform"]!=platform or receipt["coverage"] not in {"verified","limited","unavailable"}
                    or type(receipt["parked"]) is not bool or any(type(receipt[k]) is not int or not 0<=receipt[k]<=spec["max_items"] for k in ("processed","drafted","review"))):raise ValueError("invalid goal receipt")
        with database(self.work,True) as db:
            row=db.execute("SELECT p.spec,p.enabled,p.epoch,o.epoch AS occurrence_epoch,o.lease,o.status FROM plans p JOIN occurrences o ON o.plan=p.id WHERE p.id=? AND o.id=?",(run["plan"],run["id"])).fetchone()
            if not row or not row["enabled"] or row["epoch"]!=run["epoch"] or row["occurrence_epoch"]!=run["epoch"] or row["status"]!="running" or row["lease"]<=self.clock() or not inside(spec,self.clock()):raise Cancelled()
            if not projection_matches(run,json.loads(row["spec"])):raise ScopeChanged()
            if receipt is None:
                if db.execute("SELECT 1 FROM goal_steps WHERE occurrence=? AND (platform=? OR parked IS NULL OR parked=0)",(run["id"],platform)).fetchone():raise ScopeChanged("previous platform not safely completed or duplicate")
                db.execute("INSERT INTO goal_steps(occurrence,platform,step) VALUES(?,?,(SELECT count(*) FROM goal_steps WHERE occurrence=?))",(run["id"],platform,run["id"]))
            elif not db.execute("UPDATE goal_steps SET coverage=?,processed=?,drafted=?,review=?,parked=? WHERE occurrence=? AND platform=? AND coverage='unverified' AND parked IS NULL",(receipt["coverage"],receipt["processed"],receipt["drafted"],receipt["review"],int(receipt["parked"]),run["id"],platform)).rowcount:
                raise ScopeChanged("goal receipt missing or already recorded")

    def record_send(self,ident,status):
        if status not in {"submitted","unknown","not_submitted"}:raise ValueError("提交状态无效")
        with database(self.work,True) as db:db.execute("UPDATE send_grants SET status=? WHERE id=? AND status='reserved'",(status,ident))

    def finish(self,run,outcome,reason=""):
        with database(self.work,True) as db:
            item=db.execute("SELECT o.used_calls,o.used_items,o.status,o.lease,p.spec,p.epoch AS plan_epoch "
                            "FROM occurrences o JOIN plans p ON p.id=o.plan WHERE o.id=? AND o.plan=? AND o.epoch=?",
                            (run["id"],run["plan"],run["epoch"])).fetchone()
            if not item or item["status"]!="running":return None
            from .mobile_agent import projection_matches
            if item["plan_epoch"]==run["epoch"] and not projection_matches(run,json.loads(item["spec"])):return None
            if item["lease"]<=self.clock():
                outcome,reason="interrupted","工作进程已中断"
                db.execute("UPDATE send_grants SET status='unknown' WHERE occurrence=? AND status='reserved'",(run["id"],))
            interrupted=outcome=="device_wait"
            public=run["spec"]["kind"]=="public_review" and "public_started" in run
            if interrupted:
                grant=db.execute("SELECT status FROM send_grants WHERE occurrence=?",(run["id"],)).fetchone()
                if grant and "test_card" in run["spec"] and grant["status"] in {"not_submitted","submitted"}:
                    # A pre-tap interruption can resume. A completed card can
                    # only finish handing back the empty conversation.
                    grant=None
                if public and not grant and item["plan_epoch"]==run["epoch"]:
                    if public_wait(db,run,item,self.clock()):
                        from .public_plan import waiting_message
                        reason=waiting_message(reason,run)
                    else:
                        outcome,reason="partial","本轮已达到执行预算，已保留进度和本地草稿。"
                        interrupted=False
                elif item["used_calls"] or item["used_items"] or grant:
                    outcome,reason="partial",reason if reason.startswith(("人工使用","短暂停顿","手机通话中","手机未连接","手机正忙","手机需要","暂无法确认","系统锁屏")) else "本轮已处理部分工作，保留结果。"
            if public and outcome!="device_wait" and item["plan_epoch"]==run["epoch"]:
                db.execute("DELETE FROM public_wait_budget WHERE plan=?",(run["plan"],))
            updated=db.execute("UPDATE occurrences SET status=?,reason=? WHERE id=? AND plan=? AND epoch=? AND status='running'",
                               (outcome,reason,run["id"],run["plan"],run["epoch"]))
            if not updated.rowcount:return None
            if run["spec"]["kind"]=="public_review" and run.get("public_items"):
                db.execute("UPDATE occurrences SET used_items=? WHERE id=?",(run["public_items"],run["id"]))
            row=db.execute("SELECT * FROM plans WHERE id=?",(run["plan"],)).fetchone()
            if not row or row["epoch"]!=run["epoch"] or not row["enabled"]:return outcome,reason
            count=db.execute("SELECT count(*) FROM occurrences WHERE plan=? AND status NOT IN ('missed','device_wait')",(run["plan"],)).fetchone()[0]
            if interrupted and dispatch.board(run["spec"]):
                delay=3 if run.get("public_resume") else 5 if reason.startswith("短暂停顿") else 15
                if dispatch.reschedule(db,row,run["spec"],self.clock(),delay):
                    row=db.execute("SELECT * FROM plans WHERE id=?",(run["plan"],)).fetchone()
            elif outcome=="device_wait" and reason.startswith(("手机通话中","系统锁屏界面暂无法确认；未输入密码","手机正在输入","人工使用","短暂停顿")):
                # Call/pre-entry lock waits are bounded by the plan and do not spend a run.
                sooner=int(self.clock())+(5 if reason.startswith("短暂停顿") else 15)
                if row["due"] is not None and sooner<row["due"] and inside(run["spec"],sooner):
                    db.execute("UPDATE plans SET due=? WHERE id=?",(sooner,run["plan"]))
            continuous=until_stopped(run["spec"])
            service_limit=not continuous and bool((run["spec"].get("customer_service") or run["spec"].get("service_plan")
                                or (run["spec"].get("auto") or {}).get("media_targets")
                                or (run["spec"].get("auto") or {}).get("xhs_incoming")) and run["spec"].get("auto") and db.execute(
                "SELECT count(*) FROM send_grants WHERE plan=?",(run["plan"],)).fetchone()[0]>=run["spec"]["auto"]["max_sends"])
            if (service_limit and run["spec"]["kind"]=="mobile_agent" and
                    (run["spec"]["auto"].get("media_targets") or run["spec"]["auto"].get("xhs_incoming"))):
                # Keep the slot reserved for this exact unsubmitted revision.
                # reserve_send still counts every row against other revisions.
                # Only an already written draft can use the third attempt.
                service_limit=not db.execute("SELECT 1 FROM send_grants WHERE plan=? AND status='not_submitted' "
                                             "AND (attempts<2 OR (attempts=2 AND occurrence=?)) LIMIT 1",
                                             (run["plan"],run["id"])).fetchone()
            if service_limit:
                outcome="done"
                db.execute("UPDATE occurrences SET reason=reason||' 本次自动回复次数已到上限，客服已停止。' WHERE id=?",(run["id"],))
            stop=outcome in {"done","scope_changed"} or row["due"] is None or (not continuous and count>=run["spec"]["max_runs"])
            if public and (not stop or outcome=="done"):
                dispatch.save_turn(db,row,run,outcome,self.clock())
            if stop:self.thread_context.forget(run["plan"])
            if stop:db.execute("UPDATE plans SET enabled=0,due=NULL,state=? WHERE id=?",
                               ("completed" if outcome=="done" else "paused" if outcome=="scope_changed" else "expired",run["plan"]))
            else:db.execute("UPDATE plans SET state='waiting' WHERE id=?",(run["plan"],))
            return outcome,reason

    def tick(self,provider_factory=None,*,plan_id=None):
        run=self.claim(plan_id) if plan_id is not None else self.claim()
        if not run:return None
        outcome,reason="partial","本轮达到数量或次数上限"
        try:
            if not self.configuration_valid(run):raise ScopeChanged()
            config=model.settings(run["spec"]["model"])
            if (run["spec"]["kind"]=="public_review" and run["spec"].get("decider")=="codex_session"):
                from .codex_session import local
                provider=local(self.work,config,run["spec"]["platforms"][0],lambda:self.current(run))
            elif (run["spec"].get("auto") or {}).get("decider")=="codex_session":
                from .codex_session import CodexDecision
                provider=CodexDecision(config,lambda:self.current(run),platform=run["spec"]["platforms"][0])
            else:
                provider=provider_factory(config) if provider_factory else model.create_provider(self.work,config,lambda:self.current(run))
            if run["spec"]["kind"]=="wechat":
                from .wechat_watch import drive
                outcome,reason=drive(self,run,provider)
            elif run["spec"]["kind"]=="mobile_agent":
                from .mobile_agent import drive
                outcome,reason=drive(self,run,provider)
            elif run["spec"]["kind"]=="public_review":
                from .public_plan import drive
                outcome,reason=drive(self,run,provider)
            else:outcome,reason=drive_assistant(self,run,provider)
            if outcome=="device_wait" and run["spec"].get("session_unlock") and dispatch.board(run["spec"]):
                reason=dispatch.recover_lock(self,run,reason)
        except PhoneOwnerObserve:outcome,reason="device_wait","短暂停顿 · 正在观察；保留待办。"
        except PhoneOwnerActive:outcome,reason="device_wait","人工使用 · 已暂停，等待空闲；保留待办。"
        except PhoneCallActive:outcome,reason="device_wait","手机通话中，等待电话结束；保留已完成内容。"
        except PhoneCallStateUnknown:outcome,reason="device_wait","暂无法确认通话状态，等待恢复。"
        except ScopeChanged:outcome,reason="scope_changed","模型配置或客服范围已改变，计划暂停，需重新确认"
        except (Cancelled,model.ModelCancelled):outcome,reason="cancelled","计划已暂停或本轮已结束"
        except model.ModelConnectionError as exc:outcome,reason="failed",model.CONNECTION_MESSAGES[exc.code]+"保留已有结果。"
        except model.ModelUnavailable:outcome,reason="failed","模型暂不可用，保留已有结果"
        except model.ModelTimeout:outcome,reason="failed","模型超时，保留已有结果"
        except model.ModelInvalid:outcome,reason="failed","模型返回无效，未写入本批"
        except records.StaleRevision:outcome,reason="partial","任务已由其他操作更新，本轮结束"
        except Exception as exc:
            if (run["spec"].get("auto") or {}).get("decider")=="codex_session" and hasattr(self,"native_progress"):
                import traceback
                from pathlib import Path
                self.native_progress(type(exc).__name__+" "+" / ".join(
                    Path(f.filename).stem+"."+f.name+"("+str(f.lineno)+")" for f in traceback.extract_tb(exc.__traceback__)[-5:]))
            outcome,reason="failed","本轮未完成，已保存内容不变"
        if not self.configuration_valid(run):outcome,reason="scope_changed","模型配置已更改，未继续执行本轮"
        result=self.finish(run,outcome,reason)
        if result is None:
            outcome,reason="cancelled","原轮次已结束或由其他工作进程回收"
        else:outcome,reason=result
        return {"plan":run["plan"],"outcome":outcome,"reason":reason}

def drive_assistant(scheduler,run,provider):
    spec=run["spec"]; deadline=time.monotonic()+min(spec["seconds"],max(0,spec["end"]-scheduler.clock()))
    remaining=spec["max_items"];used_calls=0
    for _ in range(spec["max_calls"]):
        if used_calls>=spec["max_calls"]:break
        if not scheduler.current(run):raise Cancelled()
        if remaining<=0 or time.monotonic()>=deadline:break
        batch=api.execute(scheduler.work,"next",{"id":spec["task"],"size":min(remaining,15)})
        if batch["device"]!=spec["device"] or batch["kind"] not in {"post","comment"} or batch["mode"]!=spec["mode"]:
            raise model.ModelInvalid("任务来源不一致")
        if batch["paused"]:return "partial","原助手任务已暂停"
        if batch["phase"] not in {"discover","draft"}:return "done","已完成分析或草稿，等待人工查看"
        entries=batch["items"]
        if not entries:return "done","没有待处理内容"
        # No entire private conversations or long-term personal memories.
        settings={k:v for k,v in batch["settings"].items() if k not in {"memory","knowledge_refs","_ai_binding"}}
        request={"phase":batch["phase"],"goal":batch["goal"],"settings":settings,"private":False,"items":entries}
        binding=batch["settings"].get("_ai_binding")
        if binding and batch["phase"]=="draft":
            from . import reply_engine,reply_context
            entry=entries[0];entries=[entry]
            request["items"]=[{**entry,"number":1}]
            def charge(items):
                nonlocal used_calls
                scheduler.reserve_call(run,items);used_calls+=1
            def active():return scheduler.current(run) and reply_context.token_valid(scheduler.work,binding)
            decision,refs=reply_engine.decide(scheduler.work,reply_engine.prepare(request,settings,audience="public"),provider,deadline,binding["knowledge_scope"],lambda:used_calls<spec["max_calls"],charge,active,audience="public")
            field=next((x for x in ("text","question","fact","skip") if x in decision),"question")
            decisions=[{"number":entry["number"],field:decision.get(field,"请人工核对"),**({"knowledge_refs":refs} if refs and field=="text" else {})}]
        else:
            scheduler.reserve_call(run,len(entries));used_calls+=1
            response=provider.complete(request,deadline)
            if time.monotonic()>=deadline:raise model.ModelTimeout()
            if not scheduler.current(run):raise Cancelled()
            decisions=model.validate(response,batch["phase"],{it["number"] for it in entries})
        if not scheduler.current(run):raise Cancelled()
        apply=scheduler.apply(run,"decide" if batch["phase"]=="discover" else "draft",
                          {"id":spec["task"],"revision":batch["revision"],"items":decisions})
        remaining-=len(entries)
        if apply.get("rejected"):return "partial","有条目格式不符合要求，已保留通过的内容"
        if apply["phase"] not in {"discover","draft"}:return "done","已完成分析或草稿，等待人工查看"
    return "partial","本轮达到数量或次数上限，剩余内容留给下一轮"
