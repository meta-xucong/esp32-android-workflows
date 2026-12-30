"""Operator-initiated setup for one enrolled phone. No general ADB or model command."""
from copy import copy
from contextlib import contextmanager,ExitStack
from contextvars import ContextVar
from hashlib import sha256
import json
from pathlib import Path
import re
import sqlite3
import tomllib
from uuid import uuid4

from .ble_navigation import route
from .. import live,runtime,templates
from ..console.access import AccessError
from ..device import ble_navigation as ble,ble_observation as obs,hid_calibration,hid_control as hid,hid_ime,screen
from ..device.commands import BudgetExpired,CommandError,CommandTimeout,Control,HidUncertain,StopRequested,UserActionRequired
from ..device.hid_profile import IME_NAME,validate_binding
from ..device.adb_observation import observer

_UNLOCK=ContextVar("maintenance_unlock",default=None)


@contextmanager
def session_unlock(work,alias,pin):
    """Local maintenance only. No CLI secret, persistent enrollment or model tool."""
    from ..console.session_unlock import valid_pin
    if alias=="auto" or not valid_pin(pin):raise ble.LinkError("invalid_session")
    _,link=route(work,alias)
    secret=bytearray(pin.encode("ascii"))
    del pin
    token=_UNLOCK.set((alias,link["phone_sha256"],link["board_sha256"],secret))
    try:yield
    finally:
        secret[:]=b"\0"*len(secret)
        _UNLOCK.reset(token)


def maintenance_screen(phone,alias,link,*,wake=False):
    grant=_UNLOCK.get()
    if grant is None:return screen.prepare(phone) if wake else screen.read_screen(phone)
    if grant[:3]!=(alias,link["phone_sha256"],link["board_sha256"]):
        raise ble.LinkError("wrong_phone")
    hid.require_binding(phone,link)
    state=screen.prepare(phone)
    if state.status=="ready" or not state.awake or state.obstructed:return state
    secret=grant[3]
    if not any(secret):raise ble.LinkError("unlock_authorization_required")
    attempted=False
    def mark():
        nonlocal attempted
        attempted=True
    ok=False
    try:
        ok=screen.enter_pin(phone,secret.decode("ascii"),on_attempt=mark)
    finally:
        if attempted and not ok:secret[:]=b"\0"*len(secret)
    if not ok and attempted:raise ble.LinkError("unlock_unconfirmed")
    return screen.read_screen(phone)

# Locally built test artifacts from the earlier v3 deployment. Fresh builds
# can be staged with the project's offline builder in .local/hid-tools.
_PACKAGES={
    "org.phoneflow.hid":("physical-keyboard-test.apk","03dd81d0e4c6103895b3e8eac28e793276006bc3c66e3ed9f7ff2398c81a96e0"),
    hid_calibration.PACKAGE:("pointer-calibration-test.apk","3ad11ba0959666ac261b8fd8c6070c1cac0dd40afab76c91d1eb6ea849322d73"),
}


def _artifact(work,package,*,phone_id=None,adaptive=False):
    name,expected=_PACKAGES[package]
    path=work/".local"/"hid-tools"/name
    # Split HID phones can require a different local build. Test signing
    # identities and the installed helper on other phones must stay intact.
    if phone_id is not None:
        if not isinstance(phone_id,str) or not re.fullmatch("[a-f0-9]{64}",phone_id):
            raise ble.LinkError("invalid_binding")
        scoped=path.parent/phone_id/name
        if scoped.exists():path=scoped
        elif adaptive and (path.parent/"adaptive"/name).is_file():
            path=path.parent/"adaptive"/name
    if path.exists():
        expected=path.with_suffix(".apk.sha256").read_text(encoding="ascii").strip()
    else:
        path=work/".local"/"m53-offline"/name
    if not path.is_file() or sha256(path.read_bytes()).hexdigest()!=expected:
        raise ble.LinkError("build_hid_tools")
    return path.resolve(),expected


def _setup_call(phone,*args):
    if observer(phone):
        raise ble.LinkError("adb_observation_only")
    # Only fixed APK provisioning and a neutral calibration activity. No
    # input commands, app text or model-supplied package or path.
    hid.guard(phone)
    phone.guard_call(force=True)
    control=copy(phone.control)
    control.call_timeout=min(95 if args[0]=="install" else 15,control.remaining())
    return phone.transport.run(tuple(args),control).output


