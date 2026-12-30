"""A complete cast + radio + CLI path, including the real Access error boundary."""
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import Mock,patch

from phoneflow.__main__ import parse_args
from phoneflow.assistant import ble_navigation as nav,visual_interruptions as vision
from phoneflow.console import access
from phoneflow.assistant.screen_recovery import ScreenRecovery
from phoneflow.device import ble_navigation as ble,hid_control as hid,hid_cursor
from phoneflow.device.commands import HidUncertain
from phoneflow.device.hid_profile import Display
from tests import test_m67_cast as cast
from tests.test_m53_integration import call


PROFILE=dict(width=1080,height=2400,step=98,travel_x=939,travel_y=2084,coarse_x=419,coarse_y=931)
GOAL=(345,1680)
FIRST=(266,1845)
OVERSHOOT=(467,1428)


class Case(cast.Offline):
    def setUp(self):
        super().setUp()
        self.p,self.feed,self.radio=cast.handset()
        self.p.hid.link["pointer"].update(PROFILE)
        self.feed.state.update(pointer_meter=True)
        self.radio.s.update(ext=1,corners=1,rapid=1,guided=1)
        self.p.owner_state.was_human.return_value=False
        self.moves=[]
        self.token=0
        self.responses=[]
        self.contexts=[]
        self.lock=Mock()
        self.lock.try_acquire.return_value=True
        self.access=access.Access({})
        self.access.binding=lambda a:{"config":"fixture"}
        self.bound=self.p.hid.link
        original=self.feed.metadata
        def meta(cmd,control):
            if not cmd.startswith("HOVER "):return original(cmd,control)
            self.feed.calls.append(cmd)
            _,pkg,n=cmd.split()
            self.assertEqual(pkg,self.feed.state["package"])
            if n=="0":
                self.token+=1
                return {"id":self.token}
            self.assertEqual(int(n),self.token)
            v=self.moves.pop(0)
            if callable(v):v=v()
            if v is None:return {}
            return dict(id=self.token,x=v[0],y=v[1])
        self.feed.metadata=meta
        def complete(req,until):
            self.assertEqual(self.lock.try_acquire.call_count,self.lock.release.call_count)
            self.contexts.append(req["context"])
            if self.responses:
                result=self.responses.pop(0)
                if callable(result):return result(req)
                return call(req,result)
            return call(req,"ui.continue")
        def image(*a,**kw):
            return (1080,2400),b"\xff\xd8sample",(("icon-1",(504,512)),),(bytes(81),)
        settings=dict(_binding="test",_lock_key="dummy")
        for m,name,value in (
            (access,"Foreground",lambda key:self.lock),
            (access.live,"binding",lambda *a:(settings,"cast",None)),
            (access.screen,"connected_phone",lambda *a,**kw:self.p),
            (nav,"route",lambda *a:(self.access,self.bound)),
            (nav,"_prepare",lambda *a:SimpleNamespace(status="ready")),
            (ble,"bound_link",lambda link:nullcontext(self.radio)),
            (vision,"configured",lambda *a:SimpleNamespace(complete=complete)),
            (vision,"_pixels",image)):
            hook=patch.object(m,name,value)
            hook.start()
            self.addCleanup(hook.stop)

    def cli(self,*args,app="xhs"):
        return nav.command(parse_args(["ble-navigate","--configured","--device","unit1",
                    "--work-dir",str(self.work),"--app",app,*args]))

    def ops(self):
        return [op for op,params in self.radio.ops]

    def slide(self):
        self.p.hid.target(cast.XHS)
        return nav.hid_navigation.next_page(self.p,"xhs")


