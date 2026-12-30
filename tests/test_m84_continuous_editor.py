import unittest
from unittest.mock import Mock, patch
from xml.etree import ElementTree as ET
from phoneflow import social_media_reply as media
from phoneflow.publishing import TargetUnavailable
from test_m83_cast_composer import hint
from test_social_media_reply import n, OP, TEXT, TARGET, DOUYIN


class Cases(unittest.TestCase):
    def exercise(self,case):
        pkg=DOUYIN.package
        tree=ET.Element("hierarchy")
        root=n(tree,pkg,"android.widget.FrameLayout","[0,0][1216,2688]")
        field=hint(n(root,pkg,"android.widget.EditText","[100,2527][799,2658]","msg_et",""))
        n(root,pkg,"android.widget.Button","[1020,2527][1170,2658]",text="发送",click=True)
        phone=Mock(cast_only=True)
        phone.hid.link={"keyboard":"phoneflow"}
        phone.keyboard_visible.return_value=False
        phone.layout.return_value=tree
        rows=[TEXT,dict(OP,actor="operator",kind="image" if case=="photo" else "text")]
        snap=media.signature(rows)
        selected=media.Selected(TARGET,snap,1,snap[-1][1],snap[-1][2])
        def write(*,verified_field):
            self.assertIs(verified_field,field)
            field.attrib.update(text="second",**{"showing-hint-text":"false"})
        writer=Mock(side_effect=write)
        if case=="edit":field.attrib.update(text="manual",**{"showing-hint-text":"false"})
        if case=="new":rows.append(TEXT)
        if case=="old":phone.cast_only=False
        with patch.object(media,"observed_rows",return_value=(rows,field)), \
             patch("phoneflow.device.hid_control.controller",return_value=phone.hid), \
             patch("phoneflow.device.text_input.prepare_text",return_value=writer):
            def run():
                return media.prepare_reply(phone,"douyin",selected,"second",verify_identity=lambda _:"same",
                    conversation_ref="same",evidence={},previous_bubble=snap[-1] if case!="missing" else None)
            if case in ("text","photo"):
                send=run()
                phone.tap.assert_not_called()
                send()
                writer.assert_called_once()
                phone.tap.assert_called_once()
            else:
                with self.assertRaises(TargetUnavailable):run()
                writer.assert_not_called()
                phone.tap.assert_not_called()


class Product(Cases):
    def test_second_text(self):self.exercise("text")


class Compatibility(Cases):
    def test_after_photo(self):self.exercise("photo")
    def test_legacy_device(self):self.exercise("old")


class Counterexamples(Cases):
    def test_missing_receipt_manual_draft_and_new_message(self):
        for case in ("missing","new","edit"):
            with self.subTest(case=case):self.exercise(case)
