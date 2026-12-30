"""Host, compatibility and counterexample checks without any connected phone."""
from contextlib import nullcontext
from dataclasses import replace
from unittest import TestCase
from unittest.mock import Mock,patch
from threading import Event
import time

from phoneflow.device import hid_calibration as cal,hid_control as hid,ble_navigation as ble,hid_progress
from phoneflow.device.commands import HidUncertain,PhoneCallActive,StopRequested
from phoneflow.device.hid_profile import Display,Operation,RAPID_RATES,validate_binding
from phoneflow.assistant import hid_onboarding as onboard,hid_setup,ble_navigation as nav
from phoneflow.device import screen,ble_observation as obs,hid_system,hid_cursor as cursor
from phoneflow.device.commands import PhoneCallStateUnknown
from xml.etree import ElementTree
from tests.test_m53_hid import bound_phone,Radio,XHS,LINK

FAST=Display(1216,2688,540,1200,11)
GUIDE=Display(1216,2688,593,1310,98,1254,1140,330,734)
FOCUS=b"mCurrentFocus=Window{aaa u0 "+XHS.encode()+b"/.Home}\n"
MOUSE=(b"  Device 21: PhoneFlow Bench Pointer Mouse\n"
       b"MotionEvent(deviceId=21, eventTime=3512, source=MOUSE, displayId=0, action=HOVER_MOVE, "
       b"buttonState=0x00000000, xCursorPosition=626.5, yCursorPosition=1303.8)\n")
def receiver(d,p):
    x,y=d.travel(*p)
    return round(x*1215/540),round(y*2687/1200)

def glide(display,start,end,ms):
    op=display.gesture("drag",*start,end=end,ms=ms)
    dy=int(op.payload.split(",")[3])
    return start,(start[0],start[1]+round(dy*2687/(1254 if ms==520 else 1120)))

class Wire(TestCase):
    def browse(self,display,*actions):
        self.p.hid.link["pointer"]=cal._profile(display)
        self.p.hid._display=display
        access=Mock()
        access.target.return_value=nullcontext((self.p,None))
        with patch.object(screen,"prepare",return_value=screen.Screen(True,False,False)):
            return nav.execute(access,self.p.hid.link,"lab","xhs",actions,stop=Event(),
                               deadline=time.monotonic()+10)

    def setUp(self):
        self.r=Radio()
        self.r.s.update(ext=1,corners=1,rapid=1)
        self.p=bound_phone(pointer=cal._profile(FAST))
        self.p.transport.size="1216x2688"
        self.p.hid.target(XHS)
        self.serial=patch.object(ble,"serial_link",side_effect=lambda _:nullcontext(self.r))
        self.serial.start()
        self.addCleanup(self.serial.stop)


