"""M53 host and M52 integration. Only synthetic phones, USB and scene data."""
import contextlib
from hashlib import sha256
import json
from pathlib import Path
import struct
import tempfile
from threading import Event
import time
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch
from xml.etree import ElementTree as ET

from phoneflow import live
from phoneflow import runtime
from phoneflow.runner import Runner, Action
from phoneflow.console.access import Access, AccessError
from phoneflow.device import human_priority
from phoneflow.assistant import mobile_agent
from phoneflow.__main__ import parse_args
from phoneflow.assistant import ble_navigation as nav
from phoneflow.assistant.orchestrator import Invalid
from phoneflow.device import ble_navigation as ble, hid_control as hid, hid_progress as progress
from phoneflow.device import hid_vision as vision
from phoneflow.device.android import Android, LayoutUnavailable
from phoneflow.device.commands import Control, DeviceOffline, HidUncertain, PhoneOwnerActive
from phoneflow.device.hid_profile import Operation, Display, encode_text, binding_scope, validate_binding
from phoneflow.device.text_input import prepare_text, DraftInUse
from phoneflow.adapters import hid_navigation as native

XHS = "com.xingin.xhs"
DY = "com.ss.android.ugc.aweme"
STATE = dict(v=3, type="nav", board="060504030201", boot=31, window=17, ttl=20000,
             link=2, paired=1, adv=0, mouse=1, keys=1, mw=1, kw=1, count=0, ticket=11,
             resume=0, held=0, bonds=1, conn=1, auth=1, mode=9, err=0, dc=0, restore=0, cached=0,
             consumer=1)
LINK = dict(port="COM19", board_sha256=ble.fingerprint(STATE),
            phone_sha256=sha256(b"phone-fixture").hexdigest())
NODE = b"""    8: PhoneFlow Bench Pointer
      Path: /dev/input/event21
      UniqueId: 01:02:03:04:05:07
      Identifier: bus=0x0005
"""
UI = """<hierarchy><node package="{0}" bounds="[0,0][1080,2400]">
 <node package="{0}" text="搜索" bounds="[950,45][1030,165]" enabled="true" />
 <node package="{0}" text="评论" bounds="[950,1240][1030,1320]" enabled="true" />
 <node package="{0}" text="" resource-id="{0}:id/search_box" focused="true" password="false"
       enabled="true" class="android.widget.EditText" bounds="[50,50][820,150]" />
 </node></hierarchy>"""


class Radio:
    def __init__(self):
        self.s = STATE.copy()
        self.buffer = bytearray()
        self.lines = []
        self.ops = []
        self.stall = self.lost = self.partial = False

    def emit(self, obj):
        self.buffer.extend(json.dumps(obj).encode()+b"\n")

    def write(self, line):
        command = line.decode("ascii").strip()
        self.lines.append(command)
        fields = command.split()
        if fields[:2] == ["nav","status"]:
            self.emit(self.s | {"query":int(fields[2])})
        elif fields[:2] in (["nav","act"],["nav","do"]):
            b, w, t, seq = map(int, fields[2:6])
            assert (b,w,t,seq) == (self.s["boot"], self.s["window"], self.s["ticket"], self.s["count"]+1)
            self.s["count"] = seq
            self.ops.append(fields[6:])
            self.answer = dict(type="result", boot=b, window=w, seq=seq, op=fields[6], accepted=int(not self.partial))
            if not self.stall:
                self.emit(self.answer)
        elif fields[:2] == ["nav","receipt"]:
            if not self.lost:
                self.emit(self.answer)
        elif command != "!":
            raise AssertionError(command)
        return len(line)

    @property
    def in_waiting(self):
        return min(36,len(self.buffer))

    def read(self,n):
        result = self.buffer[:n]
        del self.buffer[:n]
        return result