def _install(phone,work,package):
    controller=hid.controller(phone)
    phone_id=controller.link.get("phone_sha256") if controller else None
    def location():
        names=_setup_call(phone,"shell","pm","list","packages",package).splitlines()
        if b"package:"+package.encode() not in names:return None
        row=_setup_call(phone,"shell","pm","path",package).strip().decode("ascii")
        if not re.fullmatch(r"package:/data/app/[\w.=/~+-]+/base\.apk",row) or ".." in row:
            raise ble.LinkError("unexpected_apk")
        return row[8:]
    path=location()
    apk,digest=_artifact(work,package,phone_id=phone_id,adaptive=True)
    if not path:
        try:
            result=_setup_call(phone,"install","--no-streaming",str(apk))
        except CommandTimeout:
            # An OEM confirmation may outlive adb. Do not launch another
            # installer, assume consent, or skip the installed APK check.
            path=location()
            if not path:raise ble.LinkError("installation_pending") from None
        else:
            if b"Success" not in result:raise ble.LinkError("install_unconfirmed")
            path=location()
    if not path:raise ble.LinkError("installed_apk_changed")
    installed=sha256(_setup_call(phone,"exec-out","cat",path)).hexdigest()
    # Keep the exact previous signed helper on a phone already provisioned
    # with it. A scoped package always takes precedence over a shared build.
    if installed!=digest:
        if apk.parent.name!="adaptive" or _artifact(work,package,phone_id=phone_id)[1]!=installed:
            raise ble.LinkError("installed_apk_changed")


def _edit_section(text,section,values):
    block=re.search(r"(?ms)^\["+re.escape(section)+r"\][^\r\n]*\r?\n(.*?)(?=^\[|\Z)",text)
    nl="\r\n" if "\r\n" in text else "\n"
    if not block:
        if not values:return text
        text+=nl+"["+section+"]"+nl
        return _edit_section(text,section,values)
    body=block.group(1)
    for key,value in values.items():
        pattern=r"(?m)^[ \t]*"+re.escape(key)+r"[ \t]*=[^\r\n]*\r?\n?"
        line="" if value is None else key+" = "+json.dumps(value,ensure_ascii=False)+nl
        if re.search(pattern,body):
            body=re.sub(pattern,lambda _:line,body,count=1)
        elif line:
            body+=("" if not body or body.endswith("\n") else nl)+line
    return text[:block.start(1)]+body+text[block.end(1):]


def edited_config(original,link,changes):
    """Prepare the exact same isolated profile edit for pairing and maintenance."""
    if set(changes)-{"keyboard","ime_previous","pointer","peer"}:raise ble.LinkError("bad_update")
    old=tomllib.loads(original.decode("utf8"))
    if old.get("ble_navigation")!=link:raise ble.LinkError("binding_changed")
    next_link=link.copy()
    text=original.decode("utf8")
    for k,v in changes.items():
        if v is None:next_link.pop(k,None)
        else:next_link[k]=v
    validate_binding(next_link)
    if "pointer" in changes:
        removed={k:None for k in link.get("pointer",{}) if k not in changes["pointer"]}
        text=_edit_section(text,"ble_navigation.pointer",{**removed,**changes["pointer"]})
    other={k:v for k,v in changes.items() if k!="pointer"}
    if other:text=_edit_section(text,"ble_navigation",other)
    if tomllib.loads(text)!={**old,"ble_navigation":next_link}:
        raise ble.LinkError("unsupported_config")
    return original if next_link==link else text.encode("utf8")


def update_config(path,original,link,changes):
    """Replace only the chosen phone's profile, preserving unrelated TOML."""
    updated=edited_config(original,link,changes)
    if updated==original:return
    tmp=path.with_name("."+path.name+"."+uuid4().hex+".tmp")
    try:
        tmp.write_bytes(updated)
        if path.read_bytes()!=original:raise ble.LinkError("binding_changed")
        tmp.replace(path)
    finally:tmp.unlink(missing_ok=True)