class Product(Wire):
    def test_next_approach_does_not_wait_for_a_second_press_ticket(self):
        self.r.s.update(guided=1,count=2)
        self.p.hid._session=ble.session(self.r.s,LINK["board_sha256"])
        self.p.hid._count=2
        fresh=self.r.s.copy()
        early=fresh|dict(ticket=0,aim=11,ttl=599940)
        samples=[(FOCUS,cursor.Sample(21,t,400,603)) for t in [30,31]]
        with patch.object(cursor,"observe",side_effect=samples),patch.object(
                ble,"status",side_effect=[early,fresh|dict(count=3,aim=0)]):
            self.p.hid.run((GUIDE.gesture("tap",400,603),))
        self.assertEqual([op[0] for op in self.r.ops],["point","tap"])
        self.p.pause.assert_not_called()
        self.assertFalse(early["ticket"])

    def test_agent_next_mixed_batch_shares_guided_controller(self):
        self.r.s["guided"]=1
        frames=[(FOCUS,cursor.Sample(21,t,390,1884)) for t in range(4)]
        with patch.object(cursor,"observe",side_effect=frames):
            result=self.browse(GUIDE,"next","scroll","next")
        self.assertEqual(result["status"],"ok",result)
        self.assertEqual([row["sequence"] for row in result["actions"]],[2,3,5])
        self.assertEqual([row[0] for row in self.r.ops],["point","drag","scroll","point","drag"])

    def test_non_linear_drag_converges_despite_one_outlying_sample(self):
        def drag(d,a,b,ms):
            gain=d.up_slow
            error=round((gain-(1258 if ms==520 else 1086))*(.9 if ms==520 else 1.88))
            if ms==300 and abs(error)<9 and not seen:
                seen.append(gain)
                error+=10
            return a,(b[0],b[1]-error)
        seen=[]
        gains,trials=cal.fit_up(replace(GUIDE,up_slow=0,up_fast=0),drag)
        self.assertAlmostEqual(gains["up_fast"],1086,delta=3)
        self.assertAlmostEqual(gains["up_slow"],1258,delta=5)
        self.assertLessEqual(len(trials),16)

    def test_guided_two_reports_one_click_on_actual_app_path(self):
        self.r.s["guided"]=1
        samples=[(FOCUS,cursor.Sample(21,3100)),(FOCUS,cursor.parse(MOUSE,moved=True))]
        journal=Mock()
        token=hid_progress.ACTIVE.set(journal)
        try:
            with patch.object(cursor,"observe",side_effect=samples):
                self.p.hid.run((GUIDE.gesture("tap",608,1344),))
        finally:hid_progress.ACTIVE.reset(token)
        self.assertEqual([r[0] for r in self.r.ops],["point","tap"])
        self.assertTrue(self.r.ops[1][1].endswith(",-9,20"))
        journal.reserve.assert_called_once_with("tap")
        self.assertIsNone(self.p._hid_current_focus)

    def test_reposition_press_names_the_second_point_and_keeps_original_goal(self):
        self.r.s["guided"]=1
        op=GUIDE.gesture("drag",520,1200,end=(520,500),ms=310)
        samples=[(FOCUS,cursor.Sample(21,1)),(FOCUS,cursor.Sample(21,2,760,1200)),
                 (FOCUS,cursor.Sample(21,3,524,1196))]
        mark=Mock()
        with patch.object(cursor,"observe",side_effect=samples):
            self.p.hid._send_batch((op,),lambda:None,on_start=mark)
        self.assertEqual([a[0] for a in self.r.ops],["point","point","drag"])
        initial,corrected,drag=[payload.split(",") for name,payload in self.r.ops]
        self.assertNotEqual(initial[:2],corrected[:2])
        self.assertEqual(drag[:2],corrected[:2])
        self.assertEqual(drag[2:7],op.payload.split(",")[2:])
        self.assertEqual(drag[7:],["-2","2"])
        mark.assert_called_once()

    def test_fit_guided_preserves_slow_scale_and_measures_fast(self):
        def measure(d,point):
            if d.step==98:return point
            x,y=d.travel(*point)
            return round(1215*x/330),round(2687*y/734)
        result,details=cal.fit_guided(GUIDE.precision(),measure,[])
        self.assertEqual(details["samples"],8)
        self.assertEqual(result["travel_y"],1310)
        self.assertAlmostEqual(result["coarse_x"],330,delta=1)
        self.assertAlmostEqual(result["coarse_y"],734,delta=1)
        self.assertEqual(Display.from_profile(result,1216,2688).precision(),GUIDE.precision())
        self.assertEqual(GUIDE.gesture("drag",340,2097,end=(340,1021),ms=520).payload.split(",")[3],"-502")

    def test_slow_challenge_uses_only_nonprinting_modifier_before_digits(self):
        with (patch.object(screen,"read_screen",return_value=screen.Screen(True,True,False)),
              patch.object(hid_system,"focused_lock",return_value=True)):
            self.assertTrue(hid_system.sustain_challenge(self.p))
        self.assertEqual(self.r.ops,[["key","SHIFT_LEFT"]])

    def test_lock_wallpaper_uses_physical_swipe(self):
        tree=ElementTree.fromstring('<hierarchy>'+''.join('<node package="com.android.systemui" resource-id="com.android.systemui:id/'+name+'"/>'
                                     for name in ("keyguard_status_view","keyguard_bottom_area","keyguard_root_view"))+'</hierarchy>')
        with patch.object(screen,"lock_layout",return_value=tree),patch.object(hid_system,"_send",return_value=True) as send:
            self.assertTrue(hid_system.reveal(self.p))
            self.assertEqual(send.call_args.args[1].name,"drag")
            ElementTree.SubElement(tree,"node",{"class":"android.widget.EditText"})
            self.assertFalse(hid_system.reveal(self.p))
            send.assert_called_once()

    def test_scoped_one_process_focus(self):
        ctl=self.p.hid
        ctl._session=ble.session(self.r.s,LINK["board_sha256"])
        ctl._count=0
        self.p.guard_calls=True
        self.p.transport.supports_android_call_query=True
        raw=b"\nPF_CALL_BEGIN\nmCallState=0\nMODE_NORMAL\nPF_CALL_END\nmCurrentFocus=Window{aaa u0 "+XHS.encode()+b"/.Home}\n"
        with patch.object(self.p,"_send",return_value=raw) as read:
            self.assertTrue(ctl.run((FAST.gesture("tap",200,340),))[0]["board_accepted"])
            self.assertIsNone(self.p._hid_current_focus)
            read.assert_called_once()

    def test_one_ticket_and_one_commit(self):
        stats={}
        op=FAST.gesture("tap",851,2460)
        cursor=Mock()
        token=hid_progress.ACTIVE.set(cursor)
        try:
            self.p.hid._send_batch((op,),lambda:None,timing=stats)
        finally:hid_progress.ACTIVE.reset(token)
        cursor.reserve.assert_called_once_with("tap")
        self.assertEqual(self.r.ops,[["tap",op.payload]])
        self.assertIsNone(op.approach())
        self.assertIn("combined",stats)
        self.assertNotIn("move",stats)
        self.assertNotIn("split_guard",stats)

    def test_adapt_two_velocities_and_persist_only_device(self):
        profile,details=cal.fit_corners(1216,2688,receiver,rapid=True)
        self.assertEqual(details["mode"],11)
        d=Display.from_profile(profile,1216,2688)
        gains,trials=cal.fit_up(d,glide)
        self.assertLess(abs(gains["up_slow"]-1254),10)
        self.assertLess(abs(gains["up_fast"]-1120),10)
        stored=profile|gains
        self.assertTrue(validate_binding(LINK|{"pointer":stored}))
        tuned=Display.from_profile(stored,1216,2688)
        for ms in (520,300):
            start,end=glide(tuned,(340,2097),(340,1021),ms)
            self.assertLessEqual(abs(end[1]-1021),5)
        self.assertEqual(FAST.up_slow,0)

    def test_matching_six_actions_and_swipes(self):
        press=[]
        for x,y in [(608,1344),(851,2460),(182,269),(182,269),(851,2460),(608,1344)]:
            press.append((x,y,len(press)+1,len(press)+1,x,y))
        press.extend((340,1021,n,n,340,2097) for n in (7,8))
        with patch.object(onboard,"_neutral"),patch.object(onboard,"_read",side_effect=press):
            report=onboard.rapid_benchmark(self.p,self.p.hid,FAST)
        self.assertEqual(report["tap_count"],6)
        self.assertEqual(report["max_drag_error_px"],0)
        self.assertEqual([x[0] for x in self.r.ops],["tap"]*6+["drag"]*2)