class Observer:
    def __init__(self):
        self.calls = []
        self.serial = b"phone-fixture"
        self.package = XHS
        self.editor = UI
        self.ime = hid.IME
        self.size = "1080x2400"

    def run(self, args, control, *, stdin=None):
        assert stdin is None
        self.calls.append(args)
        cmd=args[-1]
        if "mCurrentFocus=" in cmd or cmd=="dumpsys window":
            data=f"mCurrentFocus=Window{{a u0 {self.package}/.Home}}".encode()
        elif cmd=="getprop ro.serialno": data=self.serial
        elif cmd=="dumpsys input": data=NODE
        elif cmd=="wm size": data=("Physical size: "+self.size).encode()
        elif "SurfaceOrientation" in cmd: data=b"SurfaceOrientation: 0"
        elif cmd.startswith("uiautomator dump"): data=self.editor.format(self.package).encode()
        elif "android.intent.category.HOME" in cmd: data=b"org.fixture.home/.Home"
        elif cmd.startswith("cmd package resolve-activity"): data=(self.package+"/.Home").encode()
        elif cmd.startswith("am start -W -a android.intent.action.MAIN"): data=b""
        elif cmd=="settings get secure default_input_method": data=self.ime.encode()
        else: raise AssertionError(args)
        return SimpleNamespace(output=data)


def bound_phone(**link):
    p=Android(Observer(),Control(),guard_calls=False)
    p.owner_state=Mock()
    p.pause=Mock()
    return hid.attach(p,{"ble_navigation": LINK | link})