class Product(Case):
    def test_reproduced_cast_miss_preserves_original_drag_and_sequence(self):
        self.moves=[FIRST,(350,1616)]
        r=self.cli("next")
        self.assertEqual(r["status"],"completed",r)
        self.assertEqual(self.ops(),["point","point","drag"])
        self.assertEqual(self.radio.ops[1][1],"134,-301,0,0,0,98,1444")
        self.assertEqual(self.radio.ops[2][1],"134,-301,0,-896,320,98,1444,-4,56")
        self.assertEqual(r["actions"][0]["sequence"],self.radio.s["count"])
        self.assertEqual(self.cli("--resume")["reason"],"no_unissued_actions")
        self.assertFalse(self.contexts)
        self.assertEqual(self.p.control.metrics["hid_repositioned"],1)

    def test_two_bad_samples_reach_ai_with_only_unsent_suffix(self):
        self.moves=[GOAL,FIRST,OVERSHOOT,GOAL,GOAL]
        r=self.cli("--visual-watch","next","next","next")
        self.assertEqual(r["status"],"completed",r)
        self.assertEqual(self.ops(),["point","drag","point","point","point","drag","point","drag"])
        self.assertEqual([v["trigger"] for v in self.contexts],["visual_batch","pointer_too_far"])
        self.assertEqual(self.contexts[-1]["pending_motions"],["next","next"])
        self.assertIn("positioning",self.contexts[-1])
        self.assertEqual(r["recovery"]["positioning"],dict(moves=2,reason="pointer_too_far",pressed=False))
        self.assertEqual(self.cli("--visual-watch","--resume")["reason"],"no_unissued_actions")

    def test_normal_no_extra_calls(self):
        self.moves=[GOAL]
        r=self.cli("next")
        self.assertEqual(r["status"],"completed",r)
        self.assertEqual(self.ops(),["point","drag"])
        self.assertEqual(sum(c.startswith("HOVER ") for c in self.feed.calls),2)
        self.assertFalse(any(c.startswith(("PNG ","TREE ")) for c in self.feed.calls))
        self.assertFalse(self.contexts)

    def test_launcher_icon_refound_by_name_after_miss(self):
        cast.desktop(self.feed)
        def move_icon():
            self.feed.panel=self.feed.panel.replace(b"[700,1415][954,1667]",b"[300,1415][554,1667]")
            return (35,35)
        self.moves=[move_icon,(427,1541)]
        self.p.hid.open_app(cast.XHS,launcher_only=True)
        self.assertEqual(self.ops(),["point","point","tap"])
        self.assertEqual(self.feed.calls.count("TREE local.home"),2)
        self.assertEqual(self.radio.ops[-1][1].split(",")[-2:],["0","0"])

    def test_reconsider_unpressed_popup_with_fresh_observation(self):
        self.responses=[lambda r:call(r,"ui.close",label="icon-1"),"ui.continue"]
        self.moves=[(40,40),GOAL]
        r=self.cli("--visual-watch","next")
        self.assertEqual(r["status"],"completed",r)
        self.assertEqual(self.ops(),["point","point","drag"])
        self.assertEqual(self.contexts[-1]["previous"][0]["intent"],"unpressed")

    def test_model_can_hold_without_pressing(self):
        self.moves=[(55,55)]
        self.responses=[lambda req:{k:req[k] for k in ("task_id","task_epoch","decision_id")}
                        | {"kind":"report","reason":"当前不适合继续"}]
        r=self.cli("next")
        self.assertEqual(r["status"],"failed",r)
        self.assertEqual(self.ops(),["point"])
        self.assertEqual(r["unissued"],["next"])
        self.moves=[GOAL]
        self.assertEqual(self.cli("--resume")["status"],"completed")


    def test_public_adapter_yields_lease_and_only_reopens_original_target(self):
        self.moves=[FIRST,OVERSHOOT,GOAL]
        foreground=Mock()
        self.p.hid.recover_screen=ScreenRecovery(self.p,self.work,foreground=foreground)
        hit=SimpleNamespace(x=GOAL[0],y=GOAL[1])
        with patch.object(nav.hid_navigation,"locate",return_value=hit) as find, \
                patch.object(self.p,"layout",side_effect=nav.LayoutUnavailable):
            nav.hid_navigation.open_target(self.p,"xhs","feed")
        self.assertEqual(self.ops(),["point","point","point","tap"])
        self.assertEqual(find.call_count,2)
        self.assertEqual(self.contexts[0]["trigger"],"pointer_too_far")
        self.assertEqual(self.contexts[0]["interrupted_action"],"xhs.feed")
        foreground.release.assert_called_once()
        foreground.acquire.assert_called_once()