class Compatibility(Wire):
    def test_legacy_split_next_and_scroll(self):
        result=self.browse(GUIDE.precision(),"next","scroll")
        self.assertEqual(result["status"],"ok",result)
        self.assertEqual([row[0] for row in self.r.ops],["point","drag","scroll"])

    def test_read_only_preparation_never_sends_or_runs_fixtures(self):
        with patch.object(cursor,"Reader") as reader:
            cursor.prepare(self.p)
            reader.assert_not_called()
            with patch.object(cursor,"native",return_value=("adb","-t","4")):
                cursor.prepare(self.p)
                cursor.prepare(self.p)
                reader.assert_called_once()
                reader.return_value.read.assert_not_called()

    def test_unsupported_transport_and_older_firmware(self):
        self.assertIsNone(cursor.native(self.p))
        with self.assertRaisesRegex(hid.HidUnavailable,"guided_firmware_required"):
            self.p.hid.run((GUIDE.gesture("tap",1,2),))
        self.assertEqual(self.r.ops,[])
        self.assertFalse(GUIDE.gesture("point",100,240).guided)
        self.assertEqual(GUIDE.precision().step,5)

    def test_stream_and_owner_scope(self):
        frame=(b"\nPF_MOUSE_BEGIN\n"+MOUSE+b"\nPF_MOUSE_END\n\nPF_CALL_BEGIN\nMODE_NORMAL\nPF_CALL_END\n"+FOCUS)
        reader=Mock(prefix=("adb","-t","3"),owner=self.p.owner_state)
        reader.proc.poll.return_value=None
        reader.read.return_value=frame
        self.p._hid_reader=reader
        with patch.object(cursor,"native",return_value=reader.prefix):
            focus,position=cursor.observe(self.p)
            self.assertEqual(obs.main_focus(focus),(XHS,".Home"))
            self.assertEqual(position.stamp,3512)
            self.p.owner_state=Mock()
            with self.assertRaises(ble.LinkError):cursor.observe(self.p,moved=True)
            reader.close.assert_called_once()

    def test_local_unlock_reuse_only_after_success_and_clear(self):
        with (patch.object(hid_setup,"route",return_value=(None,LINK)),
              patch.object(screen,"prepare",return_value=screen.Screen(True,True,False)),
              patch.object(screen,"read_screen",return_value=screen.Screen(True,False,False)),
              patch.object(screen,"enter_pin",return_value=True) as enter,
              hid_setup.session_unlock(None,"test","1"*4)):
            self.p=bound_phone()
            buf=hid_setup._UNLOCK.get()[-1]
            self.assertEqual(hid_setup.maintenance_screen(self.p,"test",LINK).status,"ready")
            with self.assertRaisesRegex(ble.LinkError,"wrong_phone"):hid_setup.maintenance_screen(self.p,"other",LINK)
            enter.assert_called_once()
        self.assertFalse(any(buf))
        self.assertIsNone(hid_setup._UNLOCK.get())

    def test_ticket_cooldown_only_waits_for_the_remainder(self):
        self.r.s.update(count=1,ttl=599602,ticket=11)
        self.p.hid._session=ble.session(self.r.s,LINK["board_sha256"])
        self.p.hid._count=1
        with patch.object(ble,"status",side_effect=[self.r.s|{"ticket":0},self.r.s.copy()]):
            self.p.hid._send_batch((FAST.gesture("tap",120,380),),lambda:None)
        self.p.pause.assert_called_once_with(.06)

    def test_windows_call_and_window_stream(self):
        stream=b"\r\nPF_CALL_BEGIN\r\n    mCallState=0\r\nMODE_NORMAL\r\nPF_CALL_END\r\nmCurrentFocus=Window{abc u0 com.example/.Main}\r\n"
        with patch.object(self.p,"_send",return_value=stream):
            self.assertEqual(obs.main_focus(obs.call_and_focus(self.p)),("com.example",".Main"))

    def test_old_radio_rejects_before_movement(self):
        self.r.s.pop("rapid")
        with self.assertRaisesRegex(hid.HidUnavailable,"rapid_firmware_required"):
            self.p.hid._send_batch((FAST.gesture("tap",12,15),),lambda:None)
        self.assertFalse(self.r.ops)
        self.p.hid._send_batch((replace(FAST,step=5).gesture("tap",12,15),),lambda:None)
        self.assertEqual([x[0] for x in self.r.ops],["point","tap"])

    def test_fallback_and_old_defaults(self):
        def slip(d,p):
            x,y=receiver(d,p)
            return (x+40,y) if d.step in RAPID_RATES and p[0]>700 else (x,y)
        profile,details=cal.fit_corners(1216,2688,slip,rapid=True)
        self.assertEqual(profile["step"],5)
        self.assertNotIn("up_fast",profile)
        self.assertEqual(len(details["attempts"]),5)

    def test_non_vertical_and_down_are_unchanged(self):
        tuned=replace(FAST,up_slow=1254,up_fast=1120)
        for pt,goal in [((120,130),(120,1800)),((300,1500),(800,140))]:
            self.assertEqual(FAST.gesture("drag",*pt,end=goal,ms=382),tuned.gesture("drag",*pt,end=goal,ms=382))
        for mode in RAPID_RATES:
            d=replace(tuned,step=mode)
            for x in (0,1215):
                for y in (1,900,1300,2097,2687):
                    self.assertTrue(d.gesture("drag",x,y,end=(x,0),ms=520).rapid)

    def test_call_and_stop(self):
        self.p.guard_call=Mock(side_effect=PhoneCallActive)
        with self.assertRaises(PhoneCallActive):
            self.p.hid._send_batch((FAST.gesture("tap",10,10),),lambda:None)
        self.assertFalse(self.r.ops)
        with self.assertRaises(StopRequested):cal.fit_up(FAST,Mock(side_effect=StopRequested))


