"""Operator-only pairing. No secrets in arguments, profiles, workflow snapshots or reports."""
from getpass import getpass
from hashlib import sha256
from pathlib import Path
import re
import sys
import tomllib
from types import SimpleNamespace
from uuid import uuid4

from .. import live, ownership, templates
from ..console.__main__ import default_configs
from ..device import ble_navigation as ble, cast, cast_transport as net, fleet_wire
from ..device import hid_calibration, hid_control, human_priority
from ..device.commands import Control, UserActionRequired, CommandError, BudgetExpired
from ..device.hid_profile import Operation
from . import hid_onboarding, hid_setup


def catalog(work):
    devices,meta,errors=templates.device_catalog(default_configs(work/"config"))
    if errors:raise ble.LinkError("profile_conflict")
    return {a:(row[0],live.binding(row[0],a)[0],meta[a]["label"]) for a,row in devices.items()}


def board_list(work):
    from serial.tools import list_ports
    profiles=catalog(work)
    rows=[]
    for port in list_ports.comports():
        if (port.vid,port.pid)!=(0x303a,0x1001) or not re.fullmatch(r"COM[1-9]\d{0,3}",port.device):
            continue
        labels=[]
        for _,s,name in profiles.values():
            link=s.get("ble_navigation",{})
            if link and ble.relocated_port([port],link["board_sha256"]):labels.append(name)
        rows.append({"port":port.device,"devices":labels})
    return sorted(rows,key=lambda row:row["port"])


def check_room(profiles, alias, link, pin=None):
    count=0
    for name,(_,s,_) in profiles.items():
        if name==alias:continue
        other=s.get("ble_navigation",{})
        if name.casefold()==alias.casefold() or pin and pin==s["device"].get("cast_pin"):
            raise ble.LinkError("phone_already_bound")
        if other and (link["peer"]==other.get("peer") or link.get("phone_sha256")==other["phone_sha256"]):
            raise ble.LinkError("phone_already_bound")
        if other.get("board_sha256")==link["board_sha256"]:
            if "peer" not in other:raise ble.LinkError("exclusive_board")
            count+=1
    if count>=2:raise ble.LinkError("board_capacity")


def new_link(profiles,alias,port):
    if not re.fullmatch("[a-zA-Z][a-zA-Z0-9_-]{0,34}",alias) or alias=="auto":
        raise ble.LinkError("invalid_alias")
    port,state=hid_onboarding._board(port)
    if state["v"]!=4:raise ble.LinkError("fleet_firmware_required")
    address=getpass("在本机输入手机「关于手机」中的蓝牙地址，输入不显示  ").strip()
    if not address:raise ble.LinkError("bond_unavailable")
    tag=hid_control.peer_tag(None,address)
    link=dict(port=port,peer=tag,board_sha256=ble.fingerprint(state),keyboard="phoneflow")
    check_room(profiles,alias,link)
    return link


def profile(original, alias, host, pin, link):
    if original is None:
        serial="cast-"+pin
        link={**link,"phone_sha256":sha256(serial.encode()).hexdigest()}
        original=hid_onboarding._new_config(alias,alias,serial,serial,link)
    values=dict(driver="cast",cast_host=host,cast_pin=pin,adb_path=None)
    before=tomllib.loads(original.decode("utf8"))
    if (before["device"]["alias"]!=alias or before["ble_navigation"]!=link or
            before["device"].get("cast_pin",pin)!=pin):
        raise ble.LinkError("binding_changed")
    raw=hid_setup._edit_section(original.decode("utf8"),"device",values).encode("utf8")
    settings=tomllib.loads(raw.decode("utf8"))
    dev={**before["device"],**values}
    dev.pop("adb_path")
    if settings!={**before,"device":dev}:raise ble.LinkError("unsupported_config")
    net.validate(settings)
    return raw,settings


def commit(work,path,original,raw):
    # Re-check the selected file after interactive input. Never replace a newly
    # arrived phone or another operator's newer calibration.
    path.parent.mkdir(exist_ok=True,parents=True)
    tmp=path.with_name("."+uuid4().hex+".tmp")
    try:
        tmp.write_bytes(raw)
        if original is None:
            if path.exists():raise ble.LinkError("binding_changed")
            path.hardlink_to(tmp)
        else:
            if original==raw:return
            backups=work/".local"/"cast-backup"
            backups.mkdir(exist_ok=True,parents=True)
            (backups/(path.name+"."+sha256(original).hexdigest()[:16]+".bak")).write_bytes(original)
            if path.read_bytes()!=original:raise ble.LinkError("binding_changed")
            tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def prove(phone,key):
    """A matching encrypted connection and a bond alone do not prove routing.
    Require HID motion on the local pairing activity, never button-down or text.
    """
    ctl=phone.hid
    with human_priority.observe(phone,key):
        with ble.bound_link(ctl.link) as wire:
            state=ctl._connect(wire,{})
        address=ble.address(state)
        def counter():
            phone.guard_call(force=True)
            data=phone.board(address)
            n=data.get("hover")
            if type(n) is not int or n<0 or not phone.composite():
                raise ble.LinkError("open_cast_panel")
            return n
        # The first diagonal move frees a pointer parked on a display edge.
        for movement in ("-64,-64","96,96","-48,-48"):
            before=counter()
            if not ctl._send_batch((Operation("relative",movement),),lambda:counter()==before):
                raise ble.LinkError("wrong_hid_route")
            phone.pause(.52)
            after=counter()
            if movement!="-64,-64" and after<=before:raise ble.LinkError("wrong_hid_route")
        if state.get("ext")==1 and state.get("corners")==1:
            return hid_calibration.viewer_fit(phone,address,guided=state.get("guided")==1 and state.get("rapid")==1)


