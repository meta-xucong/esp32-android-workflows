"""Draft-only public research on the existing worker, one durable cursor per plan."""
from dataclasses import replace
import json
from pathlib import Path
import re
from threading import Event, Thread
import time

from . import model, public_review as pub, reply_context
from .scheduler import Cancelled, DEVICE_WAIT_REASONS, Scheduler, ScopeChanged
from .. import live, runtime
from ..device.commands import HidUncertain
from ..device.hid_progress import digest

LABELS={"xhs":"小红书","douyin":"抖音"}


def waiting_message(reason,run):
    """Describe the public review journal without copying the private inbox's status."""
    start=reason.removesuffix("；尚未读取消息。").rstrip("。")
    where=run.get("public_stage")
    phase={"plan":"选择关键词","launch":"打开应用","seek":"找到搜索入口","field":"输入关键词",
           "submit":"提交搜索","results":"读取搜索结果","choose":"选择作品","open":"打开选中的作品",
           "detail":"查看作品详情","read":"读取评论","scroll":"继续看评论","draft":"拟回复",
           "return":"返回原列表","more":"浏览更多结果","next":"安排下一轮","restart":"返回搜索页"}.get(where)
    saved=run.get("public_saved")
    detail=""
    if saved:
        selected,comments,drafts=saved
        detail=(f"已选 {selected} 篇，"+(f"已读 {comments} 条评论" if comments else "尚未读到评论")+
                f"，已保存 {drafts} 条本地草稿。") if selected else "尚未选定作品。"
    return start+"。"+detail+(f"恢复后将{phase}。" if phase else "")


def route(work,alias,platform):
    access,link=pub.navigation.route(work,alias)
    path=Path(access.binding(alias)["config"]).resolve()
    settings=live.binding(path,alias)[0]
    if not settings["_binding"].get("stable") or not link.get("pointer"):
        raise ValueError("请先绑定手机并校准 ESP32 鼠标")
    profile=reply_context.resolve(work,settings)
    frozen=dict(config=str(path),binding=settings["_binding"],physical_key=settings["_lock_key"],
                identity=settings["_binding"]["device_id"],hardware=digest(link),
                persona=reply_context.token(profile),profiles=digest(settings.get("apps",{}).get(platform,{})))
    return frozen,access,link,settings,profile


def unchanged(work,spec):
    try:
        if spec.get("platforms") not in (["douyin"],["xhs"]):raise ScopeChanged()
        bound,*parts=route(work,spec["device"],spec["platforms"][0])
        if (any(spec[k]!=v for k,v in bound.items()) or spec.get("auto") is not None
                or spec["kind"]!="public_review" or spec["mode"]!="esp32"):
            raise ScopeChanged()
        return parts
    except (ValueError,KeyError,TypeError,OSError,live.DeviceNotConfigured,runtime.DeviceMismatch,
            pub.LinkError,reply_context.ConfigurationError) as exc:
        raise ScopeChanged() from exc


def authorize(work,spec,config):
    unchanged(work,spec)
    if spec.get("decider")=="codex_session":
        from .codex_session import local
        local(work,config,spec["platforms"][0],lambda:True)
        if "model" in spec and model.settings(spec["model"])!=config:raise ScopeChanged()
        return config
    if config.provider!="openai":
        raise ValueError("独立找帖需要已配置的兼容 API，本机交接需助手在线")
    model.require_social_private(config)
    if config!=model.load_settings(work):raise ScopeChanged()
    config=replace(config,allow_private=False)
    if "model" in spec and model.settings(spec["model"])!=config:
        raise ValueError("原计划绑定的接口或模型已变化，请另建计划")
    model.create_provider(work,config)  # credential availability only, no HTTP request
    return config