class Controls(TestCase):
    def setUp(self):
        self.radio=Radio()
        self.p=bound_phone()
        self.p.hid.target(XHS)
        wire=patch.object(ble,"serial_link",side_effect=lambda port:contextlib.nullcontext(self.radio))
        wire.start()
        self.addCleanup(wire.stop)

    def test_split_point_does_not_reserve_click_or_dispatch_on_scope_change(self):
        self.radio.s.update(ext=1,bonds=2)
        op=Display(1080,2400,540,1200,2).gesture("tap",600,1800)
        started=Mock()
        cursor=Mock()
        token=progress.ACTIVE.set(cursor)
        try:
            with self.assertRaisesRegex(hid.HidUnavailable,"foreground_changed"):
                self.p.hid._send_batch((op,),Mock(side_effect=[True,False]),on_start=started)
            self.assertEqual([a[0] for a in self.radio.ops],["point"])
            cursor.reserve.assert_not_called()
            started.assert_not_called()
            self.p.hid._send_batch((op,),Mock(return_value=True),on_start=started)
            self.assertEqual([a[0] for a in self.radio.ops],["point","point","tap"])
            cursor.reserve.assert_called_once_with("tap")
            started.assert_called_once()
        finally:
            progress.ACTIVE.reset(token)

    def test_unextended_firmware_never_attempts_a_fine_click(self):
        op=Display(1080,2400,540,1200,2).gesture("tap",600,1800)
        with self.assertRaises(hid.HidUnavailable):
            self.p.hid.run((op,))
        self.assertFalse(self.radio.ops)

    def test_orientation_old_and_android15_physical_screen(self):
        self.assertEqual(hid.display_angle(b" SurfaceOrientation: 2"),2)
        viewport=b" Viewport INTERNAL: displayId=0, port=147, orientation=1, logicalFrame=[0,0,2400,1080]"
        self.assertEqual(hid.display_angle(viewport),1)
        with patch.object(self.p,"shell",side_effect=[b"Physical size: 1080x2400",viewport]):
            d=self.p.hid.display()
            self.assertEqual((d.width,d.height),(2400,1080))
        for unknown in (b"",b"orientation=0",viewport.replace(b"=0,",b"=10,"),
                        viewport.replace(b"INTERNAL",b"EXTERNAL"),viewport.replace(b"=1,",b"=19,")):
            with self.assertRaises(hid.HidUnavailable):hid.display_angle(unknown)
        with self.assertRaises(hid.HidUnavailable):
            self.p.shell("sh","-c",hid.ORIENTATION_QUERY+"; input tap 1 1")

    def test_desktop_icon_is_clicked_physically_without_adb_launch(self):
        p=self.p
        p.transport.package="org.fixture.home"
        p.transport.editor=UI.replace("搜索","小红书")
        p.launch(XHS)
        self.assertEqual(self.radio.ops,[["tap","990,105,0,0,0,40,4798"]])
        self.assertFalse(any("am start" in row[-1] for row in p.transport.calls))
        p.transport.editor=p.transport.editor.replace("评论","小红书")
        with self.assertRaises(vision.Ambiguous):p.launch(XHS)
        p.transport.package="org.fixture.other"
        with self.assertRaises(hid.HidUnavailable):p.launch(XHS)
        self.assertEqual(len(self.radio.ops),1)

    def test_diagnostic_launch_is_explicit_and_scoped(self):
        nav.launch(self.p,XHS)
        self.assertEqual(len(self.p.transport.calls),2)
        self.assertTrue(self.p.transport.calls[1][-1].endswith("-n "+XHS+"/.Home"))
        self.assertFalse(self.radio.lines)
        with self.assertRaises(hid.HidUnavailable):
            self.p.shell("sh","-c","dumpsys input | grep -m1 'SurfaceOrientation:'; input tap 10 20")
        with self.assertRaises(hid.HidUnavailable):
            self.p.shell("am","start","-W","-a","android.intent.action.MAIN","-c",
                         "android.intent.category.LAUNCHER","-n",XHS+"/.Home","-d","app://external")
        with self.assertRaises(hid.HidUnavailable):
            self.p.shell("am","start","-W","-a","android.intent.action.MAIN","-c",
                         "android.intent.category.LAUNCHER","-n",XHS+"/.Home")
        self.assertEqual(len(self.p.transport.calls),2)

    def test_inactive_mirror_allowed_but_secondary_foreground_yields(self):
        raw=(b"mTopFocusedDisplayId=0\nDisplay: mDisplayId=0\nmCurrentFocus=Window{a u0 "
             + XHS.encode() + b"/.Home}\nDisplay: mDisplayId=2\nmCurrentFocus=null\n")
        with patch.object(self.p,"shell",return_value=raw):
            human_priority.foreground_guard(self.p,self.p.owner_state,XHS)
        self.p.owner_state.pause_foreground.assert_not_called()
        with patch.object(self.p,"shell",return_value=raw.replace(b"null",b"Window{a u0 other/.Home}")):
            with self.assertRaises(PhoneOwnerActive):
                human_priority.foreground_guard(self.p,self.p.owner_state,XHS)

    def test_stale_refusal_or_wrong_session_cannot_release_reservation(self):
        self.radio.emit({"type":"refused"})
        self.radio.emit({"type":"refused","boot":31,"window":18,"seq":1})
        self.radio.emit({"type":"refused","boot":31,"window":17,"seq":True})
        self.radio.emit({"type":"result","boot":31,"window":17,"seq":9,"op":"wheel","accepted":1})
        self.p.hid.run((Operation("wheel","1"),))
        self.assertEqual(self.radio.ops,[["wheel","1"]])

    def test_runner_retains_unknown_but_allows_independent_next_step(self):
        p=self.p
        runner=Runner(Mock(),"case",Path("unused"),{}, {},p.control,Mock(),recover_screen=Mock())
        self.radio.partial=True
        first={"id":"one","action":"browse"}
        action=Action(lambda ctx:p.tap(150,190),device=True)
        runner.perform(first,action,{})
        self.assertEqual(runner.results["one","-"].status,"unknown")
        runner.perform(first,action,{})
        self.radio.partial=False
        runner.perform({"id":"two","action":"read"},Action(lambda ctx:p.key("TAB"),device=True),{})
        self.assertEqual(runner.results["two","-"].status,"completed")
        self.assertEqual([op[0] for op in self.radio.ops],["tap","key"])
        runner.recover_screen.assert_not_called()

    def test_publish_claim_remains_unknown_after_partial_hid_dispatch(self):
        store=Mock()
        store.dispatched.return_value=False
        store.claim.return_value=True
        permit=Mock(action="fixture.send",reply=False,request_id="fixture",args={})
        runner=Runner(store,"case",Path("unused"),{}, {},self.p.control,Mock(),
                      permit=permit,recover_screen=Mock())
        self.radio.partial=True
        step={"id":"send","action":"fixture.send"}
        action=Action(lambda ctx:lambda:self.p.tap(100,100),device=True,publish=True)
        runner.perform(step,action,{})
        runner.perform(step,action,{})
        self.assertEqual(runner.results["send","-"].status,"unknown")
        store.claim.assert_called_once()
        runner.recover_screen.assert_not_called()
        self.assertEqual(len(self.radio.ops),1)

    def test_existing_android_actions_take_hid_path(self):
        p=self.p
        p.tap(100,250)
        p.swipe(340,1900,340,840,500)
        p.swipe(50,80,50,80,650)
        p.hid.pointer("double",100,300)
        p.hid.pointer("point",10,15)
        p.key("BACK")
        p.key("MOVE_END")
        p.hid.run([Operation("relative","-15,15"),Operation("wheel","-4")])
        prepare_text(p,XHS,"hello %s")()
        self.assertEqual([op[0] for op in self.radio.ops],
                         ["tap","drag","hold","double","point","key","key","relative","wheel","type"])
        self.assertEqual(self.radio.ops[1][1].split(",")[:5],["340","1900","0","-1060","500"])
        self.assertEqual(p.control.metrics["hid_actions"],10)
        self.assertFalse(any("input tap" in row[-1] for row in p.transport.calls))
        self.assertNotIn("hello",repr(self.radio.lines))

    def test_existing_adapters_search_via_mouse_and_keyboard_for_both_platforms(self):
        for app, package in (("douyin",DY),("xhs",XHS)):
            p=bound_phone()
            p.transport.package=package
            adapter=live.Douyin if app=="douyin" else live.Xiaohongshu
            adapter(p,{}).open_search("test")
            self.assertEqual([o[0] for o in self.radio.ops[-3:]],["tap","type","key"])
            self.assertEqual(self.radio.ops[-1][1],"ENTER")
            self.assertTrue(self.radio.ops[-3][1].startswith("990,105,"))
            self.assertFalse(any("VIEW" in row[-1] or "keyword" in row[-1] for row in p.transport.calls))

    def test_different_calibrations_are_not_shared(self):
        first=bound_phone(pointer=dict(width=1080,height=2400,travel_x=540,travel_y=1200))
        other=bound_phone(pointer=dict(width=720,height=1600,travel_x=1438,travel_y=3198))
        other.transport.size="720x1600"
        self.assertEqual(first.hid.display().travel(1079,2399),(540,1200))
        self.assertEqual(other.hid.display().travel(719,1599),(1438,3198))
        self.assertNotEqual(first.hid.display(),other.hid.display())
        with self.assertRaises(hid.HidUnavailable):
            bound_phone(pointer=dict(width=800,height=600)).hid.display()
        self.assertEqual(binding_scope({}),{})
        self.assertNotEqual(binding_scope({"ble_navigation": LINK}),
                            binding_scope({"ble_navigation": LINK | {"port":"COM29"}}))

    def test_no_adb_injection_or_editor_fallback(self):
        for args in [("input","tap",1,2),("sh","-c","input tap 1 2; input tap 1 2"),
                     ("input","keyevent","KEYCODE_ENTER"),("am","force-stop",XHS)]:
            with self.assertRaises(hid.HidUnavailable):
                self.p.shell(*args)
        with self.assertRaises(hid.HidUnavailable):
            self.p.start("-a","android.intent.action.VIEW","-d","app://untrusted")
        with self.assertRaises(hid.HidUnavailable):
            self.p.write_editor(b"dummy")
        with self.assertRaises(hid.HidUnavailable):
            prepare_text(self.p,XHS,"中文")()
        self.assertFalse(self.p.transport.calls)
        self.assertFalse(self.radio.lines)

    def test_v1_v2_or_foreign_identity_never_send(self):
        for n in (1,2):
            with patch.object(ble,"status",return_value=STATE | {"v":n}):
                with self.assertRaises(hid.HidUnavailable):
                    self.p.tap(0,0)
        self.p.transport.serial=b"other"
        with self.assertRaises(hid.HidUnavailable):
            self.p.tap(0,0)
        self.p.transport.serial=b"phone-fixture"
        self.radio.s["board"]="010203040506"
        with self.assertRaises(hid.HidUnavailable):
            self.p.tap(0,0)
        self.assertFalse(self.radio.ops)

    def test_caller_cannot_ignore_owner_foreground_or_physical_stop(self):
        self.p.transport.package=DY
        with self.assertRaises(hid.HidUnavailable):
            self.p.key("TAB")
        self.p.transport.package=XHS
        self.p.owner_state.guard.side_effect=PhoneOwnerActive
        with self.assertRaises(PhoneOwnerActive):
            self.p.key("TAB")
        self.p.owner_state.guard.side_effect=None
        self.radio.s["held"]=1
        with self.assertRaises(hid.HidUnavailable):
            self.p.key("TAB")
        self.assertFalse(self.radio.ops)

    def test_receipt_lookup_only_on_stall_no_duplicate_click(self):
        self.radio.stall=True
        self.p.tap(1,2)
        self.assertEqual(self.radio.lines[-1],"nav receipt 31 17 1")
        self.assertEqual(len(self.radio.ops),1)

    def test_unknown_latches_phone_without_ack_inference_or_retry(self):
        self.radio.partial=True
        with self.assertRaises(HidUncertain):
            self.p.tap(50,100)
        with self.assertRaises(HidUncertain):
            self.p.tap(50,100)
        self.assertEqual(len(self.radio.ops),1)

    def test_interruption_after_issue_writes_only_stop(self):
        state=self.radio.s.copy()
        with self.assertRaises(ble.Uncertain):
            ble.gesture(self.radio,state,Operation("wheel","2"),LINK["board_sha256"],
                        ble.session(state,LINK["board_sha256"]),Mock(side_effect=[None,PhoneOwnerActive()]))
        self.assertEqual(self.radio.lines[-1],"!")
        self.assertEqual(len(self.radio.ops),1)

    def test_optional_physical_input_requires_selected_ime_and_empty_editor(self):
        p=bound_phone(keyboard="phoneflow")
        p.transport.ime="unrelated"
        write=prepare_text(p,XHS,"中文键盘测试🌎")
        with self.assertRaises(hid.HidUnavailable):write()
        p.transport.ime=hid.IME
        p.transport.editor=UI.replace('text=""','text="old draft"')
        with self.assertRaises(DraftInUse):write()
        self.assertFalse(self.radio.ops)
        p.transport.editor=UI
        write()
        self.assertEqual([op[0] for op in self.radio.ops],["frame","frame"])
        encoded=b"".join(bytes.fromhex(op[1][1:]) for op in self.radio.ops)
        self.assertEqual(encoded[2:].decode(),"中文键盘测试🌎")
        self.assertNotIn("中文",repr(p.transport.calls))


