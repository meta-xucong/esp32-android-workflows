"""One explicitly selected physical handset. No contacts, plans or send grants are created."""
from hashlib import sha256
import json
import os
import re
import time
import tomllib
from uuid import uuid4

from . import hid_setup as setup
from .ble_navigation import route
from .. import live,templates
from ..console.__main__ import default_configs
from ..device import ble_navigation as ble, ble_observation as obs, hid_calibration as cal
from ..device import hid_control as hid, hid_discovery as discovery, human_priority as owner, screen
from ..device.commands import Control
from ..device.adb_observation import observer
from ..device.hid_profile import Display, Operation, CORNER_RATES, RAPID_RATES, GUIDED
from ..device.queue import Foreground


def _profiles(work):
    configs=default_configs(work/"config")
    found,_,errors=templates.device_catalog(configs)
    by_id={}
    for alias,(path,_) in found.items():
        settings=live.binding(path,alias)[0]
        by_id[sha256(settings["_lock_key"].encode()).hexdigest()]=(alias,path,settings)
    return by_id,errors


def _new_config(alias,label,serial,endpoint,link):
    # No template from a different phone, no platform authorizations.
    dev={"alias":alias,"label":label,"driver":"adb","adb_path":"adb",
         "serial":endpoint,"usb_serial":serial}
    sections={"device":dev,"execution":{"call_timeout_s":10,"recovery_rounds":1,
              "wireless_recovery_s":15,"run_timeout_s":180,"state_dir":".local","output_dir":"outputs"},
              "trigger":{"enabled":False},"apps.wechat":{"profile":"main","chooser":"system",
              "allowed_recipients":[]},"apps.xhs":{"screens":4},"apps.douyin":{"browse_limit":20},
              "reply":{"enabled":False},"ble_navigation":link}
    return "".join("["+key+"]\n"+"".join(k+" = "+json.dumps(v,ensure_ascii=False)+"\n"
           for k,v in data.items())+"\n" for key,data in sections.items()).encode("utf-8")


def _board(requested):
    from serial.tools import list_ports
    choices=[p.device for p in list_ports.comports() if (p.vid,p.pid)==(0x303a,0x1001)
             and re.fullmatch(r"COM[1-9]\d{0,3}",p.device) and (not requested or p.device==requested)]
    if len(choices)!=1:raise ble.LinkError("select_one_board")
    with ble.serial_link(choices[0]) as wire:
        state=ble.status(wire,discovery=True)
        if state["v"]!=4 and (state["v"]!=3 or not state.get("bonds")):raise ble.LinkError("paired_board_required")
        ble.check_board(state,ble.fingerprint(state))
        return choices[0],state


def _register(work,serial,item,transport,port,prior,control,*,pair=False):
    phone_id=sha256(serial.encode()).hexdigest()
    port,state=_board(port)
    address=ble.address(state)
    raw=transport.run(("shell","dumpsys bluetooth_manager"),control).output.decode("utf8","replace")
    if pair and state["v"]!=4:raise ble.LinkError("fleet_firmware_required")
    if not pair and not obs.has_bond(raw,address):raise ble.LinkError("bond_unavailable")
    if state.get("paired"):
        obs.bound_nodes(transport.run(("shell","dumpsys input"),control).output.decode("utf8","replace"),address)
    endpoint=item.name if re.fullmatch(r"[\d.]+:\d+",item.name) else serial
    if endpoint==serial and not item.matches(serial):raise ble.LinkError("unverified_route")
    link=dict(port=port,board_sha256=ble.fingerprint(state),phone_sha256=phone_id,keyboard="us")
    if state["v"]==4:
        addr=obs.adapter_address(raw)
        if not addr:raise ble.LinkError("bond_unavailable")
        link["peer"]=hid.peer_tag(None,addr)
    alias=prior[0] if prior else "phone-"+phone_id[:10]
    path=prior[1] if prior else work/"config"/("local."+alias+".toml")
    path.parent.mkdir(parents=True,exist_ok=True)
    lock=Foreground(serial)
    if not lock.try_acquire():raise ble.LinkError("device_busy")
    temp=path.with_name("."+uuid4().hex+".tmp")
    try:
        if prior:
            original=path.read_bytes()
            previous=tomllib.loads(original.decode("utf8"))
            if (previous.get("ble_navigation") is not None or previous.get("trigger",{}).get("enabled")
                    or live.binding(path,alias)[0]["_lock_key"]!=serial):
                raise ble.LinkError("binding_conflict")
            changed=setup._edit_section(original.decode("utf8"),"ble_navigation",link).encode()
            if tomllib.loads(changed.decode())!={**previous,"ble_navigation":link}:
                raise ble.LinkError("unsupported_config")
        else:
            changed=_new_config(alias,item.model,serial,endpoint,link)
        temp.write_bytes(changed)
        peers=[p for p in default_configs(work/"config") if p!=path]
        if templates.device_catalog(peers+[temp])[0].get(alias,(None,))[0]!=temp:
            raise ble.LinkError("binding_conflict")
        if prior:
            if path.read_bytes()!=original:raise ble.LinkError("binding_changed")
            temp.replace(path)
        else:
            os.link(temp,path)  # atomic and never overwrites an existing profile
    finally:
        temp.unlink(missing_ok=True)
        lock.release()
    return alias


