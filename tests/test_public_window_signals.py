"""The phone may report a real local obstruction, never the suggested remedy."""
from xml.etree import ElementTree as ET
from unittest.mock import patch
from tests.test_public_obstacles import Case,decide,pub,base,CastPhone


class Product(Case):
    def test_app_under_drawn_surface_has_no_popup_nodes(self):
        self.feed.state.update(dialog_scope=1,viewer_layer=True,trial_status="canvas_visible")
        self.phone._last=None
        self.feed.panel=ET.tostring(base.scene("公开列表"))
        self.phone.public_read=True
        with self.assertRaises(pub.hid.DialogInterrupted) as error:
            CastPhone.layout(self.phone)
        self.phone.public_read=False
        self.assertNotIn("关闭",ET.tostring(error.exception.tree,encoding="unicode"))
        frame=pub.replace(self.frame,controls=(("关闭",(467,1415)),))
        pub.vision.observe.return_value=frame
        self.flow(decide("关闭"),tree=error.exception.tree)
        request=self.b.provider.requests[0]
        self.assertNotIn("canvas_visible",str(request))
        self.assertIn("image",request["last_result"][0])
        self.assertEqual([v[0] for v in self.radio.ops],["tap"])
        self.assertEqual(self.s["stage"],"results")
        self.assertEqual(self.s["sent"],0)


class Compatibility(Case):
    def test_signal_is_ephemeral_and_old_viewers_are_unchanged(self):
        for change,flag in (({},False),(dict(dialog_scope=1,app_layer=True),True),
                            (dict(dialog_scope=1,viewer_layer=True),True),
                            (dict(dialog_scope=1,trial_status="canvas_visible"),False)):
            with patch.dict(self.feed.state,change):
                self.phone._last=None
                self.assertEqual(self.phone.foreground()[0],base.XHS)
                self.assertIs(self.phone._hid_modal_hint,flag)

    def test_countdown_has_no_tap_and_later_business_read_still_works(self):
        self.feed.state.update(dialog_scope=1,viewer_layer=True,trial_status="promo_visible")
        self.phone._last=None
        self.flow(decide("wait","ad"),tree=base.scene("公开列表"))
        self.assertFalse(self.radio.ops)
        self.assertNotIn("promo_visible",str(self.b.provider.requests[0]))
        self.feed.state.update(viewer_layer=False,trial_status="promo_timeout")
        self.phone._last=None
        self.feed.panel=ET.tostring(base.scene("公开列表"))
        self.phone.public_read=True
        self.assertIsNotNone(CastPhone.layout(self.phone).find("node"))


class Counterexamples(Case):
    def test_diagnostic_strings_do_not_authorize_any_key(self):
        self.system()
        for extra in (dict(viewer_layer=True),dict(focus_gap="window_pair"),
                      dict(focus_gap="unverified_handler"),dict(app_layer=True)):
            with patch.dict(self.feed.state,extra):
                self.assertFalse(self.request())
        self.feed.state.pop("permission_window")
        self.feed.state.update(focus_gap="no_handler",trial_status="promo_visible")
        self.assertFalse(self.request())
        self.assertFalse(self.radio.ops or self.b.provider.requests)

    def test_timer_expires_during_decision_no_press_on_underlying_page(self):
        self.feed.state.update(dialog_scope=1,viewer_layer=True)
        self.phone._last=None
        self.switch(lambda:setattr(pub.vision.observe,"return_value",
                                  pub.replace(self.frame,controls=(),patches=(),sample=bytes([150])*384)))
        self.flow(decide("icon-1","ad"),tree=base.scene("公开列表"))
        self.assertFalse(self.radio.ops)
        self.assertEqual(self.s["events"][-1]["event"],"obstacle_changed")