def link_for(profiles,alias,port):
    if alias not in profiles:
        if port is None:raise ble.LinkError("new_phone_requires_board")
        return new_link(profiles,alias,port)
    link=profiles[alias][1].get("ble_navigation",{})
    if port or "peer" not in link:raise ble.LinkError("select_fleet_phone")
    check_room(profiles,alias,link)
    return link


def pair(work,alias,port):
    profiles=catalog(work)
    link=link_for(profiles,alias,port)
    path=profiles[alias][0] if alias in profiles else work/"config"/("local."+alias+".toml")
    original=path.read_bytes() if alias in profiles else None
    host=net.address(input("手机投屏页显示的局域网 IP  ").strip())
    prefix=input("投屏页显示的 16 位指纹  ").strip().lower().replace(" ","")
    if not re.fullmatch("[0-9a-f]{16}",prefix):raise ble.LinkError("invalid_fingerprint")
    if any(s["device"].get("cast_pin","").startswith(prefix) for a,(_,s,_) in profiles.items() if a!=alias):
        raise ble.LinkError("phone_already_bound")
    old=profiles[alias][1]["device"].get("cast_pin") if alias in profiles else None
    if old and not old.startswith(prefix):raise ble.LinkError("wrong_phone")
    code=getpass("本机输入投屏页的配对码。上次已配对但未完成核对可直接回车  ").strip()
    control=Control(run_timeout=150,call_timeout=6)
    if code:
        pin,token=net.pair(host,prefix,code,control)
    else:
        # Unauthenticated probe carries no secrets or phone data.
        pin,_=net._request(host,prefix,"INFO",control,pairing=True)
        token=net.vault({"cast_pin":pin},pending=True)
    raw,s=profile(original,alias,host,pin,link)
    check_room(profiles,alias,s["ble_navigation"],pin)
    phone=cast.CastPhone(s,control,net.Client(host,pin,token))
    key=ownership.route(s["device"])[2]
    with fleet_wire.exclusive(key,1.5):
        if not phone.state()["primary"]:raise ble.LinkError("cast_profile_ambiguous")
        calibration=prove(phone,key)
        if calibration:
            pointer,_=calibration
            raw=hid_setup.edited_config(raw,s["ble_navigation"],{"pointer":pointer})
            s=tomllib.loads(raw.decode("utf8"))
        decoder=phone.state()["decoder"]
        with fleet_wire.exclusive("cast-enrollment",2):
            check_room(catalog(work),alias,s["ble_navigation"],pin)
            net.vault(net.validate(s),value=token)
            commit(work,path,original,raw)
    return {"paired":True,"hid_motion":True,"decoder":decoder,
            "calibrated":bool(s["ble_navigation"].get("pointer"))}


def update_address(work,alias,path,s,host):
    old=path.read_bytes()
    d=s["device"]
    raw,updated=profile(old,alias,host,d["cast_pin"],s["ble_navigation"])
    if tomllib.loads(old.decode("utf8"))["device"]!=d:raise ble.LinkError("binding_changed")
    cast.configured(updated,Control(run_timeout=7)).state()
    with fleet_wire.exclusive(s["_lock_key"],1.5):
        commit(work,path,old,raw)


def run(work,alias,op,port=None):
    if op=="boards":return {"boards":board_list(work)}
    if not alias:raise ble.LinkError("select_fleet_phone")
    if op=="pair":return pair(work,alias,port)
    profiles=catalog(work)
    if op=="prepare":
        link=link_for(profiles,alias,port)
        with ble.bound_link(link) as wire:
            state=ble.status(wire)
            wire.write(f"nav pair {state['boot']}\n".encode("ascii"))
        return {"await_button":True}
    if alias not in profiles:raise ble.LinkError("unknown_device")
    path,s,_=profiles[alias]
    if s["device"]["driver"]!="cast":raise ble.LinkError("pair_first")
    if op=="address":
        update_address(work,alias,path,s,net.address(input("投屏页新的局域网 IP  ").strip()))
        return {"address_updated":True}
    if op=="adapt":
        return hid_setup.command(SimpleNamespace(work_dir=work,device=alias,operation="calibrate",
                                                 model=None,board_port=None))
    if op!="status":raise ble.LinkError("invalid_operation")
    phone=cast.configured(s,Control(run_timeout=7))
    info=phone.state()
    return dict(screen=phone.power().status,decoder=info["decoder"],human=info["human"],call=info["call"],
                shared=[app for i,app in enumerate(("小红书","抖音","微信")) if info["mask"] & (1<<i)],
                calibrated=bool(phone.hid.link.get("pointer")),observation="cast")


