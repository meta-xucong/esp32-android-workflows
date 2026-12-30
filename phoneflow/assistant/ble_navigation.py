"""Host-bound Agent capability for continuous, cancellable BLE navigation."""
from contextlib import contextmanager, nullcontext
from pathlib import Path
import re
from threading import Event
import time
import sqlite3
from uuid import uuid4

from .orchestrator import Commander, Tool, Stopped
from . import ble_interruptions as interruptions
from . import visual_interruptions as vision
from ..adapters import hid_navigation
from .. import live, runtime, templates
from ..console.access import Access, AccessError
from ..device import ble_navigation as ble, ble_observation as observe, human_priority, screen
from ..device.android import Android, LayoutUnavailable
from ..device.hid_vision import Ambiguous
from ..device import hid_control
from ..device import hid_progress
from ..device.hid_profile import validate_binding
from ..device.commands import BudgetExpired, CommandError, Control, StopRequested, HidUncertain, UserActionRequired

SOCIAL = ("xhs", "douyin")
ACTIONS = ("move", "scroll", "tab", "down", "page", "next")
NEUTRAL = "org.phoneflow.benchneutral"


def route(work, alias):
    from ..console.__main__ import default_configs
    devices, meta, _ = templates.device_catalog(default_configs(Path(work) / "config"))
    if alias not in devices:
        raise ble.LinkError("unknown_device")
    settings = live.binding(devices[alias][0], alias)[0]
    link = validate_binding(settings.get("ble_navigation"))
    access = Access(devices, identities={alias: meta[alias]["identity"]},
                    profiles={alias: meta[alias]["profiles"]},
                    reply_profiles={alias: meta[alias]["reply_profile"]})
    access.hid_routes={alias:link}
    return access, link


def launch(phone, package):
    """Explicit test fixture only. Social navigation uses the HID launcher."""
    intent = ("-a", "android.intent.action.MAIN", "-c", "android.intent.category.LAUNCHER")
    info = phone.shell("cmd", "package", "resolve-activity", "--brief", *intent, package)
    names = [line.strip() for line in info.decode("utf8", "replace").splitlines()
             if re.fullmatch(re.escape(package) + "/[A-Za-z0-9_.$]+", line.strip())]
    if len(names) != 1:
        raise ble.LinkError("no_launcher")
    phone.start("-W", *intent, "-n", names[0], _test_launch=True)
    phone.pause(1.9)


def launch_social(phone,package):
    ctl=hid_control.controller(phone)
    if not ctl or package not in (human_priority.APPS["xhs"],human_priority.APPS["douyin"]):
        raise ble.LinkError("missing_binding")
    ctl.open_app(package)
    phone.pause(1.45)


def select(actions, *, neutral=False):
    allowed = ("move", "f8", "scroll") if neutral else ACTIONS
    if (type(actions) is not tuple or not 1 <= len(actions) <= 4
            or any(type(a) is not str or a not in allowed for a in actions)):
        raise ble.LinkError("invalid_batch")
    return actions


def _browse_target(phone, package):
    observe.require_target(phone, package)
    if package != NEUTRAL and getattr(phone, "_hid_modal_hint", None) is True:
        raise ble.LinkError("optional_dialog")


@contextmanager
def _positioning(result):
    # Handle this inside Access.target. Its generic HID error cannot prove
    # that the button is still up. Never infer a miss from an absent receipt.
    try:
        yield
    except hid_control.PointerMiss as exc:
        result["positioning"]={"reason":str(exc),"moves":exc.moves,"pressed":False}
        raise ble.LinkError(str(exc)) from None


def _prepare(phone,alias,link):
    from .hid_setup import maintenance_screen
    return maintenance_screen(phone,alias,link,wake=True)


def _resume_launcher(phone,package):
    """A reboot can leave the launcher in front. Never displace a different app."""
    hid=hid_control.controller(phone)
    if not hid:return
    component=observe.foreground(phone)
    # The adapter checks the exact resolved HOME component again, including
    # OEM launchers which are unknown to the generic foreground classifier.
    if component and component[0] not in hid_control.APPS:
        token=hid_progress.ACTIVE.set(None)
        try:
            hid.open_app(package,launcher_only=True)
            phone.pause(1.6)
        except HidUncertain:
            raise ble.LinkError("recovery_unknown") from None
        finally:
            hid_progress.ACTIVE.reset(token)


