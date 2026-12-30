"""M63 uses simulated transports and synthetic UI. No board or ADB access."""
import hashlib
from pathlib import Path
import tempfile
import tomllib
from types import SimpleNamespace as NS
from unittest import TestCase
from unittest.mock import Mock,patch
from xml.etree import ElementTree as ET

from phoneflow import live
from phoneflow.__main__ import parse_args
from phoneflow.assistant import hid_onboarding as onboarding,hid_setup,visual_interruptions as vision
from phoneflow.adapters import hid_navigation as navigation
from phoneflow.device import hid_control as hid,hid_calibration as cal,hid_discovery as discover
from phoneflow.device import ble_navigation as ble,human_priority as owner
from phoneflow.device.hid_profile import Display,Operation,CORNER_RATES
from phoneflow.device.commands import Control,DeviceOffline
from phoneflow.device.android import LayoutUnavailable,SerialBoundTcp
from test_m53_hid import Radio,bound_phone,STATE,LINK,XHS

SERIAL="Phone0123"
DATA=b"adb-Phone0123-AbC9 (2)._adb-tls-connect._tcp device model:Android15 transport_id:14\n"
SVC=b"adb-Phone0123-AbC9 (2)\t_adb-tls-connect._tcp\t192.168.1.101:37001\n"
HASH=hashlib.sha256(SERIAL.encode()).hexdigest()
REF=Display(1216,2688,594,1316,2)


def receiver(display,point):
    x,y=display.travel(*point)
    return round(x*1215/594),round(y*2687/1316)


