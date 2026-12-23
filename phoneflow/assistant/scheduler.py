"""Durable bounded model plans; default local drafts, exact authorized sends only."""
from contextlib import closing,contextmanager
from datetime import datetime,timezone,timedelta
from dataclasses import asdict
from pathlib import Path
from uuid import uuid4
import json
import sqlite3
import time

from . import api,records,model
from ..device.commands import PhoneCallActive,PhoneCallStateUnknown,PhoneOwnerActive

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
CREATE TABLE IF NOT EXISTS send_grants(
 id TEXT PRIMARY KEY,plan TEXT NOT NULL, occurrence TEXT NOT NULL, target TEXT NOT NULL,
 context_revision TEXT NOT NULL,status TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 1, UNIQUE(plan,target,context_revision));
CREATE INDEX IF NOT EXISTS plan_due ON plans(enabled,due);
CREATE INDEX IF NOT EXISTS lease_active ON occurrences(status,resource,lease);
"""

class Cancelled(Exception):pass
class ScopeChanged(PermissionError):pass

def integer(value,low,high,name):
    if type(value) is not int or not low<=value<=high:raise ValueError(name+"超出范围")
    return value

def encode(value):return json.dumps(value,ensure_ascii=False,separators=(",",":"),sort_keys=True)

def params(obj,now):
    period=integer(obj.get("interval_minutes",15),1,1440,"间隔")*60
    lifespan=integer(obj.get("days",1),1,31,"计划有效天数")*86400
    start=integer(obj.get("window_start",0),0,1439,"开始时段")
    end=integer(obj.get("window_end",1440),1,1440,"结束时段")
    if start>=end:raise ValueError("执行时间窗口需要在同一天内")
    zone=integer(obj.get("offset_minutes",480),-720,840,"时区偏移")
    return {"interval_seconds":period,"start":now,"end":now+lifespan,"duration_seconds":lifespan,"activated_at":None,"window_start":start,"window_end":end,
            "offset_minutes":zone,"max_runs":integer(obj.get("max_runs",8),1,100,"最大运行次数"),
            "max_items":integer(obj.get("max_items",20),1,100,"每轮条目数"),
            "max_calls":integer(obj.get("max_calls",3),1,10,"每轮模型调用次数"),
            "seconds":integer(obj.get("seconds",90),10,300,"每轮最长秒数")}

def inside(spec,t):
    local=datetime.fromtimestamp(t,timezone(timedelta(minutes=spec["offset_minutes"])))
    minute=local.hour*60+local.minute
    return spec["window_start"]<=minute<spec["window_end"] and t<=spec["end"]

def slot(spec,after):
    if after>spec["end"]:return None
    period=spec["interval_seconds"]
    first=spec["start"]
    # Keep anchored intervals instead of drifting after delayed workers.
    n=max(0,int((after-first)//period))
    t=first+n*period
    if t<after:t+=period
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
        self.work=Path(work).resolve();self.clock=clock;self.unlock_broker=unlock_broker

    def create(self,obj):
        if not isinstance(obj,dict):raise ValueError("计划信息缺失")
        task,resource=task_spec(self.work,obj.get("task"))
        return self.create_spec(task,resource,obj)

    def create_spec(self,task,resource,obj):
        now=int(self.clock()); spec={**task,**params(obj,now)}
        ident=uuid4().hex
        with database(self.work,True) as db:
            for row in db.execute("SELECT id,spec FROM plans WHERE state NOT IN ('completed','expired','cancelled')"):
                old=json.loads(row["spec"])
                duplicate=(spec["kind"]==old["kind"] and (old["task"]==spec["task"] if spec["kind"]=="assistant"
                           else old["identity"]==spec["identity"] and old["names"]==spec["names"]))
                if duplicate:raise ValueError("已有该内容的计划，请直接查看或暂停原计划")
            db.execute("INSERT INTO plans(id,spec,resource) VALUES(?,?,?)",(ident,encode(spec),resource))
        return self.get(ident)

    def _view(self,db,row):
        spec=json.loads(row["spec"])
        last=db.execute("SELECT status,reason,used_items,used_calls,due FROM occurrences WHERE id=?",
                        (row["last_run"],)).fetchone()
        return {"id":row["id"],"enabled":bool(row["enabled"]),"state":row["state"],"next":row["due"],
                **{k:spec[k] for k in ("kind","task","name","mode","device","end","interval_seconds","max_runs",
                                       "max_items","max_calls","seconds","offset_minutes","window_start","window_end")},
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
                # Bind each enabled plan to the exact model destination, not a mutable global default.
                if configuration is None:raise model.ModelUnavailable("尚未配置模型")
                if spec["kind"]=="wechat" and not configuration.allow_private:raise ValueError("请先明确允许将选定微信会话用于该模型拟稿")
                if spec["kind"]!="wechat" and configuration.allow_private: # public plan never needs private connector access
                    configuration=model.Settings(configuration.endpoint,configuration.model,configuration.max_output,False,configuration.provider,configuration.credential_revision)
                spec["model"]=asdict(configuration)
                if session_unlock and (spec["kind"]!="wechat" or not spec.get("wake_on_due")):raise ValueError("需先开启微信锁屏恢复")
                spec["session_unlock"]=session_unlock
                count=db.execute("SELECT count(*) FROM occurrences WHERE plan=? AND status NOT IN ('missed','device_wait')",(ident,)).fetchone()[0]
                fresh=spec.get("activated_at") is None
                if fresh:
                    duration=spec.get("duration_seconds",spec["end"]-spec["start"])
                    spec["start"]=int(now)
                    spec["end"]=spec["start"]+duration
                    spec["activated_at"]=spec["start"]
                due=slot(spec,int(now) if fresh else now)
                if due is None or count>=spec["max_runs"]:raise ValueError("该计划已到期或达到运行次数")
                db.execute("UPDATE plans SET enabled=1,epoch=epoch+1,due=?,state='waiting',spec=? WHERE id=?",
                           (due,encode(spec),ident))
            elif not enabled and row["enabled"]:
                db.execute("UPDATE plans SET enabled=0,epoch=epoch+1,due=NULL,state='paused' WHERE id=?",(ident,))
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
            if spec["kind"]!="wechat" or not spec.get("wake_on_due") or not inside(spec,now):return False
            previous=db.execute("SELECT status,due,used_items,used_calls FROM occurrences WHERE id=?",(row["last_run"],)).fetchone()
            if not previous or previous["status"]!="device_wait" or previous["used_items"] or previous["used_calls"]:return False
            due=max(int(now),int(previous["due"])+1)
            if due>=row["due"] or due>spec["end"]:return False
            db.execute("UPDATE plans SET due=? WHERE id=?",(due,ident))
        return True

    def recover_abandoned_worker(self):
        """Call only after acquiring exclusive background worker ownership.
        Previous in-flight work is interrupted, not replayed; unknown sends
        keep their original allowance and the next scheduled slot remains intact.
        """
        with database(self.work,True) as db:
            lost=db.execute("SELECT id,plan,epoch FROM occurrences WHERE status='running'").fetchall()
            for old in lost:
                db.execute("UPDATE occurrences SET status='interrupted',reason='工作进程重启' WHERE id=?",(old["id"],))
                db.execute("UPDATE send_grants SET status='unknown' WHERE occurrence=? AND status='reserved'",(old["id"],))
                row=db.execute("SELECT * FROM plans WHERE id=?",(old["plan"],)).fetchone()
                if not row or not row["enabled"] or row["epoch"]!=old["epoch"]:continue
                spec=json.loads(row["spec"])
                count=db.execute("SELECT count(*) FROM occurrences WHERE plan=? AND status NOT IN ('missed','device_wait')",(old["plan"],)).fetchone()[0]
                finished=row["due"] is None or self.clock()>spec["end"] or count>=spec["max_runs"]
                if finished:db.execute("UPDATE plans SET enabled=0,due=NULL,state='expired' WHERE id=?",(old["plan"],))
                else:db.execute("UPDATE plans SET state='waiting' WHERE id=?",(old["plan"],))
        return len(lost)

    def claim(self):
        now=self.clock()
        with database(self.work,True) as db:
            # A crashed worker must not replay its occurrence. Future intervals may process unfinished local work.
            stale=db.execute("SELECT id,plan,epoch FROM occurrences WHERE status='running' AND lease<=?",(now,)).fetchall()
            for r in stale:
                db.execute("UPDATE occurrences SET status='interrupted',reason='工作进程已中断' WHERE id=?",(r["id"],))
                db.execute("UPDATE send_grants SET status='unknown' WHERE occurrence=? AND status='reserved'",(r["id"],))
                db.execute("UPDATE plans SET enabled=CASE WHEN due IS NULL THEN 0 ELSE enabled END,state=CASE WHEN due IS NULL THEN 'expired' WHEN enabled=1 THEN 'waiting' ELSE 'paused' END WHERE id=? AND epoch=?",
                           (r["plan"],r["epoch"]))
            for row in db.execute("SELECT * FROM plans WHERE enabled=1 AND due<=? ORDER BY due,id",(now,)).fetchall():
                spec=json.loads(row["spec"]);due=row["due"];ident=row["id"]
                future=slot(spec,max(due+1,now+1))
                count=db.execute("SELECT count(*) FROM occurrences WHERE plan=? AND status NOT IN ('missed','device_wait')",(ident,)).fetchone()[0]
                if now>spec["end"] or count>=spec["max_runs"]:
                    db.execute("UPDATE plans SET enabled=0,due=NULL,state='expired' WHERE id=?",(ident,));continue
                if now-due>min(60,spec["interval_seconds"]/2) or not inside(spec,now):
                    rid=uuid4().hex
                    db.execute("INSERT OR IGNORE INTO occurrences(id,plan,due,epoch,resource,status,reason) VALUES(?,?,?,?,?,'missed','错过时间，本次不补跑')",
                               (rid,ident,due,row["epoch"],row["resource"]))
                    db.execute("UPDATE plans SET due=?,enabled=?,state=?,last_run=? WHERE id=?",
                               (future,int(future is not None),"waiting" if future is not None else "expired",rid,ident))
                    continue
                if db.execute("SELECT 1 FROM occurrences WHERE status='running' AND (resource=? OR plan=?)",
                              (row["resource"],ident)).fetchone():continue
                rid=uuid4().hex
                db.execute("INSERT INTO occurrences(id,plan,due,epoch,resource,status,lease) VALUES(?,?,?,?,?,'running',?)",
                           (rid,ident,due,row["epoch"],row["resource"],min(now+spec["seconds"]+10,spec["end"]+10)))
                db.execute("UPDATE plans SET due=?,state='running',last_run=? WHERE id=?",(future,rid,ident))
                return {"id":rid,"plan":ident,"epoch":row["epoch"],"spec":spec}
        return None

    def configuration_valid(self,run):
        try:
            active=model.load_settings(self.work)
            frozen=model.settings(run["spec"]["model"])
            return (active.endpoint==frozen.endpoint and active.model==frozen.model
                    and active.max_output==frozen.max_output and active.provider==frozen.provider
                    and active.credential_revision==frozen.credential_revision
                    and (not frozen.allow_private or active.allow_private))
        except (ValueError,OSError,model.ModelUnavailable):return False

    def cancel(self,ident):
        with database(self.work,True) as db:
            row=db.execute("SELECT state FROM plans WHERE id=?",(ident,)).fetchone()
            if not row:raise LookupError("计划不存在")
            if row["state"] not in {"completed","expired","cancelled"}:db.execute("UPDATE plans SET enabled=0,epoch=epoch+1,due=NULL,state='cancelled' WHERE id=?",(ident,))
        return self.get(ident)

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
            row=db.execute("SELECT p.enabled,p.epoch,o.status,o.lease FROM plans p JOIN occurrences o ON o.plan=p.id WHERE p.id=? AND o.id=?",
                          (run["plan"],run["id"])).fetchone()
            return bool(row and row["enabled"] and row["epoch"]==run["epoch"] and row["status"]=="running" and row["lease"]>self.clock() and inside(run["spec"],self.clock()))

    def reserve_call(self,run,items):
        if not self.configuration_valid(run):raise ScopeChanged()
        with database(self.work,True) as db:
            row=db.execute("SELECT p.enabled,p.epoch,o.status,o.lease,o.used_items,o.used_calls FROM plans p JOIN occurrences o ON o.plan=p.id WHERE p.id=? AND o.id=?",
                          (run["plan"],run["id"])).fetchone()
            spec=run["spec"]
            if not row or not row["enabled"] or row["epoch"]!=run["epoch"] or row["status"]!="running" or row["lease"]<=self.clock():raise Cancelled()
            if row["used_items"]+items>spec["max_items"] or row["used_calls"]>=spec["max_calls"]:raise ValueError("本轮预算已用完")
            db.execute("UPDATE occurrences SET used_items=used_items+?,used_calls=used_calls+1 WHERE id=?",(items,run["id"]))

    def apply(self,run,operation,payload):
        return self.commit(run,lambda:api.execute(self.work,operation,payload))

    def commit(self,run,fn):
        if not self.configuration_valid(run):raise ScopeChanged()
        # Hold only a short local transaction while committing, never during model work.
        with database(self.work,True) as db:
            row=db.execute("SELECT p.enabled,p.epoch,o.status,o.lease FROM plans p JOIN occurrences o ON o.plan=p.id WHERE p.id=? AND o.id=?",(run["plan"],run["id"])).fetchone()
            if not row or not row["enabled"] or row["epoch"]!=run["epoch"] or row["status"]!="running" or row["lease"]<=self.clock() or not inside(run["spec"],self.clock()):raise Cancelled()
            return fn()

    def retry_state(self,run,target,revision):
        """A draft waiting for a first attempt / bounded safe retry, not a new send."""
        with database(self.work) as db:
            row=db.execute("SELECT status,attempts FROM send_grants WHERE plan=? AND target=? AND context_revision=?",
                           (run["plan"],target,revision)).fetchone()
            if row is not None:
                if row["status"]=="submitted":return "submitted"
                if row["status"] in {"reserved","unknown"}:return "unknown"
                return "ready" if row["status"]=="not_submitted" and row["attempts"]<2 else "exhausted"
            count=db.execute("SELECT count(*) FROM send_grants WHERE plan=?",(run["plan"],)).fetchone()[0]
            return "ready" if count<(run["spec"].get("auto") or {}).get("max_sends",0) else "exhausted"

    def reserve_send(self,run,target,revision,text,*,reply_kind=None,refs=None,auto_eligible=False,retry=False):
        """Reserve an explicitly scoped reply; unknown/crash consumes the allowance."""
        if not self.configuration_valid(run):raise ScopeChanged()
        spec=run["spec"];auto=spec.get("auto")
        if not auto or target not in auto["targets"]:return None
        if auto.get("mode")=="dynamic":
            from . import knowledge,wechat_reply
            from ..adapters import wechat_inbox as wx
            if (auto_eligible is not True or not isinstance(reply_kind,str) or reply_kind not in wechat_reply.REPLY_KINDS
                    or not isinstance(text,str) or not text.strip() or len(text)>500
                    or not isinstance(refs,list) or reply_kind=="grounded" and not refs
                    or any(not isinstance(ref,dict) or ref.get("scope")!=spec.get("knowledge_scope") for ref in refs)
                    or not knowledge.references_valid(self.work,refs)):
                return None
            cur=wx.get_context(self.work,spec["identity"],spec["account"],target)
            if (not cur or cur["revision"]!=revision or cur["draft"]!=text or cur["draft_stale"]
                    or cur["refresh_required"] or cur["knowledge_refs"]!=refs
                    or not wechat_reply.customer_text_ready(cur)):
                return None
        elif text not in auto["texts"]:return None
        if retry:
            from ..adapters import wechat_inbox as wx
            from ..console.wechat_inbox import request_id
            from ..storage import open_store
            intent=wx.automatic_intent(self.work,spec["identity"],spec["account"],target,revision,run["plan"],run["epoch"])
            if not intent or intent.get("reply_kind")!=reply_kind:return None
            with open_store(self.work) as st:
                if st.dispatched("adb",request_id(spec["identity"],spec["account"],target,revision)):return None
        with database(self.work,True) as db:
            row=db.execute("SELECT p.enabled,p.epoch,o.status,o.lease FROM plans p JOIN occurrences o ON o.plan=p.id WHERE p.id=? AND o.id=?",
                           (run["plan"],run["id"])).fetchone()
            if not row or not row["enabled"] or row["epoch"]!=run["epoch"] or row["status"]!="running" or row["lease"]<=self.clock() or self.clock()>run["spec"]["end"]:raise Cancelled()
            if not inside(spec,self.clock()):raise Cancelled()
            if retry:
                prior=db.execute("SELECT id,status,attempts FROM send_grants WHERE plan=? AND target=? AND context_revision=?",(run["plan"],target,revision)).fetchone()
                if prior:
                    if prior["status"]!="not_submitted" or prior["attempts"]>=2:return None
                    changed=db.execute("UPDATE send_grants SET occurrence=?,status='reserved',attempts=attempts+1 WHERE id=? AND status='not_submitted'",(run["id"],prior["id"]))
                    return prior["id"] if changed.rowcount else None
            count=db.execute("SELECT count(*) FROM send_grants WHERE plan=?",(run["plan"],)).fetchone()[0]
            if count>=auto["max_sends"]:return None
            ident=uuid4().hex
            result=db.execute("INSERT OR IGNORE INTO send_grants(id,plan,occurrence,target,context_revision,status) VALUES(?,?,?,?,?,'reserved')",
                              (ident,run["plan"],run["id"],target,revision))
            return ident if result.rowcount else None

    def record_send(self,ident,status):
        if status not in {"submitted","unknown","not_submitted"}:raise ValueError("提交状态无效")
        with database(self.work,True) as db:db.execute("UPDATE send_grants SET status=? WHERE id=? AND status='reserved'",(status,ident))

    def finish(self,run,outcome,reason=""):
        with database(self.work,True) as db:
            if outcome=="device_wait":
                item=db.execute("SELECT used_calls,used_items FROM occurrences WHERE id=?",(run["id"],)).fetchone()
                if not item or item["used_calls"] or item["used_items"] or db.execute("SELECT 1 FROM send_grants WHERE occurrence=?",(run["id"],)).fetchone():
                    outcome,reason="partial","本轮已处理部分工作，保留结果。"
            db.execute("UPDATE occurrences SET status=?,reason=? WHERE id=? AND status='running'",(outcome,reason,run["id"]))
            row=db.execute("SELECT * FROM plans WHERE id=?",(run["plan"],)).fetchone()
            if row["epoch"]!=run["epoch"] or not row["enabled"]:return
            count=db.execute("SELECT count(*) FROM occurrences WHERE plan=? AND status NOT IN ('missed','device_wait')",(run["plan"],)).fetchone()[0]
            if outcome=="device_wait" and reason.startswith(("手机通话中","系统锁屏界面暂无法确认；未输入密码","手机正在输入")):
                # Call/pre-entry lock waits are bounded by the plan and do not spend a run.
                sooner=int(self.clock())+15
                if row["due"] is not None and sooner<row["due"] and inside(run["spec"],sooner):
                    db.execute("UPDATE plans SET due=? WHERE id=?",(sooner,run["plan"]))
            stop=outcome in {"done","scope_changed"} or row["due"] is None or count>=run["spec"]["max_runs"]
            if stop:db.execute("UPDATE plans SET enabled=0,due=NULL,state=? WHERE id=?",
                               ("completed" if outcome=="done" else "paused" if outcome=="scope_changed" else "expired",run["plan"]))
            else:db.execute("UPDATE plans SET state='waiting' WHERE id=?",(run["plan"],))

    def tick(self,provider_factory=None):
        run=self.claim()
        if not run:return None
        outcome,reason="partial","本轮达到数量或次数上限"
        try:
            if not self.configuration_valid(run):raise ScopeChanged()
            config=model.settings(run["spec"]["model"])
            provider=provider_factory(config) if provider_factory else model.create_provider(self.work,config,lambda:self.current(run))
            if run["spec"]["kind"]=="wechat":
                from .wechat_watch import drive
                outcome,reason=drive(self,run,provider)
            else:outcome,reason=drive_assistant(self,run,provider)
        except PhoneOwnerActive:outcome,reason="device_wait","手机正在输入，等待人工操作结束；未触碰当前输入框。"
        except PhoneCallActive:outcome,reason="device_wait","手机通话中，等待电话结束；保留已完成内容。"
        except PhoneCallStateUnknown:outcome,reason="device_wait","暂无法确认通话状态，等待恢复。"
        except ScopeChanged:outcome,reason="scope_changed","模型配置或客服范围已改变，计划暂停，需重新确认"
        except (Cancelled,model.ModelCancelled):outcome,reason="cancelled","计划已暂停或本轮已结束"
        except model.ModelConnectionError as exc:outcome,reason="failed",model.CONNECTION_MESSAGES[exc.code]+"保留已有结果。"
        except model.ModelUnavailable:outcome,reason="failed","模型暂不可用，保留已有结果"
        except model.ModelTimeout:outcome,reason="failed","模型超时，保留已有结果"
        except model.ModelInvalid:outcome,reason="failed","模型返回无效，未写入本批"
        except records.StaleRevision:outcome,reason="partial","任务已由其他操作更新，本轮结束"
        except Exception:outcome,reason="failed","本轮未完成，已保存内容不变"
        if not self.configuration_valid(run):outcome,reason="scope_changed","模型配置已更改，未继续执行本轮"
        self.finish(run,outcome,reason)
        return {"plan":run["plan"],"outcome":outcome,"reason":reason}

def drive_assistant(scheduler,run,provider):
    spec=run["spec"]; deadline=time.monotonic()+min(spec["seconds"],max(0,spec["end"]-scheduler.clock()))
    remaining=spec["max_items"]
    for _ in range(spec["max_calls"]):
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
        settings={k:v for k,v in batch["settings"].items() if k not in {"memory","knowledge_refs"}}
        request={"phase":batch["phase"],"goal":batch["goal"],"settings":settings,"private":False,"items":entries}
        scheduler.reserve_call(run,len(entries))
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
