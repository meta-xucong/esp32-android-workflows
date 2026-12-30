import unittest
from unittest.mock import Mock,patch
from xml.etree import ElementTree as ET

from phoneflow.adapters import douyin_private_media as lib,hid_navigation as hn
from phoneflow.publishing import TargetUnavailable
from test_social_private_native import n


def buttons():
    p=lib.PACKAGE
    tree=ET.Element("hierarchy")
    root=n(tree,p,"android.widget.FrameLayout","[0,0][1080,2400]")
    ed=n(root,p,"android.widget.EditText","[143,2251][695,2372]")
    for i,tag in enumerate(("语音","表情","更多面板")):
        x=695+i*121
        btn=n(root,p,"android.widget.Button",f"[{x},2251][{x+121},2372]",click=True)
        b=f"[{x+16},2267][{x+104},2355]"
        frame=n(btn,p,"android.widget.FrameLayout",b)
        n(frame,p,"android.widget.ImageView",b,desc=tag)
    return tree,ed,root[2]


def handoff(cast=True):
    p=Mock(cast_only=cast,_hid_modal_hint=False)
    ctrl=Mock(package=lib.PACKAGE,link={"pointer":{"step":5}})
    ctrl.display.return_value.width=1080
    ctrl.display.return_value.height=2400
    return p,ctrl


class Product(unittest.TestCase):
    def test_touch_labelled_icon_inside_one_button(self):
        t,ed,btn=buttons()
        self.assertEqual(lib._sticker_toolbar(t,ed,{"表情"}),(876,2311))

    def test_cast_handoff_uses_one_drag(self):
        p,c=handoff()
        with patch.object(hn,"controller",return_value=c):hn.park_inbox(p,"douyin",idle_private=True)
        p.key.assert_not_called()
        c.pointer.assert_called_once_with("drag",540,2399,end=(540,1272),ms=305)


class Compatibility(unittest.TestCase):
    def test_direct_button(self):
        t,ed,btn=buttons()
        btn.clear()
        n(t.find("node"),lib.PACKAGE,"android.widget.Button","[816,2251][937,2372]",desc="表情包",click=True)
        self.assertEqual(lib._sticker_toolbar(t,ed,{"表情","表情包"}),(876,2311))

    def test_other_transport_still_uses_home(self):
        p,c=handoff(False)
        with patch.object(hn,"controller",return_value=c):hn.park_inbox(p,"douyin",idle_private=True)
        p.key.assert_called_once_with("HOME")
        c.pointer.assert_not_called()


class Counterexamples(unittest.TestCase):
    def test_other_target_or_invalid_shape(self):
        for attr,val in (("enabled","false"),("package","other"),("bounds","[30,0][980,2399]"),
                         ("text","相册"),("clickable","false")):
            t,ed,btn=buttons()
            btn.set(attr,val)
            self.assertIsNone(lib._sticker_toolbar(t,ed,{"表情"}))
        t,ed,btn=buttons()
        t.find("node")[3][0][0].set("content-desc","表情")
        with self.assertRaises(TargetUnavailable):lib._sticker_toolbar(t,ed,{"表情"})

    def test_not_a_drag_if_dialog_or_other_package(self):
        for prop in ("dialog","other"):
            p,c=handoff()
            if prop=="dialog":p._hid_modal_hint=True
            else:c.package="other"
            with patch.object(hn,"controller",return_value=c),self.assertRaises(hn.HidUnavailable):
                hn.park_inbox(p,"douyin",idle_private=True)
            c.pointer.assert_not_called()
            p.key.assert_not_called()