def _keyboard(phone,link,work,enable):
    if observer(phone):
        if enable and hid_ime.current(phone,phone.control)!=hid.IME:
            raise ble.LinkError("physical_ime_not_selected")
        return {"keyboard":"phoneflow" if enable else "us","ime_previous":None}
    if getattr(phone,"cast_only",False) is True:
        if enable and not phone.state()["decoder"]:raise ble.LinkError("physical_ime_not_selected")
        return {"keyboard":"phoneflow" if enable else "us","ime_previous":None}
    if not enable:
        if link.get("keyboard")!="managed":raise ble.LinkError("not_managed")
        hid_ime.restore(phone,link)
        return {"keyboard":"us","ime_previous":None}
    if link.get("keyboard")=="managed":
        hid_ime.restore(phone,link)
    previous=hid_ime.current(phone,phone.control)
    if (not IME_NAME.fullmatch(previous) or previous==hid.IME or
            link.get("ime_previous",previous)!=previous):
        raise ble.LinkError("keyboard_changed")
    _install(phone,work,"org.phoneflow.hid")
    _setup_call(phone,"shell","ime","enable",hid.IME)
    if hid.IME.encode() not in _setup_call(phone,"shell","ime","list","-s").splitlines():
        raise ble.LinkError("decoder_not_enabled")
    return {"keyboard":"managed","ime_previous":previous}


def _calibrate(phone,work,*,can_slow=False,viewer_address=None,viewer_guided=False):
    package=hid_calibration.PACKAGE
    if getattr(phone,"cast_only",False) is True:
        from .hid_onboarding import _neutral
        try:
            if viewer_address:
                result=hid_calibration.viewer_fit(phone,viewer_address,guided=viewer_guided)
                if result is not None:return result
            _neutral(phone)
            return hid_calibration.calibrate(phone,adaptive=True,rapid=can_slow,guided=False)
        except hid.HidUnavailable as exc:
            raise ble.LinkError(str(exc)) from None
    if observer(phone):
        from .hid_onboarding import _neutral
        _neutral(phone)
    else:
        _install(phone,work,package)
        _setup_call(phone,"shell","am","start","-W","-f","0x10008000",
                    "-n",package+"/.Measure")
        phone.pause(.8)
    try:
        try:
            return hid_calibration.calibrate(phone)
        except hid.HidUnavailable as exc:
            if not can_slow or str(exc) not in {"calibration_unstable","calibration_insufficient"}:
                raise
            return hid_calibration.calibrate(phone,precise=True)
    except hid.HidUnavailable as exc:
        # The console intentionally coarsens errors. A maintenance caller
        # needs to distinguish a blocked surface from an unstable fit.
        raise ble.LinkError(str(exc)) from None


def _release_previous(work,alias,phone,link,wire,previous):
    """Explicit operator switch only. A missing input node alone cannot authorize a disconnect."""
    from . import dispatch,hid_onboarding,scheduler
    from ..device.queue import Foreground
    board=link["board_sha256"]
    identity=ble.session(previous,board)
    if previous.get("ext")!=1 or not 2<=previous["bonds"]<=8:
        raise ble.LinkError("single_bond_required")
    address=ble.address(previous)
    raw=phone.shell("dumpsys","bluetooth_manager").decode("utf8","replace")
    if not obs.has_bond(raw,address) or re.search(r"(?im)^\s*enabled:\s*false\b",raw):
        raise ble.LinkError("bond_unavailable")
    hid.peer_tag(phone,obs.adapter_address(raw))
    # A partial/composite device or an existing node may belong to this very phone.
    if address.lower() in phone.shell("dumpsys","input").decode("utf8","replace").lower():
        raise ble.LinkError("ambiguous_input")
    profiles,errors=hid_onboarding._profiles(work)
    target=profiles.get(link["phone_sha256"])
    if errors or not target or target[0]!=alias or target[2].get("ble_navigation")!=link:
        raise ble.LinkError("binding_conflict")
    with ExitStack() as leases:
        for other,_,settings in profiles.values():
            if other==alias or settings.get("ble_navigation",{}).get("board_sha256")!=board:continue
            lock=Foreground(settings["_lock_key"])
            if not lock.try_acquire():raise ble.LinkError("board_busy")
            leases.callback(lock.release)
        hid.check_phone(phone,link)
        phone.guard_call(force=True)
        now=ble.status(wire)
        if (ble.session(now,board)!=identity or now["count"]!=previous["count"]
                or now["bonds"]!=previous["bonds"]):
            raise ble.LinkError("busy_session")
        with scheduler.database(work,True) as db:
            for row in db.execute("SELECT spec FROM plans WHERE enabled=1 OR id IN "
                                  "(SELECT plan FROM occurrences WHERE status='running')"):
                if dispatch.board(json.loads(row["spec"]))==board:raise ble.LinkError("board_busy")
            hid.guard(phone)
            request=b"nav stop\n"
            if wire.write(request)!=len(request):raise ble.LinkError("short_write")
    # Close the idle lease, never clear BOOT, reset firmware or unpair a phone.
    for _ in range(6):
        phone.pause(.25)
        hid.guard(phone)
        state=ble.status(wire)
        ble.check_board(state,board)
        if state["boot"]!=previous["boot"] or state["bonds"]!=previous["bonds"]:
            raise ble.LinkError("busy_session")
        if not state["window"] and not state["paired"] and state["resume"]:return
    raise ble.LinkError("release_pending")


