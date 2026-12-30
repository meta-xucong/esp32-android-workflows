"""Coordinate existing leases. No new task queue or platform permissions."""
import json
import re
from pathlib import Path

from .. import live


def board(spec):
    value=spec.get("esp32_board")
    return value if isinstance(value,str) and re.fullmatch("[a-f0-9]{64}",value) else None


def session_capable(spec):
    return bool(board(spec) and spec["kind"] in {"public_review","mobile_agent"}
                and spec.get("platforms") in (["douyin"],["xhs"]) and spec.get("end") is not None)


def unlock_target(work,spec):
    """Bind a single-use challenge to the authorized HID route, with no saved PIN fallback."""
    from . import ble_navigation,mobile_agent,public_plan
    from .scheduler import ScopeChanged
    if not session_capable(spec):raise ScopeChanged()
    alias=spec["device"]
    if spec["kind"]=="public_review":
        access,link,settings,_=public_plan.unchanged(work,spec)
    else:
        bound=mobile_agent.unchanged(work,spec)
        access,link=ble_navigation.route(work,alias)
        path=Path(access.binding(alias)["config"]).resolve()
        if str(path)!=spec["config"]:raise ScopeChanged()
        settings=live.binding(path,alias)[0]
        if settings["_binding"]!=bound["binding"]:raise ScopeChanged()
    if link["board_sha256"]!=board(spec) or settings["ble_navigation"]!=link:raise ScopeChanged()
    access.device_unlocks=None
    return access,settings["_binding"]


def recover_lock(scheduler,run,reason):
    """Only after explicit lock evidence and after releasing phone/serial ownership."""
    from .scheduler import DEVICE_WAIT_REASONS,run_seconds
    from .wechat_watch import Stop
    import time
    spec=run["spec"]
    if not (session_capable(spec) and spec.get("session_unlock")
            and reason in {DEVICE_WAIT_REASONS[k] for k in ("manual","locked","sleeping","lock_screen_unavailable")}):
        return reason
    if not scheduler.unlock_broker:return DEVICE_WAIT_REASONS["authorization_required"]
    stop=Stop(lambda:scheduler.current(run),time.monotonic()+min(55,run_seconds(spec,scheduler.clock())))
    status=scheduler.unlock_broker(run,stop)
    if status=="ready":return "短暂停顿 · 已正常解锁，接续原待办。"
    return DEVICE_WAIT_REASONS.get(status,DEVICE_WAIT_REASONS["unknown"])


def enroll(spec):
    spec={k:v for k,v in spec.items() if k not in ("esp32_board","esp32_peer","esp32_phone")}
    if not spec.get("platforms") or any(p not in ("xhs","douyin") for p in spec["platforms"]):return spec
    if spec["kind"]=="mobile_agent":
        if not spec["bound"].get("hid_profile"):return spec
    elif spec["kind"]!="public_review":return spec
    settings=live.binding(Path(spec["config"]),spec["device"])[0]
    link=settings.get("ble_navigation",{})
    value=link.get("board_sha256")
    if value:
        spec["esp32_board"]=value
        if "peer" in link:
            from ..device.hid_profile import validate_binding
            validate_binding(link)
            spec.update(esp32_peer=link["peer"],esp32_phone=link["phone_sha256"])
    return spec


def independent(first,second):
    # Only disjoint, separately authorized native inbox plans may share a phone.
    return (board(first) and board(first)==board(second)
            and not first.get("service_plan") and not second.get("service_plan")
            and first["device"]==second["device"] and first["identity"]==second["identity"]
            and first["bound"]["hid_profile"]==second["bound"]["hid_profile"]
            and first["bound"]["binding"]==second["bound"]["binding"]
            and all((p.get("auto") or {}).get("decider")=="codex_session" for p in (first,second))
            and {tuple(p["platforms"]) for p in (first,second)}=={("xhs",),("douyin",)})


def priority(spec,due):
    # A private scan gets up to a minute's head start. Older work still wins.
    return due-(60 if board(spec) and spec["kind"]=="mobile_agent" else 0)


def lane(spec):
    tag,phone=spec.get("esp32_peer"),spec.get("esp32_phone")
    if (board(spec) and isinstance(tag,str) and re.fullmatch("[a-f0-9]{24}",tag)
            and isinstance(phone,str) and re.fullmatch("[a-f0-9]{64}",phone)):
        return (tag,phone)


