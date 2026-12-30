"""Closed-loop resumption after an app reports denied camera access."""
from unittest.mock import patch
from tests.test_m74_resume import Scenario,pub,decide,base,usb_return,setup,plan


class Camera(Scenario):
    def returned(self,*,simple=False):
        self.camera()
        if simple:
            self.feed.state.pop("system_handoff")
            self.system()
        self.request(decide("decline_once","request"))
        w=self.feed.state.pop("permission_window" if simple else "system_handoff")
        self.feed.state.pop("plain_negative")
        self.feed.state.pop("choice_status")
        self.item=dict(current=12,change=51,source=w,notice="camera_disabled")
        self.feed.state.update(request_return_scope=1,request_return=self.item,focus_gap="missing_source")
        self.phone._last=None
        self.b.provider.calls=[decide("edge_back","notice")]
        self.radio.ops.clear()


class Product(Camera):
    def test_background_decline_notice_search_read_draft_in_one_tick(self):
        self.s.update(keyword=setup.NEW)
        step=pub.Review.step
        original_metadata=self.feed.metadata
        pointer=dict(self.phone.hid.link["pointer"])
        placed=[]
        def interrupt(job):
            if job.state["stage"]=="field" and not placed:
                placed.append(True)
                job.phone.tap(713,136)
                self.camera(authorized=False)
                pub.obstacles.authorize_camera_refusal(job)
            return step(job)
        original=self.phone.hid.decline_camera
        def decline(*args):
            result=original(*args)
            f=self.feed.state
            source=f.pop("system_handoff")
            f.pop("plain_negative")
            f.pop("choice_status")
            f.update(request_return_scope=1,request_return=dict(
                source=source,current=26,change=73,notice="camera_disabled"),focus_gap="missing_source")
            return result
        gesture=self.phone.hid.leave_request_notice
        def leave(verify):
            result=gesture(verify)
            # End the system-only pointer fixture. The ordinary search
            # fixture uses the device's calibrated profile for app taps.
            self.feed.metadata=original_metadata
            self.feed.state.pop("pointer_meter")
            self.phone.hid.link["pointer"].clear()
            self.phone.hid.link["pointer"].update(pointer)
            self.feed.state.pop("request_return")
            self.feed.state.pop("focus_gap")
            self.feed.state.update(activity="pkg.SearchActivity",package=base.XHS)
            return result
        with patch.object(pub.Review,"step",interrupt),patch.object(self.phone.hid,"decline_camera",decline), \
                patch.object(self.phone.hid,"leave_request_notice",leave),patch.object(
                    usb_return,"bind",side_effect=AssertionError("no USB")):
            state=self.background(decide("decline_once","request"),decide("edge_back","notice"),plan.CHOOSE,plan.DRAFT)
        self.assertNotIn("permission_pending",state)
        self.assertEqual([e["action"] for e in state["events"] if e.get("choice")=="ui.obstacle"],
                         ["decline_once","edge_back"])
        self.assertEqual([o[0] for o in self.radio.ops].count("drag"),1)
        self.assertEqual(state["keyword"],setup.NEW)

    def test_same_worker_closes_app_notice_before_resuming_pending_field(self):
        self.returned()
        with patch.object(usb_return,"bind",side_effect=AssertionError("USB")),patch.object(self.job,"step") as step:
            self.job.guarded_step()
        step.assert_called_once()
        self.assertNotIn("permission_pending",self.s)
        self.assertEqual([v[0] for v in self.radio.ops],["point","drag"])
        self.assertEqual(self.s["events"][-2]["evidence"],"cast_notice")
        self.assertNotIn("last_result", {k:v for k,v in self.b.provider.requests[-1].items() if v})
        self.assertNotIn("generation",str(self.b.provider.requests[-1]))
        self.assertEqual(self.s["sent"],0)

    def test_wait_does_not_enter_editor_or_discard_pending_proof(self):
        self.returned()
        self.b.provider.calls.insert(0,decide("wait","notice"))
        with patch.object(self.job,"step") as step:
            self.job.guarded_step()
            self.assertFalse(self.radio.ops)
            step.assert_not_called()
            self.job.guarded_step()
            step.assert_called_once()
        self.assertEqual([v[0] for v in self.radio.ops],["point","drag"])


class Compatibility(Camera):
    def test_two_window_request(self):
        self.returned(simple=True)
        pub.obstacles.after_request(self.job)
        pub.obstacles.after_request(self.job)
        self.assertEqual([v[0] for v in self.radio.ops],["point","drag"])

    def test_known_component_same_scope(self):
        self.returned()
        self.feed.state.pop("focus_gap")
        self.feed.state.update(package=base.XHS,activity="pkg.ImageSearchActivity")
        pub.obstacles.after_request(self.job)
        self.assertEqual([v[0] for v in self.radio.ops],["point","drag"])

    def test_old_viewer_no_implicit_usb(self):
        self.returned()
        self.feed.state.pop("request_return")
        with patch.object(usb_return,"enabled",return_value=False),patch.object(usb_return,"bind") as bind:
            pub.obstacles.after_request(self.job)
            bind.assert_not_called()
        self.assertFalse(self.radio.ops)


class Counterexamples(Camera):
    def test_reject_stale_and_cross_device_proofs_even_with_usb_enabled(self):
        self.returned()
        source=self.item["source"]
        for invalid in ({"front":12},{"app":base.DY},{"activity":"pkg.Chat"},{"base":5},
                        {"generation":45},{"kind":"settings"},{"generation":True},{"hidden":"unexpected"}):
            with self.subTest(data=invalid),patch.dict(self.item,source=dict(source,**invalid)),patch.object(
                    usb_return,"bind",side_effect=AssertionError("fallback")):
                self.phone._last=None
                with self.assertRaises(pub.LinkError):pub.obstacles.after_request(self.job)
        self.phone.owner_stamp+=1
        with self.assertRaises(pub.LinkError):pub.obstacles.after_request(self.job)
        self.assertFalse(self.radio.ops)

    def test_scope_loss_or_second_window_never_swipes(self):
        self.returned()
        for invalid in ({"request_return_scope":True},{"mask":2},{"primary":False},{"app_layer":True},{"permission_window":self.window},
                        {"viewer_layer":True},{"ime_top":900},{"system_handoff":self.window},{"rotation":1},
                        {"focus_gap":"unverified_handler"},{"package":base.DY,"activity":"pkg.MainActivity"}):
            with patch.dict(self.feed.state,invalid),self.assertRaises(pub.LinkError):
                self.phone._last=None
                pub.obstacles.after_request(self.job)
        self.assertFalse(self.radio.ops)

    def test_surface_changed_while_model_was_thinking(self):
        self.returned()
        def replace(*a,**kw):
            self.item["change"]+=1
            return "ui.obstacle",{"action":"edge_back"},None
        with patch.object(self.job,"ask",replace),self.assertRaisesRegex(pub.LinkError,"scene_changed"):
            pub.obstacles.after_request(self.job)
        self.assertFalse(self.radio.ops)

    def test_no_previous_decline_no_action(self):
        self.returned()
        self.s["events"][-2]["action"]="back"
        pub.obstacles.after_request(self.job)
        self.assertFalse(self.radio.ops)