def execute(access, link, alias, platform, actions, *, stop, deadline, setup=False,
            diagnose=False, neutral=False, recovering=False):
    """No generic input bridge. Android prepares the test and observes its effects."""
    if not (platform in SOCIAL and not neutral or platform == "neutral" and neutral and diagnose):
        raise ble.LinkError("invalid_platform")
    actions = select(actions, neutral=neutral)
    package = NEUTRAL if neutral else human_priority.APPS[platform]
    receipts = []
    result = {"status": "blocked", "transport": "esp32_ble_hid", "actions": receipts,
              "adb_launched_app": False}
    try:
        if deadline <= time.monotonic() or stop.is_set():
            raise ble.LinkError("cancelled")
        with access.target(alias, writing=True, stop=stop, allow_bound_usb=True,
                           timeout=min(48, deadline - time.monotonic())) as (phone, _):
            if isinstance(phone, Android):
                hid_control.require_binding(phone, link)
                if not neutral:
                    phone.hid.target(package)
            hid_control.check_phone(phone, link)
            # Waking a sleeping bound phone may itself need the serial port.
            if _prepare(phone,alias,link).status != "ready":
                raise ble.LinkError("locked")
            if recovering and not setup and not neutral:
                _resume_launcher(phone,package)
            if setup and not neutral:
                launch_social(phone,package)
                result["hid_launch_requested"]=True
            with ble.bound_link(link) as wire:
                board = link["board_sha256"]
                state = ble.status(wire)
                ble.check_board(state, board)
                if phone.owner_state is None:
                    raise ble.LinkError("missing_owner_guard")

                def guard():
                    phone.control.remaining()
                    phone.owner_state.guard(phone.owner_stamp)

                def bind(current):
                    return hid_control.bind(phone, wire, current, board, result)

                if phone.owner_first:
                    human_priority.initial_touch_guard(phone, phone.owner_state)
                    phone.owner_first = False
                state, identity, nodes = bind(state)
                if setup and neutral:
                    guard()
                    phone.guard_call(force=True)
                    launch(phone, package)
                    result["adb_launched_app"] = True
                slide = None
                if "next" in actions:
                    slide = hid_navigation.next_page(phone,platform)
                    if state["v"]!=3:
                        raise ble.LinkError("m53_firmware_required")
                def notice(tree):
                    hid = hid_control.controller(phone)
                    if hid and interruptions.modal(tree, package, hid.display()):
                        raise ble.LinkError("optional_dialog")

                if diagnose and not neutral:
                    _browse_target(phone, package)
                    old_focus, new_focus = [], []
                    before = observe.anchors(phone, package, focus=old_focus, on_tree=notice)
                capture = observe.monitor(phone, nodes, actions, result) if diagnose else nullcontext()

                expected_count = state["count"]
                with capture:
                    for index, action in enumerate(actions):
                        if index:
                            phone.pause(.68)
                        guard()
                        if action!="next":
                            phone.guard_call(force=True)
                            _browse_target(phone, package)
                        state = ble.status(wire)
                        ble.check_board(state,board)
                        if state["boot"]!=identity[1]:
                            raise ble.LinkError("connection_changed")
                        if state["v"] >= 2 and not state["window"] and not diagnose:
                            # Only a not-yet-issued action can cross a disconnect.
                            # A diagnostic monitor is tied to the old Android event node.
                            state, identity, nodes = bind(state)
                            expected_count = state["count"]
                            phone.guard_call(force=True)
                            _browse_target(phone, package)
                            state = ble.status(wire)
                        if state["count"] != expected_count:
                            raise ble.LinkError("sequence_changed")
                        try:
                            if action=="next":
                                ctl=hid_control.require_binding(phone,link)
                                with _positioning(result):
                                    receipt,=ctl._send_batch((slide,),lambda:_browse_target(phone,package),
                                                             navigation=(wire,state,identity,nodes))
                                receipt.update(action="next",gesture="drag")
                            else:
                                receipt = ble.send(wire, state, action, board, identity, guard)
                        except (ble.Uncertain,HidUncertain) as exc:
                            cause=exc.__cause__ if isinstance(exc,HidUncertain) else exc
                            result.update(uncertain=True, reason="receipt_unknown",
                                          unknown_action=action, unknown_sequence=(
                                              ctl._count+1 if action=="next" else state["count"]+1),
                                          reply_issue=str(cause) if isinstance(cause,ble.Uncertain) else "unknown",
                                          unissued=list(actions[index+1:]))
                            break
                        expected_count=receipt["sequence"]
                        receipts.append(receipt)
                if result.get("uncertain"):
                    return result
                if diagnose and not neutral:
                    phone.pause(.8)
                    after = observe.anchors(phone, package, focus=new_focus, on_tree=notice)
                    result["layout"] = observe.layout_delta(before, after)
                    if result["layout"]["observed"]:
                        result["layout"]["focus"] = observe.focus_delta(old_focus, new_focus)
                result["status"] = "ok"
    except ble.LinkError as exc:
        result["reason"] = str(exc)
    except AccessError as exc:
        result["reason"] = exc.status
    except (StopRequested, BudgetExpired):
        result["reason"] = "cancelled"
    except OSError:
        result["reason"]="serial_unavailable"
    except hid_control.HidUnavailable as exc:
        result["reason"]=str(exc)
    except (runtime.DeviceMismatch, CommandError, templates.RequestError) as exc:
        result["reason"] = type(exc).__name__
    if result["status"] != "ok" and not result.get("uncertain") and len(receipts) < len(actions):
        result["unissued"] = list(actions[len(receipts):])
    return result