class Product(TestCase):
    def test_existing_task_hands_missing_entry_to_ai_and_resumes_only_original(self):
        from phoneflow.assistant.screen_recovery import ScreenRecovery
        from tests.test_m53_integration import call
        phone=bound_phone()
        provider=Mock()
        phone.hid.target(XHS)
        frame=vision.Frame(("scope",),"data:image/jpeg;base64,/9j/AA==",
                           size=(1080,2400),words=(("搜索",(95,180)),))
        def complete(req,until):
            self.assertIn("ui.relocate",[t["id"] for t in req["available_tools"]])
            self.assertEqual(req["last_result"][0]["image"],frame.image)
            return call(req,"ui.relocate")
        provider.complete.side_effect=complete
        recovery=ScreenRecovery(phone,Path.cwd(),provider=provider)
        phone.hid.recover_screen=lambda action,error:recovery._physical_visual(action)
        phone.layout=Mock(return_value=ET.fromstring(
            '<hierarchy><node package="'+XHS+'" text="搜索" clickable="true" '
            'enabled="true" bounds="[40,140][150,220]"/></hierarchy>'))
        seen=[]
        def original():
            seen.append(navigation.RELOCATE.get())
            if len(seen)==1:raise LayoutUnavailable
            return navigation.find(phone,"xhs","search").x
        with patch.object(vision,"observe",return_value=frame),patch.object(vision,"_scope",return_value=frame.scope):
            self.assertEqual(navigation.browsing_step(phone,"xhs.search",original),95)
        self.assertEqual(seen,[None,("xhs","search")])
        self.assertIsNone(navigation.RELOCATE.get())
        self.assertEqual(provider.complete.call_count,1)

    def test_same_host_new_authenticated_port_while_mdns_refreshes(self):
        rows=b"192.168.1.101:37006 device model:Android15 transport_id:39\n"
        with patch.object(discover.Process,"run",return_value=NS(output=SERIAL.encode())) as calls:
            result=discover.recover("adb",rows,SERIAL,Control(),endpoint="192.168.1.101:37001")
        self.assertEqual(result.prefix,("adb","-t","39"))
        self.assertEqual(calls.call_count,1)

    def test_neutral_benchmark_uses_identical_clicks(self):
        ctl=Mock()
        display=Display(1216,2688,594,1316,4)
        samples=[(round(x*1216),round(y*2688)) for x,y in ((.5,.5),(.70,.915),(.15,.10)) for _ in range(2)]
        with patch.object(onboarding,"_read",side_effect=[(0,0,i,i,x,y) for i,(x,y) in enumerate(samples,1)]):
            results=onboarding.benchmark(Mock(),ctl,display)
        self.assertEqual([r["operation"] for r in results],["tap"]*6)
        self.assertEqual([r["step"] for r in results],[2,4]*3)
        self.assertEqual([tuple(r["target"]) for r in results],samples)
        self.assertEqual(ctl._send_batch.call_count,6)

    def test_known_board_adapt_enters_existing_host_and_keeps_config(self):
        from contextlib import nullcontext
        with tempfile.TemporaryDirectory() as tmp:
            work=Path(tmp)
            path=work/"config"/"local.toml"
            path.parent.mkdir()
            link=dict(phone_sha256=HASH,board_sha256="1"*64,port="COM4",keyboard="us")
            path.write_bytes(onboarding._new_config("test","model",SERIAL,SERIAL,link))
            phone,access,ctl=Mock(),Mock(),Mock()
            access.target.return_value=nullcontext((phone,{}))
            access.binding.return_value={"config":path}
            ctl._nodes=["mouse","keyboard"]
            ctl.link=link
            ctl._connect.return_value={"consumer":1,"corners":1,"bonds":2}
            profile,details=cal.fit_corners(1216,2688,receiver)
            args=parse_args(["ble-device","--configured","--device","test","adapt"])
            with (patch.object(onboarding,"route",return_value=(access,link)),
                  patch.object(hid,"require_binding",return_value=ctl),patch.object(hid,"check_phone"),
                  patch.object(hid,"screen_angle",return_value=0),patch.object(hid,"guard"),
                  patch.object(onboarding.screen,"read_screen",return_value=NS(status="ready")),
                  patch.object(owner,"initial_touch_guard"),patch.object(onboarding.obs,"foreground",return_value=(cal.PACKAGE,".Measure")),
                  patch.object(ble,"bound_link",return_value=nullcontext(Mock())),patch.object(onboarding,"_open"),
                  patch.object(hid_setup,"_keyboard",return_value={"keyboard":"managed","ime_previous":"org.ime/.Ime"}),
                  patch.object(cal,"calibrate",return_value=(profile,details)) as fit):
                report=onboarding.execute(work,args,{})
            self.assertTrue(fit.call_args.kwargs["adaptive"])
            self.assertTrue(report["home_requested"])
            self.assertEqual(ctl._send_batch.call_args.args[0][0],Operation("key","HOME"))
            stored=tomllib.loads(path.read_text("utf8"))
            self.assertEqual(stored["ble_navigation"]["pointer"],profile)
            self.assertFalse(stored["reply"]["enabled"])

    def test_resolves_changed_port_without_editing_phone(self):
        calls=[]
        def run(process,args,control,stdin=None):
            calls.append((process.prefix,args))
            if args==("devices","-l"):return NS(output=DATA)
            if args[-1]=="ro.serialno":return NS(output=SERIAL.encode())
            return NS(output=b"ready")
        link=SerialBoundTcp("adb","192.168.1.101:37002",SERIAL)
        link.allow_bound_usb=True
        with patch.object(discover.Process,"run",run):
            self.assertEqual(link.run(("shell","wm","size"),Control()).output,b"ready")
        self.assertEqual(calls[-1][0],("adb","-t","14"))
        self.assertEqual(link.endpoint,"192.168.1.101:37002")

    def test_enrollment_routes_to_same_automation_and_separate_apps(self):
        with tempfile.TemporaryDirectory() as temp:
            work=Path(temp)
            dev=discover.Route(SERIAL,"3","NewPhone")
            transport=Mock()
            transport.run.return_value.output=b"  Bonded devices:\n    01:02:03:04:05:07 [  LE  ] PhoneFlow Bench Pointer\n"
            args=parse_args(["ble-device","--configured","--device","auto","adapt"])
            choices={HASH:(SERIAL,dev,transport)}
            with patch.object(discover,"candidates",return_value=choices),patch.object(onboarding,"_board",return_value=("COM4",STATE|{"paired":0})):
                a=onboarding.identify(work,args,{})
                self.assertEqual(onboarding.identify(work,args,{}),a)
                access,link=onboarding.route(work,a)
                data=live.binding(access.binding(a)["config"],a)[0]
                self.assertEqual(data["_lock_key"],SERIAL)
                self.assertEqual(link["phone_sha256"],HASH)
                self.assertEqual(data["apps"]["wechat"]["allowed_recipients"],[])
                self.assertFalse(data["reply"]["enabled"])
                self.assertNotIn("pointer",link)
                self.assertEqual(len(list((work/"config").glob("local.*.toml"))),1)

    def test_corners_calibration_and_tap(self):
        profile,details=cal.fit_corners(1216,2688,receiver,previous=REF)
        self.assertEqual(profile["step"],5)
        self.assertEqual((profile["travel_x"],profile["travel_y"]),(594,1316))
        self.assertLessEqual(max(details["max_error_px"]),1)
        d=Display.from_profile(profile,1216,2688)
        outgoing=d.gesture("tap",851,2460)
        self.assertLess(max(abs(int(v)) for v in outgoing.payload.split(",")[:2]),185)
        self.assertEqual(outgoing.approach().name,"point")
        self.assertTrue(outgoing.corners)

    def test_nonstandard_home_and_rotation(self):
        phone=Mock(_hid_modal_hint=False)
        phone.shell.side_effect=[b"",b" mCurrentRotation=ROTATION_270\n"]
        self.assertEqual(hid.screen_angle(phone),3)
        with patch(
                "phoneflow.device.hid_launcher.home",return_value=("com.oem","com.oem.Home")):
            self.assertTrue(owner.launcher_surface(phone,("com.oem",".Home")))
            self.assertFalse(owner.launcher_surface(phone,("com.oem",".Settings")))

    def test_scaled_evidence_matches_real_display(self):
        c,words=vision.map_evidence(REF,(608,1344),(("icon-1",(128,300)),),(("搜索",(59,92)),))
        self.assertEqual(c,(("icon-1",(256,600)),))
        frame=vision.Frame((),'',size=(1216,2688),words=words)
        self.assertTrue(vision.alternative(frame,"xhs","xhs.search","target_unavailable"))

    def test_shared_build_does_not_override_scoped(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp)
            for folder in ("adaptive",HASH):
                path=root/".local"/"hid-tools"/folder/hid_setup._PACKAGES[cal.PACKAGE][0]
                path.parent.mkdir(parents=True)
                path.write_bytes(folder.encode())
                path.with_suffix(".apk.sha256").write_text(hashlib.sha256(folder.encode()).hexdigest())
            # Windows CI can supply TEMP as an 8.3 alias. Compare the actual resolved files.
            self.assertEqual(hid_setup._artifact(root,cal.PACKAGE,phone_id=HASH,adaptive=True)[0],path.resolve())
            self.assertEqual(hid_setup._artifact(root,cal.PACKAGE,phone_id='f'*64,adaptive=True)[0].read_bytes(),b"adaptive")