def create(sch,args,*,console=None):
    platform=args.app
    bound,*_=route(sch.work,args.device,platform)
    options=dict(goal=args.goal,keyword=args.keyword,pages=args.pages,limit=args.drafts,posts=args.posts,comments=args.comments,
                 rounds=args.rounds if args.rounds is not None else min(args.runs,10),result_pages=args.result_pages)
    task=pub.new_task(args.device,platform,scope="",seconds=args.seconds,**options)
    if options["rounds"]>args.runs:raise ValueError("计划次数应覆盖全部轮次")
    if console:
        if Path(console.binding(args.device)["config"]).resolve()!=Path(bound["config"]):raise ScopeChanged()
        console.ready(args.device,original={"mode":"adb","binding":bound["binding"]})
    spec=dict(kind="public_review",task=None,mode="esp32",name=LABELS[platform]+"找帖拟稿 · "+args.goal,
              device=args.device,platforms=[platform],review=options,**bound)
    if getattr(args,"codex",False):
        spec["decider"]="codex_session"
        authorize(sch.work,spec,model.load_settings(sch.work))
    return sch.create_spec(spec,"mobile-agent/"+bound["physical_key"],dict(
        interval_minutes=args.interval_minutes,days=args.days,max_runs=args.runs,seconds=args.seconds,
        max_items=args.posts,max_calls=task["call_limit"]//task["rounds"]))


def journal(work,ident):
    if not re.fullmatch("[0-9a-f]{32}",ident):raise ScopeChanged()
    return Path(work)/".local"/"public-review"/"plans"/(ident+".json")


def saved_progress(s):
    rows=pub.batch.records(s)
    return dict(public_stage=s["stage"],public_saved=(len(rows),sum(len(w["comments"]) for w in rows),
                                                      sum(len(w["drafts"]) for w in rows)))


def interrupted_progress(work,spec,old):
    """Only a checkpoint from this occurrence can continue after losing its worker."""
    try:
        s=json.loads(journal(work,old["plan"]).read_text("utf8"))
        attempt,baseline=s["worker_pass"]
        if (attempt!=old["id"] or type(baseline) is not int or not 0<=baseline<=len(s["works"])
                or s["version"]!=1 or s["device"]!=spec["device"] or [s["platform"]]!=spec["platforms"]
                or s["flight"] is not None or s["status"] not in ("running","waiting")
                or not pub.batch.matches_plan(s,spec,old["plan"])):return None
        return dict(public_items=len(s["works"])-baseline,**saved_progress(s))
    except (OSError,KeyError,ValueError,TypeError,AttributeError,ScopeChanged):return None


def progress(work,plan):
    path=journal(work,plan["id"])
    if not path.exists():return None
    try:
        state=json.loads(path.read_text(encoding="utf8"))
        if (state["device"]!=plan["device"] or [state["platform"]]!=plan["platforms"]
                or state.get("plan")!=plan["id"]):return None
        info=pub.batch.totals(state)
        for item,row in zip(info["items"],pub.batch.records(state)):
            original={r["id"]:r for r in row["comments"]}
            item["replies"]=[dict(text=d["text"],source=original[d["comment_id"]].get("text") or "图片评论",
                                   context=original[d["comment_id"]].get("context","")) for d in row["drafts"]]
        return info
    except (OSError,KeyError,ValueError,TypeError):return None


def command(args):
    from .. import assistant_worker
    sch=Scheduler(args.work_dir)
    try:
        if args.goal:
            plan=create(sch,args)
        else:
            matches=[p for p in sch.list() if p["kind"]=="public_review" and
                     p["device"]==args.device and p["platforms"]==[args.app]]
            if not matches:raise ValueError("没有这个手机和平台的找帖计划")
            ident=matches[0]["id"]
            if args.enable_plan:
                plan=sch.enable(ident,True,authorized=True,configuration=model.load_settings(sch.work))
                assistant_worker.launch(sch.work)
            elif args.stop:plan=sch.enable(ident,False)
            elif args.cancel_plan:plan=sch.cancel(ident)
            elif args.status:plan=matches[0]
            else:raise ValueError("使用启用计划继续原进度")
        path=journal(sch.work,plan["id"])
        progress=pub.summary(path,json.loads(path.read_text(encoding="utf8"))) if path.is_file() else None
        return dict(status="completed",plan=plan,progress=progress,sent=0)
    except (pub.LinkError,ValueError,LookupError,ScopeChanged,pub.AccessError,model.ModelUnavailable,
            reply_context.ConfigurationError,live.DeviceNotConfigured,OSError) as exc:
        return dict(status="failed",reason=str(exc) if isinstance(exc,(pub.LinkError,ValueError)) else type(exc).__name__,sent=0)


def drive(sch,run,provider):
    from ..device.queue import Foreground
    lock=Foreground("public-review/"+run["plan"],sch.work/".local"/"public-review"/"plans")
    if not lock.try_acquire():return "device_wait","手机正忙，原计划仍在释放设备"
    try:return _drive(sch,run,provider)
    finally:lock.release()


def _drive(sch,run,provider):
    spec=run["spec"]
    if not sch.current(run):raise Cancelled()
    access,link,settings,profile=unchanged(sch.work,spec)
    from ..console.device_unlock import DeviceUnlocks
    access.device_unlocks=None if spec.get("session_unlock") else DeviceUnlocks(sch.work)
    config=model.load_settings(sch.work)
    if spec.get("decider")=="codex_session":
        if config.provider!="harness" or not config.allow_private:raise ScopeChanged()
    elif config.provider!="openai" or not config.allow_social_private:raise ScopeChanged()
    platform=spec["platforms"][0]
    path=journal(sch.work,run["plan"])
    scope=digest([pub.signature(settings,link,profile,config,platform),run["plan"],spec["review"],spec["end"]])
    if path.exists():
        try:s=json.loads(path.read_text(encoding="utf8"))
        except ValueError:return "scope_changed","原进度不可读取，未重新开始"
        if (not isinstance(s,dict) or tuple(s.get(k) for k in ("scope","device","platform","version"))
                !=(scope,spec["device"],platform,1) or s.get("flight",True) or s.get("status")=="uncertain"
                or not pub.batch.matches_plan(s,spec,run["plan"])):
            return "scope_changed","设备、任务范围或上次键鼠结果待核实，保留进度，未重放"
        if s["stage"]=="done":return "done","已完成，草稿已保存在本机"
    else:
        s=pub.new_task(spec["device"],platform,scope=scope,seconds=spec["seconds"],**spec["review"])
        s.update(until=spec["end"],plan=run["plan"])
        s["call_limit"]=spec["max_calls"]*spec["max_runs"]
    stopped,closed=Event(),Event()
    def watch():
        while not closed.wait(.25):
            try:
                if sch.current(run):continue
            except Exception:pass
            stopped.set()
            return
    job=pub.Review(sch.work,path,s,access,link,settings,profile,config,provider,stopped)
    now=sch.clock()
    remaining=run.get("public_seconds",spec["seconds"])-max(0,now-run.get("public_started",now))
    job.deadline=time.monotonic()+max(0,min(remaining,spec["end"]-now))
    def reserve():
        try:sch.reserve_call(run,0)
        except ValueError:raise pub.LinkError("decision_budget") from None
    job.reserve=reserve
    job.current=lambda:sch.current(run)
    job.scheduled=True
    from . import dispatch, public_continuation
    if dispatch.board(spec):
        job.clock=sch.clock
        job.incoming_turn=run.get("public_transfer")
        job.handoff=lambda urgent=False:dispatch.peer(sch,run,urgent=urgent)
    previously_completed=len(s["works"])
    s["worker_pass"]=[run["id"],previously_completed]
    previous_actions,previous_calls=s["actions"],s["calls"]
    monitor=Thread(target=watch,daemon=True)
    monitor.start()
    try:
        try:job.run()
        except (pub.AccessError,pub.LinkError) as exc:
            reason=exc.status if isinstance(exc,pub.AccessError) else str(exc)
            if s["flight"] or reason=="hid_unknown":raise HidUncertain from None
            if reason in pub.RETRY or reason in DEVICE_WAIT_REASONS:
                run["public_pending"]=public_continuation.pending(job,reason,previous_actions,previous_calls)
                return "device_wait",DEVICE_WAIT_REASONS.get(reason,"手机暂不可用，保留原进度")
            if dispatch.board(spec) and public_continuation.defer(job,reason):
                run["public_resume"]=True
                return "device_wait","当前页面暂时无法继续，保留本轮进度"
            if reason in {"scope_changed","search_submission_interrupted","protected_screen","existing_editor","protected_editor","wrong_board","wrong_phone","unlock_failed"}:
                return "scope_changed","已暂停，需核对原设备、前台或已有输入，未替换内容"
            return "partial","本轮未完成，保留已读作品和待办"
        except (model.ModelTimeout,model.ModelConnectionError) as exc:
            if s["flight"]:raise HidUncertain from None
            if isinstance(exc,model.ModelConnectionError) and exc.code not in {"network","upstream","timeout"}:
                raise
            # One transport retry for this pending public decision. Never a
            # substitute endpoint, new query, or replay of a phone operation.
            decision=[s["round"],s["stage"],s["result_page"],s["page"],s["round_count"]]
            if s.get("model_wait")==decision:raise
            s["model_wait"]=decision
            run["public_pending"]=public_continuation.pending(job,"provider_unavailable",previous_actions,previous_calls)
            job.trace("interruption",reason="model_timeout" if isinstance(exc,model.ModelTimeout) else exc.code)
            return "device_wait","模型连接暂时中断，等待恢复"
        except (pub.StopRequested,pub.orchestrator.Stopped,model.ModelCancelled):
            if not sch.current(run):raise Cancelled() from None
            return "partial","本次时间已到，下次从当前待办接续"
        if not sch.current(run):raise Cancelled()
        info=pub.batch.totals(s)
        return ("done" if s["stage"]=="done" else "partial",
                f'已选 {info["selected"]} 篇，读到 {info["observed"]} 条评论，保存 {info["drafted"]} 条草稿，未发送')
    except HidUncertain:
        s.update(status="uncertain",reason="hid_unknown")
        return "scope_changed","上次键鼠操作结果未知，已保留进度，未重放"
    finally:
        closed.set()
        monitor.join(timeout=.5)
        if s["stage"]!="done" and s["status"]!="uncertain":
            s["status"]="paused" if stopped.is_set() else "waiting"
        run["public_items"]=len(s["works"])-previously_completed+int(s["stage"]=="done" and bool(s.get("post")))
        pub.save(path,s)
        if job.release_proof:run["public_exit"]=job.release_proof
        run["public_actions"]=s["actions"]-previous_actions
        run.update(saved_progress(s))
