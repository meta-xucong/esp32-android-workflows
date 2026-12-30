"""Exercise cast image recovery with the real phone adapter and an isolated viewer."""
from unittest import TestCase
from unittest.mock import patch

from phoneflow.assistant import visual_interruptions as visual
from phoneflow.device import cast
from phoneflow.device.commands import DeviceOffline, PhoneCallActive, PhoneOwnerActive, StopRequested
from tests.test_m67_cast import handset, XHS, DY


def stats(count=0,reason="IDLE",**extra):
    return {**dict(version=1,requests=count,delivered=0,retries=0,recovered=0,at=count,
                   failure=reason,retry="IDLE"),**extra}


class Case(TestCase):
    def start(self,app=XHS,n=1,reason="NO_ROOT"):
        self.p,self.feed,self.radio=handset(n,app)
        f=self.feed
        f.state.update(pointer_meter=True,public_window=5,frame_health=stats())
        self.changes={}
        self.images=[b"",f.image]
        self.trace=[]
        self.failure=stats(1,reason)
        self.at_refresh=self.at_delivery=lambda:None
        meta=f.metadata
        def metadata(cmd,ctl):
            self.trace.append(cmd)
            if cmd.startswith("HOVER "):
                if cmd.endswith(" 7"):self.at_refresh()
                return {"id":7}
            return meta(cmd,ctl)
        def read(cmd,ctl):
            self.trace.append(cmd)
            self.assertEqual(cmd,"PNG "+app)
            if len(self.images)==2:
                f.state.update(frame_health=self.failure,**self.changes)
            else:self.at_delivery()
            data=self.images.pop(0)
            if isinstance(data,Exception):raise data
            return data
        f.metadata=metadata
        f.read=read

    def ops(self):
        return [op.split()[0] for op in self.trace if op!="STATE"]

    def refuse(self):
        with self.assertRaises(cast.LayoutUnavailable):
            self.p.capture(XHS)
        self.assertEqual(self.p.control.metrics["cast_frame_recovered"],0)
        self.assertFalse(self.radio.ops)


class Product(Case):
    def test_visual_browsing_starts_again_at_new_public_page(self):
        self.start(reason="CHANGE")
        self.changes.update(public_window=6,activity=XHS+".DetailActivity")
        with patch.object(visual,"_pixels",return_value=((1080,2400),b"jpeg",(),())) as decode:
            frame=visual.observe(self.p,"xhs",episode=visual.Episode())
        self.assertEqual(frame.scope[1],self.changes["activity"].encode())
        self.assertEqual(decode.call_count,1)
        self.assertEqual(self.ops(),["PNG","PNG"])
        self.assertFalse(self.radio.ops)

    def test_normal_does_not_poll_or_touch(self):
        self.start()
        self.images[0]=self.feed.image
        self.assertEqual(self.p.capture(XHS),self.feed.image)
        self.assertEqual(self.trace,["STATE","PNG "+XHS])
        self.assertFalse(self.radio.ops)

    def test_null_root_refreshes_once_without_a_phone_action(self):
        self.start()
        self.assertEqual(self.p.capture(XHS),self.feed.image)
        self.assertEqual(self.ops(),["PNG","HOVER","HOVER","PNG"])
        self.assertEqual(self.p.control.metrics["cast_frame_recovered"],1)
        self.assertEqual(self.p.control.metrics["screenshots"],1)
        self.assertFalse(self.radio.ops)

    def test_window_event_discards_in_flight_frame(self):
        self.start(reason="CHANGE")
        self.feed.state.pop("public_window")
        self.changes.update(public_window=11)
        self.assertEqual(self.p.capture(XHS),self.feed.image)
        self.assertEqual(self.ops(),["PNG","PNG"])
        self.assertFalse(self.radio.ops)