def navigation_tool(platform, run):
    """Only expose motion choices. Phone, app, diagnostics and grants belong to the host."""
    if platform not in SOCIAL:
        raise ble.LinkError("invalid_platform")

    def browse(motions):
        try:
            actions = select(tuple(motions.split(",")))
        except ble.LinkError:
            return {"status": "blocked", "reason": "invalid_batch"}
        return run(actions)

    return Tool("ble.browse", "用已绑定的蓝牙键鼠浏览。next 用已校准鼠标向上拖动，scroll 用滚轮。move 右移指针，"
                "tab 切换焦点，down 和 page 分别按向下键和 Page Down，页面可能不响应。"
                "motions 用英文逗号分隔，最多四项。区分板端回执、手机事件和页面变化。"
                "回执未知时禁止重发。",
                "navigation", (("motions", "string"),), browse, platforms=(platform,), terminal=True)


def visual(access, link, alias, platform, name, *, click, setup, diagnose, stop, deadline,recovering=False):
    """Return only a host-defined navigation target, never a free-form UI action."""
    result = {"status": "blocked", "transport": "esp32_ble_hid", "actions": [],
              "adb_launched_app": False}
    issuing = False
    try:
        if stop.is_set() or time.monotonic() >= deadline:
            raise StopRequested
        with access.target(alias, writing=True, stop=stop, allow_bound_usb=True,
                           timeout=min(48, deadline-time.monotonic())) as (phone, _):
            hid = hid_control.require_binding(phone, link)
            hid_control.check_phone(phone, link)
            if _prepare(phone,alias,link).status != "ready":
                raise ble.LinkError("locked")
            hid_control.guard(phone)
            package = human_priority.APPS[platform]
            if recovering and click and not setup:
                _resume_launcher(phone,package)
            if setup and click:
                launch_social(phone,package)
                result["hid_launch_requested"]=True
            _browse_target(phone, package)
            try:
                hit = hid_navigation.find(phone, platform, name)
            except Ambiguous:
                raise ble.LinkError("ambiguous_target") from None
            except LayoutUnavailable:
                raise ble.LinkError("target_unavailable") from None
            result["location"] = hit.summary()
            if click:
                op = hid.display().gesture("tap", hit.x, hit.y)
                issuing = True
                with _positioning(result):
                    result["actions"] = hid.run((op,), evidence=result, diagnose=diagnose)
            result["status"] = "ok"
    except HidUncertain:
        if issuing:result.update(reason="receipt_unknown", uncertain=True, unknown_action=name)
        else:result.update(reason="recovery_unknown",recovery_uncertain=True)
    except (StopRequested, BudgetExpired):
        result["reason"] = "cancelled"
    except AccessError as exc:
        if exc.status=="hid_unknown" and not issuing:
            result.update(reason="recovery_unknown",recovery_uncertain=True)
        elif exc.status == "hid_unknown":
            result.update(reason="receipt_unknown", uncertain=True, unknown_action=name)
        else:
            result["reason"] = exc.status
    except (ble.LinkError, hid_control.HidUnavailable) as exc:
        result["reason"] = str(exc)
    except (UserActionRequired, CommandError, OSError, runtime.DeviceMismatch, templates.RequestError) as exc:
        result["reason"] = type(exc).__name__
    return result