class Vision(TestCase):
    display=Display(1080,2400,1079,2399)
    spec=native.TARGETS["xhs"]["search"]

    def test_wrong_package_disabled_or_sensitive_node_cannot_be_recovered_by_ocr(self):
        for tree in (UI.format(DY),UI.format(XHS).replace('enabled="true"','enabled="false"'),
                     UI.format(XHS).replace('text="搜索"','text="搜索" password="true"')):
            phone=Mock()
            with self.assertRaises(LayoutUnavailable):
                vision.locate(phone,XHS,self.display,self.spec,tree=ET.fromstring(tree))
            phone.capture.assert_not_called()

    def test_native_tree_needs_no_screenshot(self):
        phone=Mock()
        phone.layout.return_value=ET.fromstring(UI.format(XHS))
        hit=vision.locate(phone,XHS,self.display,self.spec)
        self.assertEqual((hit.x,hit.y,hit.source),(990,105,"ui"))
        phone.capture.assert_not_called()

    def test_duplicate_result_will_not_pick_first_or_try_ocr(self):
        tree=ET.fromstring(UI.format(XHS))
        ET.SubElement(tree,"node",package=XHS,text="搜索",bounds="[600,40][740,120]")
        phone=Mock()
        with self.assertRaises(vision.Ambiguous):
            vision.locate(phone,XHS,self.display,self.spec,tree=tree)
        phone.capture.assert_not_called()

    def test_ocr_confined_to_selected_region_and_image_shape(self):
        p=Mock()
        p.control.remaining.return_value=5
        p.layout.side_effect=LayoutUnavailable
        p.capture.return_value=b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR"+struct.pack(">II",540,1200)
        reader=Mock(return_value=[("搜 索",(500,55)), ("搜索",(480,800)), ("发送",(500,15))])
        hit=vision.locate(p,XHS,self.display,self.spec,reader=reader)
        self.assertEqual(hit.summary(),{"target":"search","source":"ocr","point":[1000,110]})
        self.assertEqual(reader.call_count,1)
        p.capture.return_value=p.capture.return_value[:16]+struct.pack(">II",1200,540)
        with self.assertRaises(LayoutUnavailable):
            vision.locate(p,XHS,self.display,self.spec,reader=reader)

    def test_image_crop_scales_on_different_aspects(self):
        self.assertEqual(vision.point_from_image(self.display,(300,500),(150,250),(140,500,740,1500)),(440,1000))
        for point in [(-1,15),(50,500),(300,50),(True,1)]:
            with self.assertRaises(LayoutUnavailable):
                vision.point_from_image(self.display,(300,500),point)
        self.assertIsNone(vision.from_tree(ET.fromstring(UI.format(DY)),XHS,self.display,self.spec))

    def test_host_and_firmware_ranges_are_bounded(self):
        for op,payload in [("type","1b"),("raw","1"),("wheel","-13"),("key","POWER"),
                            ("key","TAB\nnav stop"),("relative","2049,0"),
                            ("tap","1,1,0,0,0,0,1200"),("hold","0,0,0,0,2000,40,500"),
                            ("drag","40,10,-50,10,300,40,800"),("frame","410")]:
            with self.subTest(op=op), self.assertRaises(ble.LinkError):
                Operation(op,payload)
        for x,y in [(1080,25),(-.5,550),(0,2400),(float("nan"),1),(True,0)]:
            with self.assertRaises(ble.LinkError):self.display.gesture("tap",x,y)
        for link in (LINK | {"port":"COM0"},LINK | {"pointer":{"width":1080}},
                     LINK | {"keyboard":"auto"}, LINK | {"phone_sha256":"bad"}):
            with self.assertRaises(ble.LinkError):validate_binding(link)
        self.assertNotIn("74657374",repr(encode_text("test","us")))


