"""The private reply pre-focus step on a cast phone cannot use an Android shell."""
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock
from phoneflow.device import hid_ime
from phoneflow.device.hid_control import Controller,HidUnavailable
from phoneflow.device.ble_navigation import LinkError


def ready(decoder=True):
    p=SimpleNamespace(cast_only=True,owner_state=Mock(),owner_stamp=1,control=Mock(),
                      guard_call=Mock(),state=Mock(return_value={"decoder":decoder}))
    link=dict(keyboard="managed",pointer={},board_sha256="a"*64)
    p.hid=Controller(p,link)
    return p,link


class Product(TestCase):
    def test_decoder_is_available_without_transport_and_restore(self):
        p,link=ready()
        with hid_ime.selected_decoder(p,link) as changed:
            self.assertIs(changed,False)
        p.guard_call.assert_called_once_with(force=True)
        p.state.assert_called_once_with()


class Compatibility(TestCase):
    def test_cast_never_tries_to_restore_an_ime_on_error(self):
        p,link=ready()
        with self.assertRaisesRegex(RuntimeError,"unchanged"):
            with hid_ime.selected_decoder(p,link):raise RuntimeError("unchanged")

    def test_disabled_or_legacy_decoder_does_not_use_shell(self):
        for value in (False,None,1,"true"):
            p,link=ready(value)
            with self.assertRaisesRegex(HidUnavailable,"physical_ime_not_selected"):
                with hid_ime.selected_decoder(p,link):self.fail()


class Counterexamples(TestCase):
    def test_wrong_board_and_human_pause_stop_before_editor(self):
        p,link=ready()
        with self.assertRaisesRegex(LinkError,"wrong_board"):
            with hid_ime.selected_decoder(p,dict(link,board_sha256="x")):self.fail()
        p.owner_state.guard.side_effect=LinkError("human")
        with self.assertRaisesRegex(LinkError,"human"):
            with hid_ime.selected_decoder(p,link):self.fail()
        p.state.assert_not_called()