_TRANSIENT = {"offline", "unknown", "locked", "call", "observe"} | ble.RECOVERABLE


def _reconnect_observer(access, alias, link, stop, deadline):
    """After an actual outage only, reconnect the already configured ADB observer."""
    from hashlib import sha256
    try:
        config = access.binding(alias)["config"]
        settings, serial, service = live.binding(config, alias)
        device = settings["device"]
        if device.get("driver")=="cast":
            # A new connection authenticates the same certificate on every read.
            return
        usb = device.get("usb_serial")
        if (not usb or sha256(usb.encode()).hexdigest() != link["phone_sha256"]
                or settings.get("ble_navigation") != link or service
                or not re.fullmatch(r"[\d.]+:\d+", serial)):
            return
        time_left = min(5, deadline - time.monotonic())
        if time_left <= 0:
            return
        control = Control(run_timeout=time_left, call_timeout=time_left, stop=stop)
        phone = Android.adb(device.get("adb_path", "adb"), serial, control, usb_serial=usb)
        phone.transport.allow_bound_usb = hid_control.bound_usb(settings)
        phone.reconnect(time_left)
    except (AccessError, OSError, CommandError, BudgetExpired, StopRequested, live.DeviceNotConfigured):
        return


def _run_batch(access, link, alias, platform, actions, *, stop, deadline, setup, diagnose,
               target=None):
    """Resume only the unsent suffix. Release both locks before waiting for recovery."""
    pending = actions
    completed, events = [], []
    flags = {}
    attempts = 0
    recovering = False
    while True:
        if target is None:
            row = execute(access, link, alias, platform, pending, stop=stop, deadline=deadline,
                          setup=setup, diagnose=diagnose,recovering=recovering)
        else:
            # Resolve the original target again after a genuine outage. Never
            # retain the coordinates or hold a foreground lease across a wait.
            row = visual(access, link, alias, platform, target, click=actions == ("tap",),
                         stop=stop, deadline=deadline, setup=setup, diagnose=diagnose,recovering=recovering)
        receipts = row.get("actions", [])
        completed.extend(receipts)
        for flag in ("adb_launched_app","hid_launch_requested","auto_resumed","restored_hid"):
            if row.get(flag):
                flags[flag] = True
        if diagnose:
            events.extend(row.get("android", {}).get("events", []))
        pending = pending[len(receipts):]
        if (row["status"] == "ok" or row.get("uncertain") or not pending
                or row.get("reason") not in _TRANSIENT or stop.is_set()):
            break
        wait = min(8, .8 * 2**min(attempts, 4))
        if time.monotonic() + wait >= deadline or stop.wait(wait):
            break
        attempts += 1
        recovering = recovering or row.get("reason") in ("offline","locked")
        setup = setup and not flags.get("adb_launched_app") and not flags.get("hid_launch_requested")
        if row["reason"] == "offline":
            _reconnect_observer(access, alias, link, stop, deadline)
        if stop.is_set() or time.monotonic() >= deadline:
            break
    if attempts:
        row = {**row, **flags, "actions": completed, "recoveries": attempts}
        if diagnose:
            row["android"] = observe.match_events(events, actions)
    return row