class Bridge(TestCase):
    def setUp(self):
        self.radio=Radio()
        self.phone=bound_phone()
        self.phone.hid.target(XHS)
        self.folder=tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.root=Path(self.folder.name)
        self.access=SimpleNamespace(identities={"demo":{"revision":"1"}},profiles={"demo":{"xhs":"a"}},
                                    reply_profiles={"demo":"persona1"})
        self.access.target=lambda *a,**kw:contextlib.nullcontext((self.phone,{}))
        for obj,name,value in ((ble,"serial_link",lambda port:contextlib.nullcontext(self.radio)),
                               (nav,"route",lambda work,alias:(self.access,LINK)),
                               (nav.screen,"prepare",lambda p:SimpleNamespace(status="ready"))):
            edit=patch.object(obj,name,value)
            edit.start()
            self.addCleanup(edit.stop)

    def cli(self,*motions):
        args=parse_args(["ble-navigate","--device","demo","--app","xhs","--configured",
                         "--work-dir",str(self.root),*motions])
        return nav.command(args)

    def test_command_rejects_new_board_even_between_planning_and_dispatch(self):
        self.phone.hid.link["port"]="COM27"
        for action in ("move","search"):
            self.assertEqual(self.cli(action)["reason"],"wrong_board")
        self.assertFalse(self.radio.lines)

    def test_access_preserves_uncertain_classification(self):
        access=Access({"demo":("unused",)})
        settings={"_binding":{},"_lock_key":"fixture","device":{}}
        with patch.object(live,"binding",return_value=(settings,"demo",None)), \
             patch.object(nav.screen,"connected_phone",return_value=self.phone):
            for exc,status in [(HidUncertain,"hid_unknown"),(hid.HidUnavailable,"hid_unavailable")]:
                with self.assertRaises(AccessError) as caught:
                    with access.target("demo"):raise exc
                self.assertEqual(caught.exception.status,status)

    def test_agent_and_native_resume_reject_removed_hid_binding(self):
        settings={"_binding":{"stable":True,"device_id":"fixture"},"device":{},
                  "_lock_key":"fixture","ble_navigation":LINK}
        contact=SimpleNamespace(enabled=True,held=False,account="a",contact="b",name="c",epoch=1,test=True)
        with patch.object(live,"binding",return_value=(settings,"demo",None)), \
             patch.object(mobile_agent.social,"contacts",return_value=[contact]), \
             patch.object(mobile_agent.reply_context,"resolve",return_value="persona"):
            spec,_=mobile_agent.make_spec(self.root,"unused","demo",["xhs"])
            saved=binding_scope(settings)
            self.assertEqual(mobile_agent.unchanged(self.root,spec)["hid_profile"],saved["hid_profile"])
            del settings["ble_navigation"]
            with self.assertRaises(mobile_agent.ScopeChanged):mobile_agent.unchanged(self.root,spec)
            with patch.object(Android,"adb",return_value=self.phone), \
                 patch.object(runtime,"execute",side_effect=lambda *a,**kw:kw["build_actions"](saved)), \
                 patch("phoneflow.adapters.wechat_inbox.identity",return_value="fixture"), \
                 self.assertRaises(runtime.DeviceMismatch):
                live.execute(self.root,alias="demo",config="unused",run_id="old")
        self.assertFalse(self.radio.lines)

    def test_m52_can_look_then_open_without_raw_coordinates_or_private_text(self):
        def decide(request,deadline):
            tools=[i["id"] for i in request["available_tools"]]
            self.assertEqual(tools,["ble.locate","ble.open"])
            if request["last_result"]:
                result=request["last_result"][0]
                self.assertEqual(result["location"]["target"],"search")
                self.assertNotIn("评论",repr(result))
            tool=tools[int(bool(request["last_result"]))]
            return {k:request[k] for k in ("task_id","task_epoch","decision_id")} | {
                "kind":"call","actions":[{"id":"select","tool":tool,"args":{"target":"search"}}]}
        result=nav.drive(self.root,"demo","xhs",Mock(complete=decide),goal="open search",targets=("search",))
        self.assertEqual(result["status"],"navigated")
        self.assertEqual(result["model_calls"],2)
        self.assertEqual(self.radio.ops,[["tap","990,105,0,0,0,40,4798"]])

    def test_call_before_click_resolves_same_target_again_without_reusing_old_point(self):
        stop=Mock()
        stop.is_set.return_value=stop.wait.return_value=False
        run=self.phone.hid.run
        points=[]
        def interrupted(ops,**kw):
            points.append(ops[0].payload)
            if len(points)==1:
                self.phone.transport.editor=UI.replace("[950,45][1030,165]","[830,40][930,140]")
                raise AccessError("call","incoming")
            return run(ops,**kw)
        with patch.object(self.phone.hid,"run",side_effect=interrupted):
            result=nav.drive(self.root,"demo","xhs",nav.SelectedPlan(["search"]),
                             goal="search",targets=("search",),stop=stop)
        self.assertEqual(result["status"],"navigated")
        self.assertEqual(result["results"][0]["recoveries"],1)
        self.assertEqual([v.split(",")[:2] for v in points],[["990","105"],["880","90"]])
        self.assertEqual(self.radio.ops,[["tap",points[-1]]])
        stop.wait.assert_called_once()

    def test_visual_failure_does_not_repeat_a_possible_click_or_lose_warning(self):
        self.radio.partial=True
        first=self.cli("search")
        self.assertTrue(first["uncertain"])
        self.radio.partial=False
        resumed=self.cli("--resume")
        self.assertEqual(resumed["previous_unknown_not_replayed"],"search")
        self.assertEqual(resumed["unissued"],[])
        self.assertEqual(len(self.radio.ops),1)

    def test_mixed_plan_preserves_order_and_releases_device_between_tools(self):
        opened=[]
        @contextlib.contextmanager
        def target(*args,**kwargs):
            self.assertFalse(opened and opened[-1]=="acquire")
            opened.append("acquire")
            try:yield bound_phone(),{}
            finally:opened.append("release")
        self.access.target=target
        result=self.cli("move","tab","scroll","down","page","search","scroll","comments")
        self.assertEqual(result["status"],"completed")
        self.assertEqual([b["tool"] for b in result["batches"]],
                         ["ble.browse","ble.browse","ble.open","ble.browse","ble.open"])
        self.assertEqual(opened,["acquire","release"]*5)
        self.assertEqual([op[0] for op in self.radio.ops],["move","tab","scroll","down","page",
                                                           "tap","scroll","tap"])
        self.assertEqual(self.cli("--resume")["reason"],"no_unissued_actions")

    def test_no_browse_privilege_implicit_in_visual_grant(self):
        with self.assertRaises(Invalid):
            nav.drive(self.root,"demo","xhs",nav.SelectedBatch(["tab"]),goal="look",targets=("search",))
        self.assertFalse(self.radio.lines)

    def test_ambiguous_control_is_not_a_transient_lock_or_outage(self):
        self.phone.transport.editor=UI.replace("评论","搜索").replace("[950,1240][1030,1320]",
                                                                 "[700,10][850,135]")
        result=self.cli("search")
        self.assertEqual(result["reason"],"ambiguous_target")
        self.assertEqual(result["unissued"],["search"])
        self.assertFalse(self.radio.lines)

    def test_model_cannot_supply_click_coordinates_or_enlarge_scope(self):
        def invoke(params):
            def complete(r,d):
                return {k:r[k] for k in ("task_id","task_epoch","decision_id")} | {
                    "kind":"call","actions":[{"id":"select","tool":"ble.open","args":params}]}
            return nav.drive(self.root,"demo","xhs",Mock(complete=complete),goal="search",targets=("search",))
        with self.assertRaises(Invalid):
            invoke({"target":"search","x":110,"y":220})
        self.assertNotEqual(invoke({"target":"comments"})["status"],"navigated")
        with self.assertRaises(ble.LinkError):
            nav.drive(self.root,"demo","xhs",Mock(),goal="send",targets=("send",))
        self.assertFalse(self.radio.lines)

    def test_cli_real_commander_visual_and_long_sequence_v3(self):
        self.assertEqual(self.cli("search")["status"],"completed")
        result=self.cli(*(["move","tab","scroll","down"]*7))
        self.assertEqual(result["status"],"completed")
        self.assertEqual(result["actions"][-1]["sequence"],29)
        self.assertEqual(len(self.radio.ops),29)
        self.assertEqual(self.cli("--resume")["reason"],"no_unissued_actions")

    def test_physical_stop_preserves_unissued_plan_account_switch_denied(self):
        self.radio.s["held"]=1
        self.assertEqual(self.cli("move","tab")["reason"],"physical_stop")
        self.radio.s["held"]=0
        self.access.profiles["demo"]["xhs"]="b"
        self.assertEqual(self.cli("--resume")["reason"],"no_matching_plan")
        self.access.profiles["demo"]["xhs"]="a"
        self.assertEqual(self.cli("--resume")["status"],"completed")
        self.assertEqual(self.radio.ops,[["move"],["tab"]])

    def test_lost_receipt_skips_only_the_uncertain_action(self):
        self.radio.partial=True
        result=self.cli("scroll","page","tab")
        self.assertTrue(result["uncertain"])
        self.radio.partial=False
        resumed=self.cli("--resume")
        self.assertEqual(resumed["previous_unknown_not_replayed"],"scroll")
        self.assertEqual(self.radio.ops,[["scroll"],["page"],["tab"]])

    def test_cursor_survives_process_exit_and_rejects_competing_owner(self):
        with progress.journal(self.root,"demo","douyin",LINK,["move","tab","scroll"]) as cursor:
            cursor.reserve("move")
            cursor.finish()
            cursor.reserve("tab")
            with self.assertRaises(progress.ProgressError):
                with progress.journal(self.root,"demo","douyin",LINK,["page"]):pass
        with progress.journal(self.root,"demo","douyin",LINK,[],resume=True) as cursor:
            self.assertEqual(cursor.interrupted,"tab")
            self.assertEqual(cursor.motions,["scroll"])
            cursor.reserve("scroll")
            cursor.finish(refused=True)
        with progress.journal(self.root,"demo","douyin",LINK,[],resume=True) as cursor:
            self.assertEqual(cursor.motions,["scroll"])
            self.assertIsNone(cursor.interrupted)
