"""Private task handoff when Android HOME produced overview instead."""
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock,patch
from phoneflow.device import hid_launcher as launcher
from phoneflow.device.hid_control import HidUnavailable
from test_m56_public import DISPLAY, XHS, DY, overview_tree, UI, ET

HOME=("org.fixture.home","org.fixture.home.Home")


class Fixture(TestCase):
    def setUp(self):
        self.ph=SimpleNamespace(owner_package=XHS,_social_private=True,_hid_modal_hint=False,
            keyboard_visible=Mock(return_value=False),layout=Mock(return_value=overview_tree()),pause=Mock())
        self.hid=Mock(phone=self.ph,package=XHS)
        self.hid.display.return_value=DISPLAY
        self.enterContext(patch.object(launcher.obs,"foreground",return_value=HOME))

    def start(self):launcher.find(self.hid,XHS,HOME)


class Product(Fixture):
    def test_front_card_has_priority(self):
        self.start()
        self.hid.run.assert_called_once_with((DISPLAY.gesture("tap",540,1190),),_origin=HOME)


class Compatibility(Fixture):
    def test_no_target_returns_to_launcher_then_finds_icon(self):
        self.ph.layout.side_effect=[overview_tree("其他应用"),ET.fromstring(UI.format(HOME[0]).replace("搜索","小红书"))]
        self.start()
        self.assertEqual([r.args[0][0].name for r in self.hid.run.call_args_list],["drag","tap"])


class Counterexamples(Fixture):
    def test_different_app_or_input_never_selects_card(self):
        for owner,ime,private in [(DY,False,True),(XHS,True,True),(XHS,False,False)]:
            self.ph.owner_package=owner
            self.ph.keyboard_visible.return_value=ime
            self.ph._social_private=private
            with self.assertRaises(HidUnavailable):self.start()
        self.hid.run.assert_not_called()

    def test_stuck_overview_does_not_repeat_gesture(self):
        self.ph.layout.return_value=overview_tree("其他应用")
        with self.assertRaises(HidUnavailable):self.start()
        self.hid.run.assert_called_once()