def drive(work, alias, platform, provider, *, goal, setup=False, diagnose=False, stop=None,
          max_batches=1, deadline=None, targets=(), allow_browse=False, _bound=None,visual_watch=False,
          decision_provider=None):
    """Consecutive AI decisions within one host grant. No phone lock while planning."""
    if type(max_batches) is not int or max_batches < 1:
        raise ble.LinkError("invalid_budget")
    stop = stop or Event()
    if deadline is None:
        deadline = time.monotonic() + (180 if visual_watch else 60) * max_batches
    access, link = _bound or route(work, alias)
    targets = tuple(targets)
    if type(allow_browse) is not bool or any(
            type(name) is not str or name not in hid_navigation.TARGETS.get(platform, {}) for name in targets):
        raise ble.LinkError("invalid_target")
    task_id = uuid4().hex
    results = []
    last = None

    calls = 0

    def batch(actions, *, target=None, diagnostic=False):
        nonlocal calls
        def issue(motions, launch):
            return _run_batch(access, link, alias, platform, motions, stop=stop, deadline=deadline,
                              setup=launch, diagnose=diagnostic, target=target)
        planner = decision_provider if isinstance(provider,(SelectedBatch,SelectedPlan)) else provider
        def review(trigger,prepare=False,*,issued=0):
            nonlocal calls
            attempts=0
            launched=False
            resume_home=False
            episode=vision.Episode(motions=tuple(actions[issued:]) if not target else ())
            while True:
                answer=vision.resolve(access,link,alias,platform,work=Path(work),provider=planner,
                    operation=platform+"."+(target or "browse"),trigger=trigger,deadline=deadline,stop=stop,
                    launch=launch_social if prepare and not launched else None,episode=episode,
                    resume_home=_resume_launcher if resume_home else None)
                calls+=answer.get("model_calls",0)
                launched=launched or answer.get("hid_launch_requested",False)
                if launched:answer["hid_launch_requested"]=True
                # Only resume observation. A lost input receipt or a previous
                # recovery gesture cannot authorize repeating that gesture.
                if (answer.get("reason") not in _TRANSIENT or answer.get("uncertain") or stop.is_set()):
                    return answer
                delay=min(8,.8*2**min(attempts,4))
                if time.monotonic()+delay>=deadline or stop.wait(delay):
                    return answer
                attempts+=1
                resume_home=answer.get("reason") in ("offline","locked")
                if answer.get("reason")=="offline":
                    _reconnect_observer(access,alias,link,stop,deadline)
        prepare=setup and not results
        check=None
        if visual_watch and actions!=("locate",):
            check=review("visual_batch",prepare)
            if check["status"]!="ok":
                return {"status":"blocked","reason":check["reason"],"visual":check,
                        "actions":[],"adb_launched_app":check.get("adb_launched_app",False)}
        row = issue(actions, prepare and not visual_watch)
        if check:
            row["visual"]=check
            row["adb_launched_app"]=check.get("adb_launched_app",False)
        position=row.get("positioning")
        reason=row.get("reason")
        unpressed=(reason in hid_control.PointerMiss.reasons and position
                   and position.get("reason")==reason and position.get("pressed") is False)
        if (actions==("locate",) or row.get("uncertain") or row.get("recovery_uncertain")
                or (not unpressed and reason not in {"optional_dialog","target_unavailable",
                                                     "ambiguous_target","LayoutUnavailable","CommandTimeout"})
                or stop.is_set()):
            return row
        # No serial connection or foreground lease survives the decision.
        if visual_watch or row["reason"]!="optional_dialog":
            recovery=review(row["reason"],issued=len(row.get("actions",())))
        else:
            recovery = interruptions.resolve(access, link, alias, platform, planner, work=Path(work),
                                               operation=platform+"."+(target or "browse"),
                                               deadline=deadline, stop=stop)
            calls += recovery.get("model_calls",0)
            if recovery.get("reason") in ("no_optional_dialog","dialog_unreadable","no_safe_focus",
                                          "focus_ambiguous","visual_needed"):
                recovery=review(row["reason"],issued=len(row.get("actions",())))
        if unpressed:recovery["positioning"]=position
        if (recovery.get("uncertain") or recovery.get("navigation") not in ("dismiss_requested","continue")
                or stop.is_set() or time.monotonic() >= deadline):
            return {**row, "recovery":recovery}
        done = row.get("actions",[])
        pending = actions[len(done):]
        if not pending:
            return {k:v for k,v in row.items() if k!="reason"} | {"status":"ok", "recovery":recovery}
        # One retry of only the unissued suffix. A locate request never becomes a tap.
        token=hid_navigation.RELOCATE.set((platform,target) if recovery.get("relocate") else None)
        try:retry = issue(pending, False)
        finally:hid_navigation.RELOCATE.reset(token)
        retry.update(actions=done+retry.get("actions",[]), recovery=recovery)
        if check:retry["visual"]=check
        for flag in ("adb_launched_app","hid_launch_requested","auto_resumed","restored_hid"):
            if row.get(flag):
                retry[flag] = True
        if diagnostic and done:
            events = [e for item in (row,retry) for e in item.get("android",{}).get("events",())]
            retry["android"] = observe.match_events(events,actions)
        return retry

    def run(actions):
        nonlocal last
        last = batch(actions, diagnostic=diagnose)
        return last

    def choose(target, *, click):
        nonlocal last
        if target not in targets or last and last.get("status") == "blocked":
            last = {"status":"blocked", "reason":"target_not_granted"}
            return last
        last = batch(("tap" if click else "locate",),target=target, diagnostic=diagnose and click)
        return last

    tools = [navigation_tool(platform, run)] if not targets or allow_browse else []
    if targets:
        # No raw coordinates or labels in the model API. The native adapter
        # resolves the chosen control when it actually owns the phone.
        tools += [Tool("ble.locate", "定位已授权的应用入口 " + ", ".join(targets), "read",
                      (("target","string"),), lambda target: choose(target, click=False), retry_safe=True),
                 Tool("ble.open", "通过物理鼠标打开指定入口 " + ", ".join(targets), "navigation",
                      (("target","string"),), lambda target: choose(target, click=True), terminal=True)]
    for epoch in range(1, max_batches + 1):
        context = {"remaining_batches": max_batches - epoch + 1, "previous_batch": last}
        last = None
        commander = Commander(task_id=task_id, epoch=epoch, goal=goal, platform=platform,
                              tools=tools, private_scope="social",
                              provider=provider, active=lambda: not stop.is_set() and not (
                                  targets and last and last.get("status") == "blocked"),
                              deadline=deadline, max_decisions=3 if targets else 1, context=context)
        try:
            outcome = commander.run()
        except Stopped:
            # Cancellation may race a completed physical action before the commander
            # copies its receipt. Preserve it, including any uncertain input.
            results.extend(commander.results)
            if last is not None and (not commander.results or any(
                    commander.results[-1].get(k) != v for k,v in last.items())):
                results.append(last)
            return {"status": "interrupted", "results": results}
        results.extend(outcome["results"])
        calls += commander.calls
        if outcome["status"] != "navigated":
            break
    return {**outcome, "results": results, "model_calls": calls}