def _reconnect(access,alias,link,output,*,stop=None,switch_work=None):
    """Link only. Never repeat an installation, credential or gesture."""
    budget=Control(run_timeout=54,stop=stop)
    for attempt in range(2):
        try:
            with access.target(alias,writing=True,allow_bound_usb=True,stop=budget.stop,
                               timeout=budget.remaining()) as (phone,_):
                control=hid.require_binding(phone,link)
                hid.check_phone(phone,link)
                phone.guard_call(force=True)
                hid.guard(phone)
                with ble.bound_link(link) as wire:
                    previous=ble.status(wire) if switch_work is not None and not attempt and "peer" not in link else None
                    try:
                        state=control._connect(wire,output)
                    except ble.LinkError as exc:
                        if str(exc)!="input_identity_missing" or not previous or not previous["window"]:raise
                        _release_previous(switch_work,alias,phone,link,wire,previous)
                        output["released_previous"]=True
                        state=control._connect(wire,output)
                output.update(version=state["v"],connected=True,recoveries=attempt)
                return
        except ble.LinkError as exc:
            if attempt or str(exc) not in ble.RECOVERABLE:raise
            # v3 advertises for 20s, the host's first wait lasts 15s.
            # Release both leases before requesting a fresh window.
            budget.pause(5.5 if str(exc)=="connection_timeout" else .8)


def _fleet(work,access,alias,link,operation,output):
    """Explicit operator maintenance. Pairing always needs a physical BOOT."""
    from ..device import fleet_wire
    from . import hid_onboarding
    path=access.binding(alias)["config"]
    original=path.read_bytes()
    if operation=="disconnect":
        if "peer" not in link:raise ble.LinkError("fleet_firmware_required")
        with ble.bound_link(link) as wire:
            wire.write(b"nav stop\n")
        output["disconnected"]=True
        return
    with access.target(alias,writing=True,allow_bound_usb=True,timeout=35) as (p,_):
        ctl=hid.require_binding(p,link)
        hid.check_phone(p,link)
        hid.guard(p)
        if operation=="standby":
            if "peer" not in link:raise ble.LinkError("fleet_firmware_required")
            with ble.bound_link(link) as wire:
                state=ble.status(wire)
                wire.write(f"nav standby {state['boot']}\n".encode("ascii"))
            output["await_companion"]=True
            return
        if operation=="online":
            if "peer" not in link:raise ble.LinkError("fleet_firmware_required")
            with ble.bound_link(link) as wire:
                state=ctl._connect(wire,output)
                wire.write(f"nav keep {state['boot']} {state['window']} 86400\n".encode("ascii"))
            output.update(connected=True,link_hours=24)
            return
        if getattr(p,"cast_only",False) is True:
            if operation=="pair":
                with ble.bound_link(link) as wire:
                    state=ble.status(wire)
                    wire.write(f"nav pair {state['boot']}\n".encode("ascii"))
                output["await_button"]=True
            else:output["routed"]=True
            return
        raw=p.shell("dumpsys","bluetooth_manager").decode("utf8","replace")
        tag=hid.peer_tag(p,obs.adapter_address(raw))
        board=link["board_sha256"]
        with fleet_wire.exclusive("hid-radio/"+board,2):
            with ble.physical_link(link) as wire:
                meta=fleet_wire.info(wire,board)
            profiles,errors=hid_onboarding._profiles(work)
            peers=[s["ble_navigation"] for name,_,s in profiles.values() if name!=alias
                   and (s.get("ble_navigation") or {}).get("board_sha256")==board
                   and "peer" in s["ble_navigation"]]
            if errors or len(peers)>=meta["slots"] or any(other["peer"]==tag for other in peers):
                raise ble.LinkError("board_capacity")
            if operation=="fleet" and not obs.has_bond(raw,ble.address(meta)):
                raise ble.LinkError("bond_unavailable")
            hid.guard(p)
            update_config(path,original,link,{"peer":tag})
        output.update(slots=meta["slots"],bond_count=meta["bonds"],routed=True)
        if operation=="pair":
            with ble.bound_link(dict(link,peer=tag)) as wire:
                state=ble.status(wire)
                wire.write(f"nav pair {state['boot']}\n".encode("ascii"))
            output["await_button"]=True