class Compatibility(Case):
    def test_douyin_on_stale_measurement_reobserves_before_one_drag(self):
        self.feed.state.update(package=cast.DY,activity=cast.DY+".MainActivity")
        self.moves=[None,GOAL]
        r=self.cli("next",app="douyin")
        self.assertEqual(r["status"],"completed",r)
        self.assertEqual(self.ops(),["point","point","drag"])
        self.assertEqual(r["recovery"]["positioning"]["reason"],"pointer_stale")
        self.assertEqual(self.contexts[0]["interrupted_action"],"douyin.browse")
        self.assertEqual(self.feed.calls.count("PNG "+cast.DY),1)

    def test_lost_meter_before_any_move(self):
        orig=self.feed.metadata
        def unavailable(cmd,ctl):
            if cmd.startswith("HOVER "):
                self.feed.metadata=orig
                return {}
            return orig(cmd,ctl)
        self.feed.metadata=unavailable
        self.moves=[GOAL]
        r=self.cli("next")
        self.assertEqual(r["status"],"completed",r)
        self.assertEqual(r["recovery"]["positioning"]["moves"],0)
        self.assertEqual(self.ops(),["point","drag"])

    def test_calibrations_and_all_four_corner_directions(self):
        for w,h,tx,ty,cx,cy in [(1080,2400,939,2084,419,931),(1216,2688,630,1440,471,1023),
                                (720,1600,810,1780,320,715)]:
            for dx,dy in ((1,1),(1,-1),(-1,1),(-1,-1)):
                px,py=round((w-1)*(.5-dx*.17)),round((h-1)*(.5-dy*.17))
                d=Display(w,h,tx,ty,98,coarse_x=cx,coarse_y=cy)
                op=d.gesture("tap",px,py)
                first=hid_cursor.Sample(7,22,px,py-dy*round(140*(h-1)/ty))
                probe=Mock(side_effect=[first,hid_cursor.Sample(7,23,px,py)])
                move=Mock()
                self.assertEqual(hid_cursor.feedback(self.p,probe,hid_cursor.Sample(7,21),op,move),(0,0))
                p=move.call_args.args[0]
                self.assertEqual(p.name,"point")
                x,y=map(int,p.payload.split(",")[:2])
                a,b=map(int,op.payload.split(",")[:2])
                self.assertEqual(a,x)
                self.assertTrue(0<(y-b)*dy<=96 and (y<0)==(b<0))
                self.assertEqual(op.after_point(p).aim,op.aim)
                self.assertEqual(op,d.gesture("tap",px,py))

    def test_reject_overrun_after_single_correction_retain_progress(self):
        self.moves=[GOAL,FIRST,OVERSHOOT,FIRST,OVERSHOOT]
        r=self.cli("next","next")
        self.assertEqual(r["status"],"partial",r)
        self.assertEqual(len(self.contexts),1)
        self.assertEqual(len(r["actions"]),1)
        self.assertEqual(self.ops(),["point","drag"]+["point"]*4)
        self.assertEqual(r["unissued"],["next"])
        self.moves=[GOAL]
        self.assertEqual(self.cli("--resume")["status"],"completed")
        self.assertEqual(self.ops().count("drag"),2)

    def test_old_reader_and_guarded_denial_keep_original_behavior(self):
        op=self.slide()
        for phone,params in [(SimpleNamespace(),{}),
                             (self.p,dict(inside=(301,1636,389,1724)))]:
            samples=Mock(side_effect=[hid_cursor.Sample(9,2,*FIRST),hid_cursor.Sample(9,3,*GOAL)])
            move=Mock()
            self.assertEqual(hid_cursor.feedback(phone,samples,hid_cursor.Sample(9,1),op,move,**params),(0,0))
            self.assertEqual(move.call_args.args[0].payload,"174,-363,0,0,0,98,1444")

    def test_named_target_is_resolved_again(self):
        first=SimpleNamespace(x=350,y=460,summary=lambda:{"label":"search"})
        fresh=SimpleNamespace(x=355,y=588,summary=lambda:{"label":"search"})
        self.moves=[(87,117),(355,588)]
        with patch.object(nav.hid_navigation,"locate",side_effect=[first,fresh]) as locate:
            r=self.cli("search")
        self.assertEqual(r["status"],"completed",r)
        self.assertEqual(locate.call_count,2)
        self.assertEqual(self.ops(),["point","point","tap"])
        self.assertEqual(self.radio.ops[-1][1].split(",")[-2:],["0","0"])
        self.assertEqual(self.cli("--resume")["reason"],"no_unissued_actions")