class SelectedBatch:
    """An already chosen batch from the current Codex session. No additional model call."""
    def __init__(self, actions):
        self.motions = ",".join(select(tuple(actions)))

    def complete(self, request, deadline):
        return {k: request[k] for k in ("task_id", "task_epoch", "decision_id")} | {
            "kind": "call", "actions": [{"id": "nav", "tool": "ble.browse",
                                          "args": {"motions": self.motions}}]}


class SelectedPlan:
    """Split a finite, already selected CLI plan into normal Agent tool calls."""
    def __init__(self, motions):
        self.batches = []
        pending = []
        for motion in motions:
            if motion in ACTIONS:
                pending.append(motion)
                if len(pending) == 4:
                    self.batches.append(SelectedBatch(pending))
                    pending = []
                continue
            if motion not in ("search", "comments", "feed"):
                raise ble.LinkError("invalid_batch")
            if pending:
                self.batches.append(SelectedBatch(pending))
                pending = []
            self.batches.append(motion)
        if pending:
            self.batches.append(SelectedBatch(pending))
        self.targets = tuple(dict.fromkeys(b for b in self.batches if isinstance(b, str)))
        self.browse = any(isinstance(b, SelectedBatch) for b in self.batches)

    def complete(self, request, deadline):
        batch = self.batches[request["task_epoch"] - 1]
        if isinstance(batch, str):
            return {k: request[k] for k in ("task_id", "task_epoch", "decision_id")} | {
                "kind": "call", "actions": [{"id": "open", "tool": "ble.open",
                                              "args": {"target": batch}}]}
        return batch.complete(request, deadline)