def command(args):
    work=Path(args.work_dir)
    operation=args.operation
    output={"device":args.device,"operation":operation}
    try:
        if operation in ("discover","adapt","benchmark"):
            from .hid_onboarding import execute
            return execute(work,args,output)
        if operation=="pair":
            from .hid_onboarding import identify
            output["device"]=identify(work,args,output)
        if operation in ("fleet","pair","standby","online","disconnect"):
            alias=output["device"]
            access,link=route(work,alias)
            _fleet(work,access,alias,link,operation,output)
            return {**output,"status":"completed"}
        access,link=route(work,args.device)
        if operation in ("reconnect","switch"):
            _reconnect(access,args.device,link,output,switch_work=work if operation=="switch" else None)
            return {**output,"status":"completed"}
        path=access.binding(args.device)["config"]
        original=path.read_bytes()
        with access.target(args.device,writing=True,allow_bound_usb=True,timeout=150) as (phone,_):
            control=hid.require_binding(phone,link)
            hid.check_phone(phone,link)
            phone.guard_call(force=True)
            hid.guard(phone)
            if operation=="wake":
                state=maintenance_screen(phone,args.device,link,wake=True)
                output.update(awake=state.awake,screen=state.status)
                if state.status!="ready":raise ble.LinkError("locked")
            else:
                if maintenance_screen(phone,args.device,link,wake=True).status!="ready":raise ble.LinkError("locked")
                # Do not change a binding while its foreground is in use.
                with ble.bound_link(link) as wire:
                    state=control._connect(wire,output)
                if operation=="calibrate":
                    options={}
                    if (getattr(phone,"cast_only",False) is True and state.get("ext")==1
                            and state.get("corners")==1):
                        options["viewer_address"]=ble.address(state)
                        options["viewer_guided"]=state.get("guided")==1 and state.get("rapid")==1
                    profile,details=_calibrate(phone,work,can_slow=state.get("ext")==1 and
                                               link.get("pointer",{}).get("step")!=2,**options)
                    output.update(details)
                    changes={"pointer":profile}
                elif operation in ("chinese-on","chinese-off"):
                    changes=_keyboard(phone,link,work,operation=="chinese-on")
                    output["keyboard"]=changes["keyboard"]
                else:
                    raise ble.LinkError("invalid_operation")
                hid.guard(phone)
                update_config(path,original,link,changes)
        return {**output,"status":"completed"}
    except AccessError as exc:reason=exc.status
    except (ble.LinkError,hid.HidUnavailable) as exc:reason=str(exc)
    except (StopRequested,BudgetExpired):reason="interrupted"
    except HidUncertain:reason="hid_unknown"
    except (OSError,ValueError,sqlite3.Error,CommandError,UserActionRequired,templates.RequestError,
            runtime.DeviceMismatch,live.DeviceNotConfigured) as exc:reason=type(exc).__name__
    return {**output,"status":"failed","reason":reason}