class Counterexamples(Wire):
    def test_adjusted_aim_rejects_mixed_calibration_and_non_point(self):
        op=GUIDE.gesture("tap",520,1200)
        for bad in (op,FAST.gesture("point",520,1200),Operation("point","1,1,0,0,0,98,4096")):
            with self.assertRaisesRegex(ble.LinkError,"invalid_correction"):op.after_point(bad)
        self.assertFalse(self.r.ops)

    def test_aim_permit_never_authorizes_button_or_keyboard(self):
        self.r.s.update(guided=1,count=2,aim=12,ticket=0)
        board=LINK["board_sha256"]
        state=ble.status(self.r)
        for op in (GUIDE.gesture("tap",200,250),FAST.gesture("tap",200,250),Operation("key","HOME")):
            with self.assertRaisesRegex(ble.LinkError,"no_hid_permit"):
                ble.gesture(self.r,state,op,board,ble.session(state,board),lambda:None)
        self.assertFalse(self.r.ops)
        self.r.s["ticket"]=11
        with self.assertRaises(ble.LinkError):ble.status(self.r)

    def test_change_of_app_between_next_point_and_drag(self):
        self.r.s["guided"]=1
        frames=[(FOCUS,cursor.Sample(21,11)),(FOCUS.replace(XHS.encode(),b"org.other"),cursor.Sample(21,12,390,1884))]
        with patch.object(cursor,"observe",side_effect=frames):
            result=self.browse(GUIDE,"next","scroll")
        self.assertEqual(result["reason"],"foreground_changed",result)
        self.assertEqual(result["unissued"],["next","scroll"])
        self.assertEqual([row[0] for row in self.r.ops],["point"])

    def test_finger_already_down_blocks_guided_positioning(self):
        from phoneflow.device.commands import PhoneOwnerActive
        self.p.owner_first=True
        self.r.s["guided"]=1
        reader=Mock(prefix=("adb","-t","3"),owner=self.p.owner_state)
        reader.proc.poll.return_value=None
        reader.read.return_value=(b"\nPF_MOUSE_BEGIN\nTouchStates: active\n"+MOUSE+
            b"\nPF_MOUSE_END\n\nPF_CALL_BEGIN\nMODE_NORMAL\nPF_CALL_END\n"+FOCUS)
        self.p._hid_reader=reader
        with patch.object(cursor,"native",return_value=reader.prefix):
            with self.assertRaises(PhoneOwnerActive):
                self.p.hid.run((GUIDE.gesture("tap",300,500),))
        self.p.owner_state.pause_foreground.assert_called_once()
        self.assertFalse(self.r.ops)

    def test_reject_stale_mouse_foreign_node_and_call_midway(self):
        self.r.s["guided"]=1
        for bad in (cursor.Sample(21,3100),cursor.Sample(22,3101),cursor.Sample(21,3101,0,0),
                    cursor.Sample(21,3101,-1,0),PhoneCallActive):
            with self.subTest(bad=bad):
                mark=Mock()
                samples=[(FOCUS,cursor.Sample(21,3100)),bad if bad is PhoneCallActive else (FOCUS,bad)]
                with patch.object(cursor,"observe",side_effect=samples):
                    with self.assertRaises((hid.HidUnavailable,PhoneCallActive)):
                        self.p.hid._send_batch((GUIDE.gesture("tap",608,1344),),lambda:None,on_start=mark)
                mark.assert_not_called()
                self.assertTrue(all(row[0]=="point" for row in self.r.ops))
        for data in (MOUSE+MOUSE,MOUSE.replace(b"displayId=0",b"displayId=1"),
                     MOUSE.replace(b"0x00000000",b"1"),MOUSE.replace(b"deviceId=21",b"deviceId=22"),
                     MOUSE.replace(b"HOVER_MOVE",b"DOWN"),MOUSE.replace(b"1303.8",b"bad")):
            with self.assertRaises(ble.LinkError):cursor.parse(data,moved=True)

    def test_missing_trim_or_forged_capabilities(self):
        self.r.s["guided"]=1
        board=LINK["board_sha256"]
        for bad in (None,(True,0),(113,0),(0,-113),(2,1,3),[1,3]):
            with self.assertRaisesRegex(ble.LinkError,"invalid_correction"):
                ble.gesture(self.r,self.r.s,GUIDE.gesture("tap",100,100),board,
                            ble.session(self.r.s,board),lambda:None,trim=bad)
        self.assertFalse(self.r.lines)
        self.r.s["guided"]=True
        with self.assertRaises(ble.LinkError):ble.status(self.r)
        for options in (dict(coarse_x=0),dict(coarse_y=True),dict(step=5),dict(step=97)):
            with self.assertRaises(ble.LinkError):replace(GUIDE,**options)

    def test_slow_challenge_will_not_send_modifier_to_app_or_sleeping_lock(self):
        for s in [screen.Screen(False,True,False),screen.Screen(True,False,False),
                  screen.Screen(True,True,True),screen.Screen(True,True,False)]:
            with patch.object(screen,"read_screen",return_value=s),patch.object(hid_system,"focused_lock",return_value=False):
                self.assertFalse(hid_system.sustain_challenge(self.p))
        self.assertFalse(self.r.ops)

    def test_malformed_or_active_call_blocks_rapid_press(self):
        ctl=self.p.hid
        ctl._session=ble.session(self.r.s,LINK["board_sha256"])
        ctl._count=0
        self.p.guard_calls=True
        self.p.transport.supports_android_call_query=True
        for answer,error in [(b"MODE_NORMAL",PhoneCallStateUnknown),
                             (b"\nPF_CALL_BEGIN\nMODE_IN_CALL\nPF_CALL_END\n",PhoneCallActive)]:
            with patch.object(self.p,"_send",return_value=answer):
                with self.assertRaises(error):ctl.run((FAST.gesture("tap",3,5),))
        self.assertFalse(self.r.ops)

    def test_never_retry_unconfirmed_secret(self):
        def interrupted(p,secret,on_attempt):
            on_attempt()
            raise HidUncertain()
        with (patch.object(hid_setup,"route",return_value=(None,LINK)),
              patch.object(screen,"prepare",return_value=screen.Screen(True,True,False)),
              patch.object(screen,"enter_pin",side_effect=interrupted) as enter,
              hid_setup.session_unlock(None,"test","1"*4)):
            phone=bound_phone()
            with self.assertRaises(HidUncertain):hid_setup.maintenance_screen(phone,"test",LINK)
            with self.assertRaisesRegex(ble.LinkError,"unlock_authorization_required"):hid_setup.maintenance_screen(phone,"test",LINK)
            enter.assert_called_once()

    def test_never_act_on_wrong_focus_or_held(self):
        self.p.transport.package="unrelated"
        with self.assertRaises(hid.HidUnavailable):self.p.hid.run((FAST.gesture("tap",5,5),))
        self.r.s.update(held=1)
        with self.assertRaises(hid.HidUnavailable):self.p.hid._send_batch((FAST.gesture("tap",5,5),),lambda:None)
        self.assertFalse(self.r.ops)

    def test_attempted_action_not_replayed_on_lost_result(self):
        self.r.partial=True
        for _ in range(2):
            with self.assertRaises(HidUncertain):
                self.p.hid._send_batch((FAST.gesture("tap",200,300),),lambda:None)
        self.assertEqual(len(self.r.ops),1)

    def test_invalid_gains_angles_and_counts(self):
        for options in (dict(up_slow=123),dict(up_fast=True),dict(up_fast=1120,up_slow=5000),
                        dict(step=5,up_slow=1290,up_fast=1140)):
            with self.assertRaises(ble.LinkError):replace(FAST,**options)
        for payload in ("-2402,0,0,0,0,9,3000","-1,2,0,0,0,7,500","3,3,0,0,0,11,319"):
            with self.assertRaises(ble.LinkError):Operation("tap",payload)
        with self.assertRaises(hid.HidUnavailable):cal.fit_up(FAST,lambda d,a,b,t:(a,a))
        with patch.object(onboard,"_neutral"),patch.object(onboard,"_read",return_value=(1,1,2,2,1,1)):
            with self.assertRaisesRegex(ble.LinkError,"unexpected_press"):
                onboard.rapid_benchmark(self.p,self.p.hid,FAST)
        self.assertEqual(len(self.r.ops),1)