def command(args):
    try:
        resume = getattr(args, "resume", False)
        watch = getattr(args,"visual_watch",False)
        inspect = getattr(args, "inspect_popup", False)
        choice, scene = getattr(args,"dismiss_popup",None),getattr(args,"scene",None)
        if inspect or choice is not None or scene is not None:
            if (args.motions or resume or args.launch or args.diagnose or watch or
                    not (inspect and choice is None and scene is None or not inspect and choice and scene)):
                raise ble.LinkError("invalid_popup_request")
            access, link = route(args.work_dir, args.device)
            state = interruptions.exchange(access,link,args.device,args.app,stop=Event(),
                                           deadline=time.monotonic()+45,choice=choice,ticket=scene)
            return {**state,"device":args.device,"app":args.app,
                    "status":"completed" if state["status"]=="ok" else "failed"}
        if bool(args.motions) == resume:
            raise ble.LinkError("choose_motions_or_resume")
        if not resume:
            SelectedPlan(args.motions)
        access, link = route(args.work_dir, args.device)
        local_decision=getattr(args,"codex",False)
        stop=Event()
        planner=None
        if local_decision:
            from . import codex_session,model
            try:
                config=model.load_settings(args.work_dir)
                planner=codex_session.local(args.work_dir,config,args.app,lambda:not stop.is_set())
            except model.ModelUnavailable:raise ble.LinkError("local_codex_unavailable") from None
        if access is not None:
            scope = [access.identities, access.profiles, access.reply_profiles, link]
            if watch:scope.append("public_visual_watch_v1")
            if local_decision:
                from dataclasses import asdict
                scope.extend(["codex_session",asdict(config)])
            checkpoint = hid_progress.journal(args.work_dir, args.device, args.app, scope,
                                              args.motions, resume=resume)
        else:
            checkpoint = nullcontext()
        with checkpoint as cursor:
            motions = cursor.motions if cursor is not None else args.motions
            plan = SelectedPlan(motions)
            out = drive(args.work_dir, args.device, args.app, plan, max_batches=len(plan.batches),
                        targets=plan.targets, allow_browse=plan.browse, _bound=(access, link),
                        goal="按本次授权用蓝牙键鼠浏览当前应用", setup=args.launch, diagnose=args.diagnose,
                        visual_watch=watch,stop=stop,decision_provider=planner)
    except hid_progress.ProgressError as exc:
        if exc.unknown:
            return {"status": "partial", "reason": str(exc), "uncertain": True,
                    "previous_unknown_not_replayed": exc.unknown, "unissued": []}
        return {"status": "failed", "reason": str(exc)}
    except ble.LinkError as exc:
        return {"status": "failed", "reason": str(exc)}
    except (sqlite3.Error, OSError):
        return {"status": "failed", "reason": "progress_unavailable"}
    batches = [{k: v for k, v in row.items() if k not in {"decision_id", "id"}}
               for row in out["results"]]
    record = dict(batches[-1]) if batches else {}
    if cursor is not None and cursor.interrupted:
        record["previous_unknown_not_replayed"] = cursor.interrupted
    if len(plan.batches) > 1:
        actions = [action for batch in batches for action in batch.get("actions", ())]
        record.update(batches=batches, actions=actions,
                      adb_launched_app=any(b.get("adb_launched_app") for b in batches),
                      auto_resumed=any(b.get("auto_resumed") for b in batches))
        record.pop("layout", None)
        if args.diagnose:
            record["android"] = {"matched": len(batches) == len(plan.batches)
                                 and all(b.get("android", {}).get("matched") for b in batches)}
    if out["status"] != "navigated":
        issued = len(record.get("actions", ())) + int(bool(record.get("uncertain")))
        record["unissued"] = list(motions[issued:])
    accepted = out["status"] == "navigated"
    confirmed = record.get("android", {}).get("matched") is True
    status = "completed" if accepted and (not args.diagnose or confirmed) else (
        "partial" if record.get("actions") or record.get("uncertain") else "failed")
    return {"status": status, "device": args.device, "app": args.app,
            "agent": "blocked" if record.get("status") == "blocked" else out["status"],
            **{k: v for k, v in record.items() if k not in {"status", "decision_id", "id"}}}