class Compatibility(Case):
    def test_changing_twice_yields_instead_of_looping(self):
        self.start()
        with patch.object(self.p,"capture",side_effect=cast.CastSceneMoved) as capture:
            with self.assertRaisesRegex(visual.LinkError,"observe"):
                visual.observe(self.p,"xhs",episode=visual.Episode())
        self.assertEqual(capture.call_count,2)
        self.assertFalse(self.radio.ops)

    def test_two_phones_and_different_platforms(self):
        self.start(DY,2)
        other,feed,_=handset(1)
        self.assertEqual(self.p.capture(DY),self.feed.image)
        self.assertEqual(self.ops(),["PNG","HOVER","HOVER","PNG"])
        self.assertEqual(other.capture(XHS),feed.image)
        self.assertEqual(feed.calls,["STATE","PNG "+XHS])
        self.assertEqual(other.control.metrics["cast_frame_recovered"],0)

    def test_legacy_empty_stays_distinguishable(self):
        self.start()
        self.feed.state.pop("frame_health")
        with self.assertRaises(cast.EmptyCastFrame):self.p.capture(XHS)
        self.assertEqual(self.ops(),["PNG"])

    def test_no_duplicate_when_surface_retry_already_exhausted(self):
        for reason in ("WAIT","NO_IMAGE","CHANGE","NO_ROOT"):
            self.start(reason=reason)
            self.failure.update(retries=1,retry="WAIT")
            self.refuse()
            self.assertEqual(self.ops(),["PNG"])

    def test_control_cancellation_and_network_loss_escape(self):
        for failure in (DeviceOffline,StopRequested):
            self.start()
            self.images[1]=failure()
            with self.assertRaises(failure):self.p.capture(XHS)
            self.assertFalse(self.radio.ops)
            self.assertEqual(self.ops().count("PNG"),2)

    def test_call_or_human_touch_while_waiting(self):
        for edit,error in ((dict(touch=1),PhoneOwnerActive),(dict(human=True),PhoneOwnerActive),
                           (dict(call=True),PhoneCallActive)):
            self.start()
            self.at_refresh=lambda:self.feed.state.update(**edit)
            with self.assertRaises(error):self.p.capture(XHS)
            self.assertEqual(self.ops().count("PNG"),1)


class Counterexamples(Case):
    def test_never_rebind_a_previous_action_or_geometry(self):
        for options in ({},{"episode":visual.Episode(),"photos":((1,1,2,2),)},
                        {"episode":visual.Episode(),"up":(80,120)},
                        {"episode":visual.Episode(),"toolbar_bottom":.2}):
            self.start(reason="WINDOW_ID")
            self.changes.update(public_window=7)
            with self.assertRaisesRegex(visual.LinkError,"observe"):
                visual.observe(self.p,"xhs",**options)
            self.assertEqual(self.ops(),["PNG"])

    def test_transition_into_a_protected_page_never_requests_second_picture(self):
        self.start(reason="CHANGE")
        self.changes.update(activity=XHS+".WalletActivity",public_window=9)
        with self.assertRaisesRegex(visual.LinkError,"protected_screen"):
            visual.observe(self.p,"xhs",episode=visual.Episode())
        self.assertEqual(self.ops(),["PNG"])
        self.assertFalse(self.radio.ops)

    def test_wrong_profile_missing_window_mask_or_keyboard(self):
        for state in (dict(package=DY),dict(activity=XHS+".Login"),dict(ime_top=1310),dict(locked=True),
                      dict(public_window=6),dict(public_window=None),dict(public_window=True),
                      dict(rotation=1),dict(primary=False),dict(mask=2),dict(permission_window={"front":9}),
                      dict(app_layer=True),dict(viewer_layer=True),dict(pointer_meter=False)):
            self.start()
            self.changes.update(state)
            self.refuse()
            self.assertEqual(self.ops(),["PNG"])

    def test_window_changed_while_reading_replacement(self):
        self.start()
        self.at_delivery=lambda:self.feed.state.update(public_window=11)
        self.refuse()
        self.assertEqual(self.ops().count("PNG"),2)

    def test_unrelated_health_does_not_authorize_recovery(self):
        for bad in (None,[],stats(1,"NO_ROOT",version=2),stats(2,"CHANGE"),
                    stats(1,"CHANGE",at=0),stats(1,"CHANGE",delivered=1),
                    stats(True,"NO_ROOT"),stats(1,["NO_ROOT"])):
            self.start()
            self.failure=bad
            self.refuse()
            self.assertEqual(self.ops(),["PNG"])

    def test_rejections_never_become_permission_to_click_an_underlying_card(self):
        for reason in ("FOREIGN","MASK","PASSWORD","WINDOW_ID","SHEET","END_MASK","BLACK","OTHER","MEMORY"):
            self.start(reason=reason)
            with self.assertRaises(cast.LayoutUnavailable) as exc:self.p.capture(XHS)
            self.assertNotIsInstance(exc.exception,cast.EmptyCastFrame)
            self.assertEqual(self.ops(),["PNG"])

    def test_second_failure_or_corrupt_image_is_not_retried(self):
        for bad in (b"",b"garbage"):
            self.start()
            self.images[1]=bad
            self.refuse()
            self.assertEqual(self.ops().count("PNG"),2)

    def test_unrelated_read_during_window_refresh(self):
        self.start()
        self.at_refresh=lambda:self.feed.state.update(frame_health=stats(2,"NO_ROOT"))
        self.refuse()
        self.assertEqual(self.ops().count("PNG"),1)