class Counterexamples(Case):
    def test_plain_hid_failures_are_not_evidence(self):
        for reason in ("hid_unavailable","pointer_too_far","sequence_changed","wrong_board","pointer_changed"):
            with patch.object(self.p.hid,"_send_batch",side_effect=hid.HidUnavailable(reason)):
                r=self.cli("next")
            self.assertEqual(r["reason"],"hid_unavailable")
            self.assertFalse(self.contexts or self.ops())
            self.assertEqual(r["unissued"],["next"])

    def test_unconfirmed_drag_or_unconfirmed_point_is_never_reissued(self):
        real=ble.gesture
        for name in ("drag","point"):
            sent=[]
            def lost(w,state,op,*args,**kw):
                r=real(w,state,op,*args,**kw)
                sent.append(op.name)
                if op.name==name:raise ble.Uncertain("no_reply")
                return r
            self.p.hid._uncertain=None
            self.moves=[GOAL]
            with patch.object(ble,"gesture",lost):r=self.cli("next","next")
            self.assertTrue(r["uncertain"],r)
            self.assertEqual(sent.count(name),1)
            self.assertFalse(self.contexts)
            self.assertNotIn("recovery",r)

    def test_call_or_intervention_while_meter_open(self):
        def touch():
            self.feed.state.update(human=True,touch=1)
            return OVERSHOOT
        self.moves=[FIRST,touch]
        r=self.cli("next")
        self.assertEqual(r["reason"],"human",r)
        self.assertEqual(self.ops(),["point","point"])
        self.assertFalse(self.contexts)

    def test_distinct_device_during_reposition_is_never_stale(self):
        samples=Mock(side_effect=[hid_cursor.Sample(5,2,*FIRST),hid_cursor.Sample(6,3,*GOAL)])
        with self.assertRaisesRegex(ble.LinkError,"pointer_changed"):
            hid_cursor.feedback(self.p,samples,hid_cursor.Sample(5,1),self.slide(),Mock())

    def test_outside_or_negative_coordinates_do_not_authorize_replanning(self):
        for sample in ((1080,1750),(-1,150),(False,0),(300,2400)):
            self.moves=[sample]
            r=self.cli("next")
            self.assertEqual(r["status"],"failed",r)
            self.assertNotIn("positioning",r)
        self.assertFalse(self.contexts)
        self.assertEqual(self.ops(),["point"]*4)

    def test_owner_changed_while_ai_deliberates(self):
        self.moves=[FIRST,OVERSHOOT]
        def manual(req):
            self.feed.state.update(human=True,touch=2)
            return call(req,"ui.continue")
        self.responses=[manual]
        r=self.cli("next")
        self.assertEqual(r["status"],"failed",r)
        self.assertEqual(r["recovery"]["reason"],"human")
        self.assertEqual(self.ops(),["point","point"])

    def test_no_launcher_click_after_icon_disappears(self):
        cast.desktop(self.feed)
        def remove():
            cast.desktop(self.feed,1)
            return 0,0
        self.moves=[remove]
        with self.assertRaisesRegex(hid.HidUnavailable,"launcher_icon_unavailable"):
            self.p.hid.open_app(cast.XHS,launcher_only=True)
        self.assertEqual(self.ops(),["point"])

    def test_miss_after_sent_prefix_in_same_physical_batch_is_unknown(self):
        slide=self.slide()
        self.moves=[GOAL,None]
        with self.assertRaises(HidUncertain):
            self.p.hid.run((slide,slide))
        self.assertEqual(self.ops(),["point","drag","point"])

    def test_decline_never_uses_unmeasured_or_too_far_point(self):
        move=Mock()
        samples=Mock(side_effect=[hid_cursor.Sample(6,2,*FIRST),hid_cursor.Sample(6,3,365,1734)])
        with self.assertRaisesRegex(ble.LinkError,"pointer_too_far"):
            hid_cursor.feedback(self.p,samples,hid_cursor.Sample(6,1),self.slide(),move,inside=(315,1640,375,1720))
        move.assert_called_once()

    def test_protected_scene_blocks_retry(self):
        def show_login():
            self.feed.state["activity"]=cast.XHS+".LoginActivity"
            return GOAL
        self.moves=[show_login]
        r=self.cli("next")
        self.assertEqual(r["status"],"failed",r)
        self.assertFalse(self.contexts)
        self.assertEqual(self.ops(),["point"])
        self.assertNotIn("PNG "+cast.XHS,self.feed.calls)

    def test_no_private_or_publish_action_can_use_the_public_hook(self):
        recovery=ScreenRecovery(self.p,self.work)
        for act in ("xhs.comment","xhs.like","douyin.reply","douyin.prepare_comment",
                    "douyin.private_inbox","wechat.comments","xhs.review"):
            self.assertFalse(recovery(act,hid.PointerMiss("pointer_stale",1)))
        self.p._social_private=True
        self.assertFalse(recovery("xhs.feed",hid.PointerMiss("pointer_stale",1)))
        self.assertFalse(self.ops() or self.contexts)

    def test_only_one_reconsideration_of_unpressed_close(self):
        self.responses=[lambda r:call(r,"ui.close",label="icon-1")]*2
        self.moves=[(40,40),(40,40)]
        r=self.cli("--visual-watch","next")
        self.assertEqual(r["status"],"failed",r)
        self.assertEqual(self.ops(),["point","point"])
        self.assertEqual(r["unissued"],["next"])
        self.assertEqual(len(self.contexts),2)

    def test_unknown_before_any_ordinary_movement_cannot_issue_by_reason_alone(self):
        for reason in hid.PointerMiss.reasons:
            with patch.object(nav,"execute",return_value={"reason":reason,"status":"blocked","actions":[]}):
                r=self.cli("next")
                self.assertEqual(r["status"],"failed",r)
        self.assertFalse(self.contexts or self.ops())

    def test_no_press_when_firmware_refuses(self):
        with patch.object(ble,"gesture",side_effect=ble.LinkError("refused")):
            r=self.cli("next")
        self.assertEqual(r["status"],"failed",r)
        self.assertFalse(self.contexts or self.ops())