def identify(work,args,output):
    known,errors=_profiles(work)
    model=getattr(args,"model",None)
    board=getattr(args,"board_port",None)
    if args.device!="auto":
        if board or model:raise ble.LinkError("explicit_device_only")
        selected=[r for r in known.values() if r[0]==args.device]
        if len(selected)!=1:raise ble.LinkError("unknown_device")
        if selected[0][2]["device"].get("driver")=="cast":
            if args.operation=="discover":
                output["observation"]="cast"
                return None
            return args.device
        if args.operation!="discover" and selected[0][2].get("ble_navigation"):
            return args.device
    control=Control(run_timeout=25,call_timeout=5)
    target=selected[0][2] if args.device!="auto" else {}
    device=target.get("device",{})
    physical=discovery.candidates(device.get("adb_path","adb"),control,only_model=model,
                                  serial_hint=target.get("_lock_key"),endpoint=device.get("serial"))
    if args.device!="auto":
        physical={key:v for key,v in physical.items() if key in known and known[key][0]==args.device}
    if args.operation=="discover":
        output["phones"]=[dict(model=r.model,device=known[key][0] if key in known else None,
                               configured=key in known and bool(known[key][2].get("ble_navigation")))
                          for key,(_,r,_) in physical.items()]
        return None
    if len(physical)!=1:raise ble.LinkError("select_one_phone" if physical else "offline")
    key,(serial,item,transport)=next(iter(physical.items()))
    prior=known.get(key)
    if prior and prior[2].get("ble_navigation"):
        if board and prior[2]["ble_navigation"]["port"]!=board:raise ble.LinkError("wrong_board")
        return prior[0]
    if args.operation not in ("adapt","pair") or errors:raise ble.LinkError("binding_conflict")
    alias=_register(work,serial,item,transport,board,prior,control,**({"pair":True} if args.operation=="pair" else {}))
    output.update(registered=True)
    return alias


def _neutral(phone):
    hid.guard(phone)
    current=obs.foreground(phone)
    if current not in ((cal.PACKAGE,".Measure"),(cal.PACKAGE,cal.PACKAGE+".Measure")):
        raise ble.LinkError("calibration_surface_changed")


def _open(phone,work):
    if getattr(phone,"cast_only",False) is True or observer(phone):
        _neutral(phone)
        return
    setup._install(phone,work,cal.PACKAGE)
    setup._setup_call(phone,"shell","am","start","-W","-f","0x10008000","-n",cal.PACKAGE+"/.Measure")
    phone.pause(.8)


def _read(phone):
    return cal.read_surface(phone)


def benchmark(phone,ctl,display):
    """Explicit diagnostics only. Both rates touch only the neutral target."""
    results=[]
    presses=0
    for x,y in ((.5,.5),(.70,.915),(.15,.10)):
        point=(round(x*display.width),round(y*display.height))
        for mode in (2,display.step):
            d=display if mode==display.step else Display(display.width,display.height,display.travel_x,display.travel_y,mode)
            op=d.gesture("tap",*point)
            timing={}
            start=time.monotonic()
            ctl._send_batch((op,),lambda:_neutral(phone),timing=timing)
            elapsed=round(1000*(time.monotonic()-start))
            _,_,down,up,px,py=_read(phone)
            presses+=1
            if (down,up)!=(presses,presses):raise ble.LinkError("unexpected_press")
            error=[abs(px-point[0]),abs(py-point[1])]
            results.append(dict(target=list(point),step=mode,operation=op.name,ms=elapsed,error_px=error,timing=timing))
            if mode==display.step and max(error)>12:raise ble.LinkError("calibration_unstable")
    return results


def rapid_benchmark(phone,ctl,display):
    """Time the actual controller, then read the neutral app's physical events."""
    samples=[]
    def target(fx,fy):return round(fx*display.width),round(fy*display.height)
    def run(start,end=None,ms=0):
        op=display.gesture("drag" if end else "tap",*start,end=end,ms=ms)
        timing={}
        ctl._send_batch((op,),lambda:_neutral(phone),timing=timing)
        ex,ey,down,up,x,y=_read(phone)
        if down!=up or down!=len(samples)+1:raise ble.LinkError("unexpected_press")
        row=dict(operation=op.name,target=list(start),ms=timing["total"],timing=timing,
                 error_px=[x-start[0],y-start[1]])
        if end:
            row.update(duration_ms=ms,end=list(end),end_error_px=[ex-end[0],ey-end[1]])
        samples.append(row)
    points=[target(.5,.5),target(.70,.915),target(.15,.10)]
    for pos in points+points[::-1]:run(pos)
    for ms in (520,300):run(target(.28,.78),target(.28,.38),ms)
    taps=samples[:6]
    return dict(measurements=samples,under_second=sum(r["ms"]<1000 for r in taps),
                tap_count=len(taps),max_click_error_px=max(abs(e) for r in taps for e in r["error_px"]),
                max_drag_error_px=max(abs(e) for r in samples[6:] for e in r["end_error_px"]))