def available(spec,busy):
    # A legacy lease owns the whole board. A multiplexed board owns two
    # lanes. Matching a physical handset always wins over alias differences.
    radio=board(spec)
    if not radio:return True
    key=lane(spec)
    peers=0
    for other in busy:
        old=lane(other)
        if key and old and key[1]==old[1]:return False
        if radio!=board(other):continue
        if (not key or not old or key[0]==old[0] or spec["device"]==other["device"]
                or (spec.get("identity") and spec["identity"]==other.get("identity"))):
            return False
        peers+=1
    return peers<2


def separate_inbox_versions(old,new):
    """A paused watch from a prior device revision remains read-only history.

    Allow a *freshly captured* native inbox to have its own plan. Never copy
    baselines, scopes, grants or pending messages from the paused watch.
    """
    if (old.get("kind")!="mobile_agent" or new.get("kind")!="mobile_agent"
            or old.get("device")!=new.get("device") or old.get("identity")!=new.get("identity")
            or not new.get("identity") or old.get("platforms")!=new.get("platforms")
            or new["platforms"] not in (["xhs"],["douyin"])):
        return False
    for plan in (old,new):
        auto=plan.get("auto") or {}
        link=(plan.get("bound") or {}).get("binding") or {}
        if (plan.get("service_plan") or plan.get("goal") or auto.get("decider")!="codex_session"
                or not (auto.get("xhs_incoming") if plan["platforms"]==["xhs"] else auto.get("media_targets"))
                or not link.get("stable") or link.get("device_id")!=new["identity"] or not link.get("revision")):
            return False
    return (old["bound"].get("physical_key")==new["bound"].get("physical_key")
            and bool(new["bound"].get("physical_key"))
            and old["bound"]["binding"]["revision"]!=new["bound"]["binding"]["revision"])


def same_public_phone(first,second):
    return (first["kind"]==second["kind"]=="public_review" and board(first)
            and board(first)==board(second) and first["device"]==second["device"]
            and first.get("identity") and first["identity"]==second.get("identity")
            and first.get("hardware") and first["hardware"]==second.get("hardware")
            and first.get("physical_key") and first["physical_key"]==second.get("physical_key")
            and first.get("binding") and first["binding"]==second.get("binding")
            and first.get("persona") and first["persona"]==second.get("persona")
            and lane(first)==lane(second)
            and {tuple(s.get("platforms",())) for s in (first,second)}=={("xhs",),("douyin",)})


def save_turn(db,row,run,outcome,now):
    """Only one incoming lease may receive the prior public window on this phone."""
    if not board(run["spec"]) or run["spec"]["kind"]!="public_review":return
    target=run.get("public_peer")
    ticket=None
    waiting=run.get("public_resume") or run.get("public_pending")
    if outcome=="device_wait" and waiting and row["enabled"] and row["due"] is not None:
        # A short retry takes precedence over a competing app. A suspended
        # task never owns the foreground lock during the wait.
        if row["due"]>now+15:return
        target=(row["id"],row["epoch"])
        until=row["due"]+6
    elif outcome=="done" and target and run.get("public_exit") and run["spec"].get("end") is not None:
        until=min(now+120,run["spec"]["end"])
        ticket=json.dumps(run["public_exit"])
    else:return
    db.execute("INSERT OR REPLACE INTO public_turns VALUES(?,?,?,?,?,?,?,?)",
               (row["resource"],run["plan"],run["epoch"],run["id"],*target,until,ticket))


def take_turn(db,row,run,now):
    """Consume in the claim transaction, before a worker can issue any action."""
    old=db.execute("SELECT * FROM public_turns WHERE resource=?",(row["resource"],)).fetchone()
    if not old:return
    db.execute("DELETE FROM public_turns WHERE resource=?",(row["resource"],))
    if (not old["ticket"] or old["expires"]<=now or old["target"]!=row["id"]
            or old["target_epoch"]!=row["epoch"] or run["spec"]["kind"]!="public_review"):return
    source=db.execute("SELECT p.spec FROM plans p JOIN occurrences o ON p.last_run=o.id "
                      "WHERE p.id=? AND p.epoch=? AND o.id=? AND o.status='done' AND p.state='completed'",
                      (old["source"],old["source_epoch"],old["occurrence"])).fetchone()
    if not source:return
    try:
        spec=json.loads(source["spec"])
        if not same_public_phone(spec,run["spec"]):return
        stamp,seconds,created=json.loads(old["ticket"])
        if (not isinstance(stamp,str) or not re.fullmatch("[0-9a-f]{64}",stamp)
                or type(seconds) is not int or type(created) not in (int,float)
                or not 0<=now-created<=120):return
    except (KeyError,ValueError,TypeError):return
    run["public_transfer"]=(spec["platforms"][0],stamp,seconds,created)


