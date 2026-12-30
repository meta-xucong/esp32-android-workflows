"""Zero ADB transport, physical routing, disclosure and recovery. No live phones."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from hashlib import sha256
from pathlib import Path
import os
import secrets
import socket
import ssl
import struct
import subprocess
import tempfile
import threading
import tomllib
from unittest import TestCase,skipUnless
from unittest.mock import Mock,patch

from phoneflow import live,ownership,templates
from phoneflow.assistant import cast_setup as wizard, hid_setup, hid_onboarding
from phoneflow.console.access import Access
from phoneflow.device import ble_navigation as ble,cast,cast_transport as net,hid_control as hid
from phoneflow.device import human_priority,screen,hid_system,hid_calibration
from phoneflow.device.android import Android,LayoutUnavailable
from phoneflow.device.commands import Control,DeviceOffline,PhoneCallActive,PhoneOwnerActive,Process,HidUncertain
from tests.test_m53_hid import Radio, UI, LINK, XHS, DY


real_run,real_adb=Process.run,Android.adb


def config(n=1, pin=None):
    peer=f"{n:024x}"
    device="unit"+str(n)
    link={**LINK,"peer":peer,"keyboard":"phoneflow","board_sha256":ble.fingerprint(board_state(n))}
    link.pop("phone_sha256")
    raw,s=wizard.profile(None,device,"192.168.40."+str(n),pin or f"{n:064x}",link)
    text=hid_setup._edit_section(raw.decode(),"ble_navigation.pointer",
           dict(width=1080,height=2400,travel_x=1080,travel_y=2400,step=26))
    return text.encode(),tomllib.loads(text)


def board_state(n):
    return {"board":f"{0x060504030201+(n-1)//2:012x}"}


class Feed:
    def __init__(self,s,pkg):
        self.pin=s["device"]["cast_pin"]
        self.calls=[]
        self.state=dict(awake=True,locked=False,human=False,touch=0,call=False,width=1080,primary=True,
                        height=2400,decoder=True,ime_top=0,home="local.home/local.home.Launcher",
                        package=pkg,activity=pkg+".Main",rotation=0,mask=7)
        self.board=dict(mouse=True,keys=True,bonded=True,KEY_BACK=True,hover=0)
        self.panel=UI.format(pkg).encode()
        self.lock=dict(ids=["pinEntry"],entry="empty")
        self.image=b"\x89PNG\r\n\x1a\n\0\0\0\rIHDR"+struct.pack(">II",1080,2400)+b"0"*16
    def metadata(self,cmd,ctl):
        ctl.remaining()
        self.calls.append(cmd)
        if cmd=="STATE":return self.state.copy()
        if cmd=="LOCK":return self.lock.copy()
        if cmd.startswith("BOARD "):return self.board.copy()
        raise AssertionError(cmd)
    def read(self,cmd,ctl):
        self.calls.append(cmd)
        if cmd=="TREE "+self.state["package"]:return self.panel
        if cmd=="PNG "+self.state["package"]:return self.image
        raise AssertionError(cmd)


def handset(n=1,package=XHS):
    _,s=config(n)
    tr=Feed(s,package)
    phone=cast.CastPhone(s,Control(),tr)
    phone.owner_state=Mock()
    phone.control.pause=lambda _:None
    radio=Radio()
    radio.s.update(board_state(n))
    radio.tag=s["ble_navigation"]["peer"]
    return phone,tr,radio


def desktop(feed, page=2, extra=""):
    feed.state.update(package="local.home",activity="local.home.Launcher")
    icon=('text="小红书" clickable="true" enabled="true" visible-to-user="true" bounds="[700,1415][954,1667]"'
          if page==2 else 'text="小红书" visible-to-user="false" bounds="[0,1415][-62,1667]"')
    feed.panel=(f'<hierarchy><node package="local.home" bounds="[0,0][1080,2400]">'
                f'<node package="local.home" {icon}/>'
                f'<node package="local.home" content-desc="第{page}页，共3页" bounds="[0,1895][1080,2060]"/>'
                f'{extra}</node></hierarchy>').encode()


class Offline(TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.work=Path(self.tmp.name)
        for p in (patch.object(Android,"adb",side_effect=AssertionError("adb")),
                  patch.object(Process,"run",side_effect=AssertionError("process")),
                  patch.object(ble,"serial_link",side_effect=AssertionError("physical COM"))):
            p.start()
            self.addCleanup(p.stop)
    def file(self,n=1):
        raw,s=config(n)
        path=self.work/"config"/("local.unit"+str(n)+".toml")
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(raw)
        return path,s


class Product(Offline):
    def test_short_pointer_travel_needs_one_long_desktop_stroke_in_either_direction(self):
        for page,direction in ((1,-1),(3,1)):
            p,f,r=handset()
            p.hid.link["pointer"].update(travel_x=410,travel_y=902)
            desktop(f,page)
            def pause(_):
                if r.ops and r.ops[-1][0]=="drag":desktop(f)
            p.control.pause=pause
            with patch.object(ble,"bound_link",return_value=nullcontext(r)):
                p.hid.open_app(XHS,launcher_only=True)
            self.assertEqual([a[0] for a in r.ops],["drag","tap"])
            _,_,dx,dy,ms,_,_=map(int,r.ops[0][1].split(","))
            self.assertGreater(direction*dx,290)
            self.assertEqual((dy,ms),(0,189))
            self.assertEqual(f.calls.count("TREE local.home"),2)

    def test_managed_cast_search_uses_physical_chinese_frames_on_both_apps(self):
        from phoneflow.adapters.hid_navigation import search_writer
        for pkg,app in ((XHS,"xhs"),(DY,"douyin")):
            p,f,r=handset(package=pkg)
            p.hid.link.update(keyboard="managed",ime_previous="other.ime/.Main")
            p.hid.target(pkg)
            with patch.object(ble,"bound_link",return_value=nullcontext(r)):
                write,_=search_writer(p,app,"手机拍日落")
                write()
            self.assertEqual([a[0] for a in r.ops],["frame","frame"])
            payload=b"".join(bytes.fromhex(row[1][1:]) for row in r.ops)
            self.assertEqual(payload[2:].decode(),"手机拍日落")
            self.assertEqual(f.calls.count("TREE "+pkg),1)

    def test_cast_launcher_uses_visible_page_and_only_one_icon_press(self):
        p,f,r=handset()
        desktop(f,3)
        def pause(_):
            if r.ops and r.ops[-1][0]=="drag":desktop(f)
        p.control.pause=pause
        with patch.object(ble,"bound_link",return_value=nullcontext(r)):
            p.hid.open_app(XHS,launcher_only=True)
        self.assertEqual([a[0] for a in r.ops],["drag","tap"])
        self.assertEqual(f.calls.count("TREE local.home"),2)
        self.assertFalse(any(c.startswith("PNG ") for c in f.calls))

    def test_cast_home_key_success_has_no_extra_motion(self):
        p,f,r=handset(package=DY)
        def pause(_):
            if r.ops and r.ops[-1]==["key","HOME"]:desktop(f)
        p.control.pause=pause
        with patch.object(ble,"bound_link",return_value=nullcontext(r)):
            p.hid.open_app(XHS)
        self.assertEqual([a[0] for a in r.ops],["key","tap"])
        self.assertEqual(f.calls.count("TREE local.home"),1)

    def test_console_and_live_use_same_hid_for_three_platforms(self):
        path,s=self.file()
        devices,meta,errors=templates.device_catalog([path])
        self.assertFalse(errors)
        self.assertEqual(meta["unit1"]["transport"],"cast")
        for app in cast.APPS:
            feed=Feed(s,app)
            with patch.object(net.Client,"configured",return_value=feed):
                with Access(devices).target("unit1") as (p,_):
                    self.assertEqual(screen.read_screen(p).status,"ready")
                    p.require_focus(app)
                    self.assertEqual(p.layout().find("node").get("package"),app)
                    self.assertEqual(p.capture(app),feed.image)
                    self.assertEqual(p.hid.package,app)
                with patch.object(human_priority,"State"),patch("phoneflow.runtime.execute") as execute:
                    live.execute(self.work,alias="unit1",config=path,snapshot={})
                    call=execute.call_args.kwargs
                    self.assertTrue(call["snapshot"]["hid_profile"])
                    self.assertTrue(call["binding"]["stable"])
                    self.assertTrue(call["recover_device"])
                    self.assertIn("android.back",call["build_actions"](call["snapshot"]))

    def test_real_controller_dispatches_only_to_radio(self):
        for pkg in (XHS,DY):
            p,f,r=handset(package=pkg)
            with patch.object(ble,"bound_link",return_value=nullcontext(r)):
                p.hid.target(pkg)
                p.tap(123,456)
                p.swipe(510,1550,510,860)
                p.text("学摄影")
                p.key("BACK")
                self.assertEqual([op[0] for op in r.ops],["tap","drag","frame","key"])
                self.assertTrue(any(c.startswith("TREE ") for c in f.calls))
                self.assertEqual(p.control.metrics["hid_actions"],4)

    def test_16_parallel_independent_routes_and_screens(self):
        pairs=[handset(i,XHS if i%2 else DY) for i in range(1,17)]
        radios={r.tag:r for _,_,r in pairs}
        self.assertEqual(len(set(r.s["board"] for r in radios.values())),8)
        barrier=threading.Barrier(16)
        def job(row):
            p,f,r=row
            p.hid.target(f.state["package"])
            barrier.wait(8)
            p.tap(100+int(r.tag,16),400)
            return r.ops[0][1]
        with patch.object(ble,"bound_link",side_effect=lambda link:nullcontext(radios[link["peer"]])):
            with ThreadPoolExecutor(16) as pool:answers=list(pool.map(job,pairs))
        self.assertEqual(len(set(answers)),16)
        self.assertTrue(all(len(r.ops)==1 for _,_,r in pairs))

    def test_existing_identity_keeps_lock_and_settings_but_renews_grant(self):
        raw,s=config()
        d=s["device"]
        original=hid_setup._edit_section(raw.decode(),"device",dict(driver="adb",cast_pin=None,cast_host=None)).encode()
        before=tomllib.loads(original.decode())
        updated,settings=wizard.profile(original,d["alias"],d["cast_host"],d["cast_pin"],s["ble_navigation"])
        self.assertEqual(settings,s)
        self.assertEqual(ownership.route(before["device"])[2],ownership.route(d)[2])
        self.assertNotEqual(ownership.route(before["device"])[3],ownership.route(d)[3])
        path=self.work/"config/local.unit1.toml"
        path.parent.mkdir()
        path.write_bytes(original)
        wizard.commit(self.work,path,original,updated)
        self.assertEqual(next((self.work/".local/cast-backup").iterdir()).read_bytes(),original)
        self.assertEqual(live.binding(path,"unit1")[0]["device"]["driver"],"cast")

    def test_proof_moves_without_button_or_text(self):
        p,f,r=handset()
        def pause(_):f.board["hover"]+=1
        p.control.pause=pause
        with patch.object(ble,"bound_link",return_value=nullcontext(r)):
            wizard.prove(p,"unit1")
        self.assertEqual([x[0] for x in r.ops],["relative"]*3)

    def test_phone_approves_projection_and_calibration_uses_its_tree(self):
        p,f,r=handset(package=hid_calibration.PACKAGE)
        f.state["activity"]=hid_calibration.PACKAGE+".Measure"
        f.panel=('<hierarchy><node package="'+hid_calibration.PACKAGE+'" content-desc="position 200 333 0 0 0 0"/></hierarchy>').encode()
        hid_onboarding._open(p,self.work)
        self.assertEqual(hid_calibration.read_surface(p),(200,333,0,0,0,0))
        self.assertEqual(p.size(),(1080,2400))

    def test_keyboard_choice_never_calls_ime_set(self):
        p,f,r=handset()
        self.assertEqual(hid_setup._keyboard(p,p.hid.link,self.work,True)["keyboard"],"phoneflow")
        self.assertEqual(hid_setup._keyboard(p,p.hid.link,self.work,False)["keyboard"],"us")
        self.assertEqual(f.calls,["STATE"])

    def test_pc_pair_to_switch_and_relocate(self):
        path,s=self.file()
        orig=hid_setup._edit_section(path.read_text("utf8"),"device",dict(driver="adb",cast_pin=None,cast_host=None)).encode()
        path.write_bytes(orig)
        token=secrets.token_hex(32)
        d=s["device"]
        with patch("builtins.input",side_effect=[d["cast_host"],d["cast_pin"][:16]]),patch.object(wizard,"getpass",return_value="00000000"), \
             patch.object(net,"pair",return_value=(d["cast_pin"],token)),patch.object(net,"vault") as save, \
             patch.object(wizard,"prove",return_value=None),patch.object(net.Client,"metadata",return_value=Feed(s,XHS).state), \
             patch.object(wizard.fleet_wire,"exclusive",return_value=nullcontext()):
            report=wizard.pair(self.work,"unit1",None)
            self.assertTrue(report["hid_motion"])
            self.assertNotIn(token,path.read_text())
            save.assert_called_once_with(net.validate(s),value=token)
            old=live.binding(path,"unit1")[0]
            save.return_value=token
            wizard.update_address(self.work,"unit1",path,old,"10.0.3.42")
            after=live.binding(path,"unit1")[0]
            self.assertEqual(old["_binding"],after["_binding"])
            self.assertEqual(after["device"]["cast_host"],"10.0.3.42")
            self.assertIn("小红书",wizard.run(self.work,"unit1","status")["shared"])

    @skipUnless(os.name=="nt","Windows DPAPI")
    def test_windows_sealed_token_and_binding(self):
        _,s=config()
        identity=net.validate(s)
        secret=secrets.token_hex(32)
        with patch.object(Path,"home",return_value=self.work):
            self.assertEqual(net.vault(identity,value=secret),secret)
            self.assertNotIn(secret.encode(),next(self.work.rglob("*.dat")).read_bytes())
            with self.assertRaises(DeviceOffline):net.vault({**identity,"peer":"c"*24})


class Compatibility(Offline):
    def test_normal_travel_and_precision_profiles_retain_desktop_drag(self):
        for travel,step in ((1080,26),(540,26),(410,5),(410,10)):
            p,f,_=handset()
            p.hid.link["pointer"].update(travel_x=travel,step=step)
            desktop(f,3)
            # Compare before firmware-specific splitting into point/press.
            with patch.object(p.hid,"run",side_effect=lambda *a,**kw:desktop(f)) as run:
                p.hid.open_app(XHS,launcher_only=True)
            operations=[c.args[0][0] for c in run.call_args_list]
            self.assertEqual([op.name for op in operations],["drag","tap"])
            _,_,dx,dy,ms,_,_=map(int,operations[0].payload.split(","))
            self.assertAlmostEqual(dx/travel,.57,delta=.005)
            self.assertEqual((dy,ms),(0,240))

    def test_ime_switched_after_editor_snapshot_blocks_first_frame(self):
        p,f,r=handset()
        p.hid.target(XHS)
        p.state()
        f.state["decoder"]=False
        with patch.object(ble,"bound_link",return_value=nullcontext(r)):
            with self.assertRaisesRegex(hid.HidUnavailable,"physical_ime_not_selected"):
                p.text("手机摄影")
        self.assertFalse(r.ops)
        self.assertEqual(p.control.metrics["hid_unknown"],0)

    def test_cast_ignored_home_uses_existing_edge_gesture_once(self):
        p,f,r=handset(package=DY)
        r.s.update(consumer=2)
        f.board.update(KEY_HOMEPAGE=True)
        def pause(_):
            if r.ops and r.ops[-1][0]=="drag":desktop(f)
        p.control.pause=pause
        with patch.object(ble,"bound_link",return_value=nullcontext(r)):
            p.hid.open_app(XHS)
        self.assertEqual([a[0] for a in r.ops],["key","drag","tap"])
        self.assertEqual(p.control.metrics["hid_home_gestures"],1)

    def test_home_gesture_never_repeats_when_launcher_absent(self):
        for consumer in (0,1):
            p,f,r=handset(package=DY)
            r.s["consumer"]=consumer
            with patch.object(ble,"bound_link",return_value=nullcontext(r)):
                with self.assertRaisesRegex(hid.HidUnavailable,"foreground_changed"):p.hid.open_app(XHS)
            self.assertEqual([a[0] for a in r.ops],["key","drag"] if consumer else ["drag"])

    def test_adb_free_launcher_stops_old_profiles_before_any_process(self):
        # The real class is patched by Offline; exercise the actual process
        # boundary separately without ever allowing a child process.
        with patch.dict(os.environ,PHONEFLOW_CAST_ONLY="1"),patch.object(subprocess,"Popen",side_effect=AssertionError("spawned")):
            with self.assertRaises(DeviceOffline):real_run.__get__(Process("unused"))(("devices",),Control())
            with self.assertRaises(DeviceOffline):real_adb("unused","serial",Control())

    def test_offline_then_same_pin_recovers_without_send(self):
        p,f,r=handset()
        with patch.object(f,"metadata",side_effect=[DeviceOffline(),f.state]):
            with self.assertRaises(DeviceOffline):p.state()
            self.assertTrue(p.disconnected)
            p.reconnect_once()
        self.assertFalse(p.disconnected)
        self.assertFalse(r.ops)

    def test_call_and_human_stop_before_work(self):
        for bit,exc in (("call",PhoneCallActive),("human",PhoneOwnerActive)):
            p,f,r=handset()
            f.state[bit]=True
            with self.assertRaises(exc):
                p.hid.target(XHS)
                p.tap(22,50)
            self.assertFalse(r.ops)

    def test_a_touch_while_waiting_for_model_invalidates_old_session(self):
        p,f,r=handset()
        p.foreground()
        f.state.update(touch=31,human=False)
        with self.assertRaises(PhoneOwnerActive):p.guard_call(force=True)

    def test_lock_only_recognizes_an_explicit_empty_system_pin(self):
        p,f,r=handset()
        f.state.update(locked=True,package="",activity="")
        self.assertTrue(screen.pin_screen(p,require_empty=True))
        f.lock["entry"]="filled"
        self.assertFalse(screen.pin_screen(p,require_empty=True))
        self.assertTrue(screen.pin_screen(p,require_filled=True))
        with self.assertRaises(LayoutUnavailable):p.capture(XHS)
        self.assertFalse(any(a.startswith(("PNG ","TREE ")) for a in f.calls))
        self.assertFalse(r.ops)

    def test_consumer_capabilities_are_phone_specific(self):
        p,f,r=handset()
        r.s.update(consumer=2)
        p.hid.target(XHS)
        with patch.object(ble,"bound_link",return_value=nullcontext(r)):
            p.hid.key("BACK")
            with self.assertRaisesRegex(hid.HidUnavailable,"consumer_unavailable"):p.hid.key("HOME")
        self.assertEqual(len(r.ops),1)

    def test_screen_angle_and_precision_fallback_leave_legacy_setting(self):
        p,f,r=handset()
        p.hid.link["pointer"].update(step=98,coarse_x=1080,coarse_y=2400)
        self.assertEqual(p.hid.display().step,5)
        self.assertEqual(p.hid.link["pointer"]["step"],98)
        f.state.update(width=2400,height=1080,rotation=1)
        p.pause(0)
        self.assertEqual(hid.screen_angle(p),1)
        with self.assertRaises(hid.HidUnavailable):p.hid.display()

    def test_ime_missing_does_not_silently_type_hex(self):
        p,f,r=handset()
        p.hid.link.update(keyboard="managed",ime_previous="other.ime/.Main")
        f.state.update(decoder=False)
        p.hid.target(XHS)
        with self.assertRaisesRegex(hid.HidUnavailable,"physical_ime_not_selected"):p.text("光影")
        self.assertEqual(r.ops,[])

    def test_no_fallback_if_cast_unavailable(self):
        path,s=self.file()
        with patch.object(net.Client,"configured",side_effect=DeviceOffline):
            with self.assertRaises(DeviceOffline):screen.connected_phone(s,"old",None)
            with self.assertRaises(DeviceOffline):live.execute(self.work,alias="unit1",config=path,snapshot={})

    def test_disconnect_and_stop_are_per_phone(self):
        p,_,r=handset()
        other,f,radio=handset(2,DY)
        p.control.stop.set()
        from phoneflow.device.commands import StopRequested
        with self.assertRaises(StopRequested):p.state()
        self.assertEqual(other.foreground()[0],DY)
        self.assertFalse(r.ops or radio.ops)

    def test_absent_hover_does_not_change_profile(self):
        p,f,r=handset()
        with patch.object(ble,"bound_link",return_value=nullcontext(r)),self.assertRaisesRegex(ble.LinkError,"wrong_hid_route"):
            wizard.prove(p,"unit1")
        self.assertTrue(all(op[0]=="relative" for op in r.ops))

    def test_second_board_admits_third_phone_only_once(self):
        self.file()
        self.file(2)
        profiles=wizard.catalog(self.work)
        third=config(3)[1]["ble_navigation"]
        third["board_sha256"]=LINK["board_sha256"]
        with self.assertRaisesRegex(ble.LinkError,"board_capacity"):wizard.check_room(profiles,"unit3",third)
        wizard.check_room(profiles,"unit3",{**third,"board_sha256":"a"*64})

    def test_guided_measurements_cannot_use_shell(self):
        p,f,r=handset(package=hid_calibration.PACKAGE)
        with patch.object(hid_calibration,"fit_corners",return_value=({"step":5},{})) as corners:
            hid_calibration.calibrate(p,adaptive=True,guided=True)
        corners.assert_called_once()

    def test_resuming_and_retained_accounts_have_separate_fences(self):
        first,s=self.file()
        second,t=self.file(2)
        x,y=live.binding(first,"unit1")[0],live.binding(second,"unit2")[0]
        with self.assertRaises(live.runtime.DeviceMismatch):
            live.execute(self.work,alias="unit1",config=first,expected_binding=y["_binding"])
        self.assertNotEqual(x["_lock_key"],y["_lock_key"])

    def test_conflicting_edit_is_preserved(self):
        path,s=self.file()
        data=path.read_bytes()
        path.write_bytes(data+b"\n# later\n")
        with self.assertRaisesRegex(ble.LinkError,"binding_changed"):
            wizard.commit(self.work,path,data,data+b"\n# first")
        self.assertTrue(path.read_bytes().endswith(b"# later\n"))


class Counterexamples(Offline):
    def test_stalled_page_cannot_click_hidden_icon_or_start_second_swipe(self):
        p,f,r=handset()
        p.hid.link["pointer"].update(travel_x=410,travel_y=902)
        desktop(f,3)
        with patch.object(ble,"bound_link",return_value=nullcontext(r)):
            with self.assertRaisesRegex(hid.HidUnavailable,"launcher_icon_unavailable"):
                p.hid.open_app(XHS,launcher_only=True)
        self.assertEqual([a[0] for a in r.ops],["drag"])

    def test_ime_switch_inside_chinese_text_never_sends_suffix_or_replays(self):
        p,f,r=handset()
        p.hid.target(XHS)
        original=r.write
        def switch(line):
            written=original(line)
            if r.ops:f.state["decoder"]=False
            return written
        r.write=switch
        with patch.object(ble,"bound_link",return_value=nullcontext(r)):
            with self.assertRaises(HidUncertain):p.text("手机拍月亮")
            f.state["decoder"]=True
            p.pause(0)
            with self.assertRaises(HidUncertain):p.text("手机拍月亮")
        self.assertEqual([a[0] for a in r.ops],["frame"])

    def test_changed_foreground_ime_and_private_views_never_trigger_edge_recovery(self):
        for change in (dict(activity=DY+".Other"),dict(ime_top=1100),dict(locked=True)):
            p,f,r=handset(package=DY)
            def pause(_):
                if r.ops:f.state.update(change)
            p.control.pause=pause
            with patch.object(ble,"bound_link",return_value=nullcontext(r)):
                with self.assertRaisesRegex(hid.HidUnavailable,"foreground_changed"):p.hid.open_app(XHS)
            self.assertEqual(r.ops,[["key","HOME"]])
        for activity in ("ChatActivity","Editor","Payment","Login"):
            p,f,r=handset(package=DY)
            f.state.update(activity=DY+"."+activity)
            with patch.object(ble,"bound_link",return_value=nullcontext(r)):
                with self.assertRaisesRegex(hid.HidUnavailable,"foreground_changed"):p.hid.open_app(XHS)
            self.assertEqual(r.ops,[["key","HOME"]])

    def test_hidden_subtrees_still_checked_and_visible_duplicates_remain_ambiguous(self):
        p,f,r=handset()
        for child in ('package="elsewhere"','package="local.home" password="true"'):
            desktop(f,extra=f'<node package="local.home" visible-to-user="false"><node {child}/></node>')
            with self.assertRaises(LayoutUnavailable):p.layout()
        extra='<node package="local.home" text="小红书" bounds="[10,10][90,90]" visible-to-user="true"/>'
        desktop(f,extra=extra)
        with patch.object(ble,"bound_link",return_value=nullcontext(r)):
            with self.assertRaises(LayoutUnavailable):p.hid.open_app(XHS,launcher_only=True)
        self.assertFalse(r.ops)

    def test_not_a_shell_or_address_proxy(self):
        c=net.Client("192.168.2.21","e"*64,"c"*64)
        for task in ("input tap 3 4","STATE\nLOCK","PNG foo/..","TREE a:b","KEY 123","BOARD xx"):
            with self.assertRaises(ValueError):c.read(task,Control())
        for addr in ("127.0.0.1","169.254.0.1","example.com","8.8.8.8","192.168.4.2:123","::1"):
            with self.assertRaises(ValueError):net.address(addr)
        p,_,_=handset()
        with self.assertRaisesRegex(hid.HidUnavailable,"cast_no_shell"):p.shell("anything")

    def test_substituted_peer_on_same_board_cannot_receive_motion(self):
        p,f,r=handset()
        r.tag="0"*24
        p.hid.target(XHS)
        with patch.object(ble,"bound_link",return_value=nullcontext(r)),self.assertRaises(hid.HidUnavailable):
            p.tap(201,301)
        self.assertFalse(r.ops)

    def test_no_substitute_cert_even_with_same_alias(self):
        _,s=config()
        f=Feed(s,XHS)
        f.pin="0"*64
        with self.assertRaises(DeviceOffline):cast.CastPhone(s,Control(),f)

    def test_cross_app_tree_and_password_denied(self):
        p,f,r=handset()
        for panel in (UI.format(DY),UI.format(XHS).replace('password="false"','password="true"'),
                      "<!DOCTYPE a>"+UI.format(XHS)):
            f.panel=panel.encode()
            with self.assertRaises(LayoutUnavailable):p.layout()

    def test_shared_mask_blocks_launcher_and_pixels(self):
        p,f,r=handset()
        f.state["mask"]=2
        with self.assertRaises(hid.HidUnavailable):p.launch(XHS)
        with self.assertRaises(hid.HidUnavailable):p.capture(XHS)
        self.assertNotIn("PNG "+XHS,f.calls)
        self.assertEqual(r.ops,[])

    def test_bad_screen_geometry_is_not_sent_to_model(self):
        p,f,r=handset()
        f.image=f.image[:16]+struct.pack(">II",1200,2800)+f.image[24:]
        with self.assertRaises(LayoutUnavailable):p.capture(XHS)

    def test_bad_or_missing_hid_never_makes_adb_eligible(self):
        path,s=self.file()
        for body in (path.read_text().replace('driver = "cast"','driver = "adb"'),
                     path.read_text().replace('peer =','broken ='),path.read_text().split("[ble_navigation]")[0]):
            path.write_text(body)
            with self.assertRaises(live.DeviceNotConfigured):live.binding(path,"unit1")
            self.assertFalse(templates.device_catalog([path])[0])

    def test_aborted_projection_not_reinterpreted_as_empty_keyboard(self):
        p,f,r=handset()
        f.state.pop("ime_top")
        with self.assertRaises(DeviceOffline):p.keyboard_visible()
        f.state["ime_top"]=0
        f.state["call"]=0
        with self.assertRaises(DeviceOffline):p.guard_call(force=True)

    def test_server_cannot_supply_an_app_as_keyguard(self):
        p,f,r=handset()
        f.state["locked"]=True
        f.lock["ids"]=["com.xingin.xhs:id/pinEntry"]
        self.assertFalse(hid_system.focused_lock(p))
        self.assertFalse(r.ops)

    def test_reordered_accounts_and_copied_cert_together_are_excluded(self):
        path,s=self.file()
        other,t=self.file(2)
        other.write_text(hid_setup._edit_section(other.read_text(),"device",{"cast_pin":s["device"]["cast_pin"]}))
        self.assertEqual(tomllib.loads(other.read_text())["device"]["serial"],t["device"]["serial"])
        ok,_,errors=templates.device_catalog([path,other])
        self.assertEqual((len(ok),len(errors)),(0,2))

    def test_only_the_phone_with_a_tampered_serial_is_quarantined(self):
        path,s=self.file()
        other,t=self.file(2)
        other.write_text(other.read_text().replace(t["device"]["cast_pin"],s["device"]["cast_pin"]))
        ok,_,errors=templates.device_catalog([path,other])
        self.assertEqual((list(ok),len(errors)),(["unit1"],1))

    def test_ambiguous_android_user_is_not_user_zero(self):
        p,f,r=handset()
        f.state["primary"]=False
        with self.assertRaisesRegex(hid.HidUnavailable,"cast_profile_ambiguous"):
            p.focused_component(XHS)
        self.assertFalse(r.ops)

    def test_copied_hid_peer_is_not_an_independent_phone(self):
        path,s=self.file()
        other,t=self.file(2)
        other.write_text(hid_setup._edit_section(other.read_text(),"ble_navigation",{"peer":s["ble_navigation"]["peer"]}))
        self.assertFalse(templates.device_catalog([path,other])[0])

    def test_synthetic_partial_frame_is_never_automatically_reissued(self):
        p,f,r=handset()
        p.hid.target(XHS)
        r.partial=True
        with patch.object(ble,"bound_link",return_value=nullcontext(r)):
            with self.assertRaises(HidUncertain):p.text("内容")
            with self.assertRaises(HidUncertain):p.text("内容")
        self.assertEqual(len(r.ops),1)

    def test_fingerprint_checked_before_writing_and_oversize_rejected(self):
        key="d"*64
        stream=Mock()
        stream.getpeercert.return_value=b"fixture"
        wrapper=Mock()
        wrapper.wrap_socket.return_value=nullcontext(stream)
        with patch.object(net.socket,"create_connection",return_value=nullcontext(Mock())), \
                patch.object(net.ssl,"SSLContext",return_value=wrapper):
            with self.assertRaises(DeviceOffline):net.pair("10.8.0.1","1"*16,"00000000",Control())
            stream.sendall.assert_not_called()
            stream.recv.return_value=struct.pack(">I",5_000_000)
            c=net.Client("10.8.0.1",sha256(b"fixture").hexdigest(),key)
            with self.assertRaises(DeviceOffline):c.metadata("STATE",Control())
            self.assertEqual(stream.recv.call_count,1)

    def test_loopback_tls_pair_and_identity_pin(self):
        import shutil
        executable=shutil.which("openssl") or "C:/Program Files/Git/usr/bin/openssl.exe"
        if not Path(executable).is_file():self.skipTest("requires local openssl")
        key=self.work/"key.pem"
        pem=self.work/"cert.pem"
        subprocess.run([executable,"req","-x509","-newkey","ec","-pkeyopt","ec_paramgen_curve:P-256",
                        "-nodes","-subj","/CN=fixture","-keyout",str(key),"-out",str(pem),"-days","1"],
                       check=True,timeout=10,capture_output=True)
        server=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        server.load_cert_chain(pem,key)
        pin=sha256(ssl.PEM_cert_to_DER_cert(pem.read_text())).hexdigest()
        with socket.socket() as listener:
            listener.bind(("127.0.0.1",0))
            listener.listen(2)
            listener.settimeout(4)
            local=listener.getsockname()
            def serve():
                token=None
                for _ in range(2):
                    raw,_=listener.accept()
                    with server.wrap_socket(raw,server_side=True) as tls:
                        tls.settimeout(4)
                        line=tls.recv(200).strip().split()
                        if token is None:
                            self.assertEqual(line[:2],[b"PAIR",b"00000000"])
                            token=line[2]
                            result=b"OK"
                        else:
                            self.assertEqual(line,[token,b"STATE"])
                            result=b'{"awake":true}'
                        tls.sendall(struct.pack(">I",len(result))+result)
            dial=socket.create_connection
            with ThreadPoolExecutor(1) as pool,patch.object(net.socket,"create_connection",side_effect=lambda addr,timeout:dial(local,timeout)),patch.object(net,"vault"):
                future=pool.submit(serve)
                remote,token=net.pair("10.2.3.4",pin[:16],"00000000",Control())
                self.assertEqual(remote,pin)
                self.assertTrue(net.Client("10.2.3.4",remote,token).metadata("STATE",Control())["awake"])
                future.result(6)