def _adapt(phone,ctl,state,report):
    old=ctl.link.get("pointer",{})
    if state.get("corners")==1:
        if old and 12<=old.get("step",40)<=96:
            try:
                profile,details=cal.calibrate(phone)
                if max(details["max_error_px"])<=10:
                    report.append({"mode":profile["step"],"result":"accepted"})
                    return profile,details
            except hid.HidUnavailable as exc:
                if str(exc) not in ("calibration_unstable","calibration_insufficient"):raise
        try:
            return cal.calibrate(phone,adaptive=True,report=report,rapid=state.get("rapid")==1,
                                 guided=state.get("guided")==1)
        except hid.HidUnavailable as exc:
            if str(exc) not in ("calibration_unstable","calibration_insufficient"):raise
            if old:raise
            return cal.calibrate(phone,precise=True)
    try:
        return cal.calibrate(phone)
    except hid.HidUnavailable as exc:
        if str(exc) not in ("calibration_unstable","calibration_insufficient") or state.get("ext")!=1:raise
        return cal.calibrate(phone,precise=True)


def _prepare_keyboard(phone,link,work,output):
    if getattr(phone,"cast_only",False) is True:
        if not phone.state()["decoder"]:
            output["keyboard_pending"]="physical_ime_not_selected"
            return {}
        return {"keyboard":"phoneflow","ime_previous":None}
    try:
        return setup._keyboard(phone,link,work,True)
    except ble.LinkError as exc:
        # No installation retry or forced input-method change. The independent
        # pointer can still be calibrated if the owner has not changed surfaces.
        if str(exc) not in ("physical_ime_not_selected","keyboard_changed","decoder_not_enabled","installed_apk_changed",
                            "build_hid_tools","unexpected_apk"):raise
        output["keyboard_pending"]=str(exc)
        return {}


def execute(work,args,output):
    alias=identify(work,args,output)
    if not alias:return {**output,"status":"completed"}
    output["device"]=alias
    access,link=route(work,alias)
    path=access.binding(alias)["config"]
    original=path.read_bytes()
    with access.target(alias,writing=True,allow_bound_usb=True,timeout=420) as (phone,_):
        ctl=hid.require_binding(phone,link)
        hid.check_phone(phone,link)
        hid.guard(phone)
        phone.guard_call(force=True)
        if setup.maintenance_screen(phone,alias,link).status!="ready":raise ble.LinkError("locked")
        owner.initial_touch_guard(phone,phone.owner_state)
        origin=obs.foreground(phone)
        if not origin or (origin[0]!=cal.PACKAGE and not owner.launcher_surface(phone,origin)):
            raise ble.LinkError("return_home")
        if hid.screen_angle(phone)!=0:raise ble.LinkError("portrait_required")
        with ble.bound_link(link) as wire:
            state=ctl._connect(wire,output)
        output["capabilities"]=dict(input_nodes=len(ctl._nodes),consumer=bool(state["consumer"]),
                                    corners=bool(state.get("corners")),rapid=bool(state.get("rapid")),
                                    guided=bool(state.get("guided")) and getattr(phone,"cast_only",False) is not True,bonds=state["bonds"])
        if args.operation=="benchmark":
            display=ctl.display()
            fast=display.step in RAPID_RATES or display.step==GUIDED
            if not fast and (display.step not in CORNER_RATES or max(display.travel_x,display.travel_y)>2400):
                raise ble.LinkError("adapt_first")
            _open(phone,work)
            if fast:
                output.update(rapid_benchmark(phone,ctl,display))
            else:
                output["measurements"]=benchmark(phone,ctl,display)
                elapsed=[m["ms"] for m in output["measurements"]]
                output["speedup"]=round(sum(elapsed[::2])/max(1,sum(elapsed[1::2])),2)
        else:
            changes=_prepare_keyboard(phone,link,work,output)
            hid.guard(phone)
            if obs.foreground(phone)!=origin:raise ble.LinkError("return_home")
            _open(phone,work)
            output["rates"]=[]
            try:
                profile,details=_adapt(phone,ctl,state,output["rates"])
            except hid.HidUnavailable as exc:
                raise ble.LinkError(str(exc)) from None
            changes["pointer"]=profile
            hid.guard(phone)
            setup.update_config(path,original,link,changes)
            output.update(pointer=profile,measurement=details,keyboard=changes.get("keyboard",link.get("keyboard","us")))
        if state["consumer"]:
            ctl._send_batch((Operation("key","HOME"),),lambda:_neutral(phone))
            output["home_requested"]=True
    return {**output,"status":"partial" if output.get("keyboard_pending") else "completed"}