def candidates(db,now,plan_id):
    busy=[json.loads(row[0]) for row in db.execute(
        "SELECT p.spec FROM plans p JOIN occurrences o ON o.plan=p.id WHERE o.status='running'")]
    due=[]
    retained={r["resource"]:r["target"] for r in db.execute(
        "SELECT t.resource,t.target FROM public_turns t JOIN plans p ON p.id=t.target "
        "WHERE t.expires>? AND t.ticket IS NULL AND p.enabled=1 AND p.epoch=t.target_epoch AND p.last_run=t.occurrence",
        (now,))}
    for row in db.execute("SELECT * FROM plans WHERE enabled=1 AND due<=?",(now,)):
        if plan_id is not None and row["id"]!=plan_id:continue
        spec=json.loads(row["spec"])
        if spec["kind"]=="public_review" and retained.get(row["resource"],row["id"])!=row["id"]:continue
        if not available(spec,busy):continue
        due.append((priority(spec,row["due"]),row["due"],row["id"],row,spec))
    return [(row,spec) for *_,row,spec in sorted(due)]


def peer(scheduler,run,*,urgent=False):
    from .scheduler import database,inside,until_stopped
    spec=run["spec"]
    if not board(spec):return False
    now=scheduler.clock()
    with database(scheduler.work) as db:
        if urgent:
            spent=db.execute("SELECT count(*) FROM occurrences WHERE plan=? AND status NOT IN ('missed','device_wait')",
                             (run["plan"],)).fetchone()[0]
            # Do not consume the last slot needed to finish the public task.
            if not until_stopped(spec) and spent>=spec["max_runs"]:return False
        for row in db.execute("SELECT spec,due,id,epoch FROM plans WHERE id<>? AND enabled=1 AND due IS NOT NULL ORDER BY due,id",(run["plan"],)):
            other=json.loads(row["spec"])
            if (board(other)!=board(spec) or spec["identity"]!=other["identity"]
                    or other["platforms"]==spec["platforms"] or not inside(other,now)):continue
            if not urgent or (row["due"]<=now and other["kind"]=="mobile_agent"):
                if not urgent and same_public_phone(spec,other):
                    run["public_peer"]=(row["id"],row["epoch"])
                return True
    return False


def reschedule(db,row,spec,now,delay):
    """Keep the pending work, within the original time window and budgets."""
    from .scheduler import inside,until_stopped
    if not board(spec) or not row["enabled"] or not inside(spec,now):return False
    due=int(now)+delay
    if not until_stopped(spec):due=min(due,spec["end"]-1)
    if due<=now or not inside(spec,due):return False
    if row["due"] is not None and now<row["due"]<=due:return False
    db.execute("UPDATE plans SET due=?,state='waiting' WHERE id=?",(due,row["id"]))
    return True


def recover_idle(db,occ,now):
    # No model call, user item or publication reservation was consumed.
    row=db.execute("SELECT * FROM plans WHERE id=? AND epoch=? AND enabled=1",(occ["plan"],occ["epoch"])).fetchone()
    if not row:return False
    spec=json.loads(row["spec"])
    if not board(spec) or occ["used_calls"] or occ["used_items"] or db.execute(
            "SELECT 1 FROM send_grants WHERE occurrence=?",(occ["id"],)).fetchone():return False
    if not reschedule(db,row,spec,now,3) and row["due"] is None:return False
    db.execute("UPDATE occurrences SET status='device_wait',reason='进程中断，保留未用额度和原进度' WHERE id=?",(occ["id"],))
    db.execute("UPDATE plans SET state='waiting' WHERE id=?",(row["id"],))
    return True