class Compatibility(TestCase):
    def test_both_axes_saturate_at_fastest_rate(self):
        def saturated(d,p):
            return (1215,2687) if d.step==5 else receiver(d,p)
        p,details=cal.fit_corners(1216,2688,saturated,previous=REF)
        self.assertEqual(p["step"],4)
        self.assertEqual(details["attempts"][0]["result"],"insufficient")

    def test_keyboard_change_leaves_pointer_adaptation_independent(self):
        info={}
        with patch.object(hid_setup,"_keyboard",side_effect=ble.LinkError("keyboard_changed")):
            self.assertEqual(onboarding._prepare_keyboard(Mock(),{},Path.cwd(),info),{})
        self.assertEqual(info,{"keyboard_pending":"keyboard_changed"})

    def test_two_cached_records_with_one_stale_port(self):
        records=SVC+SVC.replace(b"37001",b"37002")
        rows=b"192.168.1.101:37002 device model:Android15 transport_id:41\n"
        commands=[]
        def run(process,args,control,stdin=None):
            commands.append(args)
            if args==("mdns","services"):return NS(output=records)
            if args[0]=="connect":return NS(output=b"")
            if args==("devices","-l"):
                return NS(output=rows if commands[-2][1].endswith(":37002") else b"")
            return NS(output=SERIAL.encode())
        with patch.object(discover.Process,"run",run):
            transport=discover.recover("adb",b"",SERIAL,Control())
        self.assertEqual(transport.prefix,("adb","-t","41"))
        self.assertEqual(len([c for c in commands if c[0]=="connect"]),2)

    def test_keep_fast_legacy_when_it_still_fits(self):
        profile={"step":26}
        ctl=NS(link={"pointer":profile})
        with patch.object(cal,"calibrate",return_value=(profile,{"max_error_px":[1,3]})) as evaluate:
            result=onboarding._adapt(None,ctl,{"corners":1},[])
        self.assertIs(result[0],profile)
        evaluate.assert_called_once_with(None)

    def test_invalid_high_rate_fit_can_fall_back(self):
        def drift(d,p):
            return (p[0]//3+45,p[1]//6+70) if d.step==5 else receiver(d,p)
        p,details=cal.fit_corners(1216,2688,drift,previous=REF)
        self.assertEqual(p["step"],4)

    def test_decelerate_on_unstable_gain(self):
        def drift(d,p):
            x,y=receiver(d,p)
            return (x+45,y) if d.step==5 and p[0]>700 else (x,y)
        p,details=cal.fit_corners(1216,2688,drift,previous=REF)
        self.assertEqual([item["result"] for item in details["attempts"]],["unstable","accepted"])
        self.assertEqual(p["step"],4)

    def test_cold_start_and_no_shared_parameters(self):
        p,_=cal.fit_corners(1216,2688,receiver)
        self.assertLessEqual(abs(p["travel_y"]-1316),2)
        self.assertEqual(REF.step,2)
        with self.assertRaisesRegex(hid.HidUnavailable,"portrait_required"):
            cal.fit_corners(2688,1216,receiver)

    def test_cancellation_never_retries_motion(self):
        from phoneflow.device.commands import StopRequested
        measure=Mock(side_effect=StopRequested)
        with self.assertRaises(StopRequested):cal.fit_corners(1216,2688,measure)
        self.assertEqual(measure.call_count,1)

    def test_old_board_never_gets_new_command(self):
        op=Display(1216,2688,594,1316,5).gesture("point",3,5)
        s=STATE|{"ext":1}
        wire=Radio()
        board=ble.fingerprint(s)
        with self.assertRaisesRegex(ble.LinkError,"corner_firmware_required"):
            ble.gesture(wire,s,op,board,ble.session(s,board),lambda:None)
        self.assertFalse(wire.ops)
        self.assertFalse(REF.gesture("point",851,2460).corners)

    def test_tls_aliases_and_duplicates(self):
        self.assertEqual(discover.advertised(SVC,SERIAL),{"192.168.1.101:37001"})
        self.assertFalse(discover.advertised(SVC.replace(b"connect",b"pairing"),SERIAL))
        self.assertFalse(discover.advertised(SVC,"other"))
        self.assertTrue(next(discover.devices(DATA)).matches(SERIAL))
        self.assertFalse(next(discover.devices(DATA)).matches(SERIAL[:-1]))

    def test_four_anchors_exact_and_drag_signed(self):
        for mode in CORNER_RATES:
            d=Display(1216,2688,594,1316,mode)
            for x in [0,1215]:
                for y in [0,2687]:
                    op=d.gesture("drag",x,y,end=(1215-x,2687-y),ms=310)
                    left,top,dx,dy=map(int,op.payload.split(",")[:4])
                    self.assertEqual((left,top),(-int(bool(x)),-int(bool(y))))
                    self.assertEqual((dx,dy),(-594 if x else 594,-1316 if y else 1316))


class Counterexamples(TestCase):
    def test_do_not_proceed_after_wrong_binding_or_physical_stop(self):
        for error in ("wrong_phone","wrong_board","physical_stop","installation_pending"):
            with patch.object(hid_setup,"_keyboard",side_effect=ble.LinkError(error)):
                with self.assertRaisesRegex(ble.LinkError,error):
                    onboarding._prepare_keyboard(Mock(),{},Path.cwd(),{})

    def test_do_not_guess_between_conflicting_hosts_or_mismatched_serial(self):
        records=SVC+SVC.replace(b".101:",b".102:")
        with patch.object(discover.Process,"run",return_value=NS(output=records)) as calls:
            with self.assertRaises(DeviceOffline):discover.recover("adb",b"",SERIAL,Control())
            calls.assert_called_once()
        with patch.object(discover.Process,"run",return_value=NS(output=b"OtherPhone")):
            with self.assertRaises(DeviceOffline):
                discover.recover("adb",b"192.168.1.101:37006 device transport_id:40\n",SERIAL,Control(),
                                 endpoint="192.168.1.101:37001")

    def test_explicit_discovery_does_not_probe_other_phone(self):
        rows=DATA+b"OtherPhone device model:Android15 transport_id:15\n"
        with (patch.object(discover.Process,"run",return_value=NS(output=rows)),
              patch.object(discover,"physical",return_value=(SERIAL,Mock())) as probe):
            self.assertEqual(list(discover.candidates("adb",Control(),serial_hint=SERIAL)),[HASH])
            probe.assert_called_once()

    def test_no_reassignment_to_other_phone(self):
        with patch.object(discover,"physical",return_value=("Other",Mock())):
            with self.assertRaises(DeviceOffline):discover.recover("adb",DATA,SERIAL,Control())

    def test_ambiguous_phone_no_profile_created(self):
        with tempfile.TemporaryDirectory() as tmp:
            args=NS(device="auto",operation="adapt")
            with patch.object(discover,"candidates",return_value={"a":Mock(),"b":Mock()}),patch.object(onboarding,"_register") as r:
                with self.assertRaisesRegex(ble.LinkError,"select_one_phone"):
                    onboarding.identify(Path(tmp),args,{})
                r.assert_not_called()

    def test_reject_cross_platform_and_ambiguous_evidence(self):
        frame=vision.Frame((),'',size=(1000,2200),words=(("搜索",(80,150)),("搜索",(850,150))))
        for action in ("douyin.search","xhs.search","xhs.send","xhs.comments"):
            self.assertIsNone(vision.alternative(frame,"xhs",action,"target_unavailable"))
        with self.assertRaises(ble.LinkError):vision.map_evidence(REF,(600,800),(),())

    def test_cannot_relocate_interactive_target_or_mimic_a_label(self):
        phone=bound_phone()
        phone.hid.target(XHS)
        token=navigation.RELOCATE.set(("xhs","search"))
        try:
            for text,clickable in (("发送","true"),("搜索","false"),("搜索","true")):
                phone.layout=Mock(return_value=ET.fromstring(
                    '<hierarchy><node package="'+XHS+'" bounds="[0,0][1080,2400]">'
                    '<node package="'+XHS+'" text="'+text+'" clickable="'+clickable+'" '
                    'enabled="true" bounds="[40,140][150,220]"/></node></hierarchy>'))
                if clickable=="false" or text!="搜索":
                    with self.assertRaises(LayoutUnavailable):navigation.find(phone,"xhs","search")
                else:self.assertEqual(navigation.find(phone,"xhs","search").x,95)
        finally:navigation.RELOCATE.reset(token)
        self.assertIsNone(navigation.RELOCATE.get())

    def test_no_stale_calibration_or_invalid_motion(self):
        with self.assertRaises(hid.HidUnavailable):cal.fit_corners(1216,2688,lambda *_:(100,100))
        for bad in ("-2402,0,0,0,0,3,6000","-1,0,0,0,0,26,1024","-1,0,0,0,0,7,1024"):
            with self.assertRaises(ble.LinkError):Operation("point",bad)
        with self.assertRaises(ble.LinkError):Operation("drag","-1,0,100,0,300,4,2632")
        for k in [True,4.0,"4",1,7,97]:
            with self.assertRaises(ble.LinkError):Display(1216,2688,594,1316,k)
        self.assertTrue(Display(1216,2688,594,1316,11).gesture("tap",300,800).rapid)