HINTS={
    "cast_profile_ambiguous":"无法区分主用户和其他系统用户，未切换这台手机。",
    "wrong_hid_route":"鼠标没有落在这台手机。核对蓝牙配对，停在投屏首页，再次配对时配对码直接回车。",
    "open_cast_panel":"请让手机停在投屏首页并保持亮屏，再次配对时配对码直接回车。",
    "board_capacity":"这块板已有两台手机，请为新手机选择另一块双通道板。",
    "calibration_surface_changed":"请停在本地投屏首页再校准。旧版投屏请打开鼠标校准工具。",
    "return_home":"请在手机打开鼠标校准工具，静置片刻再开始。",
    "phone_already_bound":"这台手机已有独立配置，请选择原来的手机。",
    "pair_first":"请先选择配对并切换。",
    "DeviceOffline":"连接未建立。检查手机投屏、指纹和同一 Wi-Fi。配对码只在本机输入。",
    "PhoneOwnerActive":"手机正在使用或已暂停，请恢复投屏并静置五秒。",
}


def wizard(work):
    profiles=catalog(work)
    options=[(a,s,name) for a,(_,s,name) in profiles.items() if s.get("ble_navigation",{}).get("peer")]
    print("PhoneFlow  ·  ESP32 键鼠与本地投屏\n仅更改所选手机。不会发消息，也不会启动值守。")
    for i,(_,s,label) in enumerate(options,1):
        print(i,label,"已切换" if s["device"]["driver"]=="cast" else "待配对")
    print("0 接入新手机")
    pick=int(input("选择手机  "))
    if not 0<=pick<=len(options):raise ValueError
    if pick:
        alias=options[pick-1][0]
        port=None
        print("1 配对并切换    2 查看投屏    3 更新手机地址    4 校准鼠标")
        op={"1":"pair","2":"status","3":"address","4":"adapt"}[input("选择操作  ").strip()]
    else:
        alias=input("给新手机起个英文简称  ").strip()
        if alias in profiles:raise ble.LinkError("phone_already_bound")
        for item in board_list(work):print(item["port"],"、".join(item["devices"]) or "尚未登记手机")
        port=input("为新手机选择一块板，输入上面显示的 COM 名称  ").strip().upper()
        op={"1":"prepare","2":"pair"}[input("1 准备蓝牙首次配对    2 已完成蓝牙配对，切换投屏  ").strip()]
    if op=="pair":print("请留在手机投屏首页。核对时鼠标会轻移三次，不点击。")
    data=run(work,alias,op,port)
    if data.get("await_button"):
        print("请按板上 BOOT 一次，在新手机蓝牙页选择 PhoneFlow Bench Pointer 确认。完成后重新打开本向导，选择已完成蓝牙配对。")
    elif data.get("paired"):print("已核对手机和蓝牙通道，可以回桌面了。")
    elif op=="status":
        print("本次共享","、".join(data["shared"]),"  屏幕",{"ready":"已解锁","locked":"锁屏","sleeping":"熄屏"}[data["screen"]])
        if data["human"] or data["call"]:print("正在让出操作权，等待人工使用或通话结束。")
    elif data.get("status")=="failed":print(HINTS.get(data.get("reason"),"校准未完成，原设置已保留。"))
    else:print("已完成")
    if data.get("decoder") is False or data.get("keyboard_pending"):print("中文输入需在手机上选择 PhoneFlow 蓝牙键盘。")
    if data.get("calibrated") is False:print("请停在投屏首页选择校准鼠标。旧版请先打开鼠标校准工具。")
    return data


def command(args):
    try:
        if args.operation in {"setup","prepare","pair","address"} and not sys.stdin.isatty():
            raise ble.LinkError("local_terminal_required")
        data=wizard(args.work_dir) if args.operation=="setup" else run(args.work_dir,args.device,args.operation,args.board_port)
        return {"status":"completed",**data}
    except (ValueError,OSError,UserActionRequired,CommandError,BudgetExpired,EOFError,KeyError,
            live.DeviceNotConfigured,ble.LinkError) as exc:
        reason=str(exc) if isinstance(exc,ble.LinkError) and re.fullmatch("[a-z_]{2,48}",str(exc)) else type(exc).__name__
        print(HINTS.get(reason,"未完成，请检查选择的手机、投屏和蓝牙连接。"),file=sys.stderr)
        return {"status":"failed","reason":reason}
