"""Synthetic Windows OCR geometry, usable without WinRT or a phone."""
import unittest
from unittest.mock import Mock, call, patch

from phoneflow.adapters.wechat_ocr import contact_rows, search
from phoneflow.adapters.wechat_dialog import select
from phoneflow.publishing import TargetUnavailable


class OCRTests(unittest.TestCase):
    def test_frequent_item_needs_contact_badge_and_never_searches_chat_snippets(self):
        labels = [("最常使用", (135, 379)), ("群聊", (93, 720)), ("聊天记录", (132, 1256))]
        for badge in ("联系人", "群聊", "好友"):
            read = Mock(side_effect=[labels + [(badge, (270, 571))], [("Demo_x", (311, 530))]])
            rows, hidden = contact_rows("Demo_x", 1216, 2688, read)
            self.assertEqual([c.name for c in rows], ["Demo_x"] if badge == "联系人" else [])
            self.assertFalse(hidden)
            self.assertEqual(read.call_count, 2)
            region, lang = read.call_args.args
            self.assertEqual(lang, "en-US")
            self.assertLessEqual(sum(region[1::2]) * 2688, 720.01)

    def test_spaces_are_never_accepted_as_underscores(self):
        for second in ("Demo x", "Demo_x"):
            read = Mock(side_effect=[[("联系人", (115, 379)), ("群聊", (93, 720))],
                                     [("Demo x", (312, 528))], [(second, (312, 530))]])
            rows, _ = contact_rows("Demo_x", 1216, 2688, read)
            self.assertEqual(len(rows), int(second == "Demo_x"))

    def test_hidden_or_duplicate_contacts_do_not_open(self):
        for multiple in (True, False):
            boundary = "群聊" if multiple else "更多联系人"
            read = Mock(side_effect=[[("联系人", (110, 350)), (boundary, (101, 960))],
                                     [("Demo_x", (311, 530))] * (2 if multiple else 1)])
            rows, hidden = contact_rows("Demo_x", 1216, 2688, read)
            self.assertIsNone(select(rows, hidden, "Demo_x", "contact")[1])

    def test_shifted_punctuation_is_separated_and_no_submit_key(self):
        phone = Mock()
        phone.control.remaining.return_value = 12
        phone.capture.return_value = bytes(16) + (1216).to_bytes(4) + (2688).to_bytes(4)
        local = Mock()
        local.locations.side_effect = [[("微信", (606, 178))], [("Demo_x", (310, 210))], [("联系人", (113, 379)), ("群聊", (91, 720))],
                                       [("Demo_x", (311, 535))]]
        with patch.dict("sys.modules", {"phoneflow.device.windows_ocr": local}):
            rows, _ = search(phone, "Demo_x", "contact", {"search_shift": True})
            self.assertEqual(rows[0].point, (311, 535))
            self.assertEqual(phone.text.call_args_list, [call("Demo"), call("_"), call("x")])
            phone.key.assert_not_called()
            self.assertEqual(phone.capture.call_count, 2)
            for kind, target in (("group", "demo"), ("contact", "中文"), ("contact", "x\ny")):
                with self.assertRaises(TargetUnavailable):
                    search(phone, target, kind, {})
            self.assertEqual(phone.capture.call_count, 2)

    def test_wrong_query_retries_once_instead_of_accepting_wrong_contact(self):
        phone=Mock();phone.control.remaining.return_value=30
        phone.capture.return_value=bytes(16)+(1216).to_bytes(4)+(2688).to_bytes(4)
        local=Mock();local.locations.side_effect=[[("微信",(606,178))],[("D_emo",(320,210))],[("Demo_x",(310,210))],[("联系人",(113,379)),("群聊",(91,720))],[("Demo_x",(311,535))]]
        with patch.dict("sys.modules",{"phoneflow.device.windows_ocr":local}):
            rows,_=search(phone,"Demo_x","contact",{"search_shift":True})
        self.assertEqual(rows[0].name,"Demo_x")
        phone.key.assert_called_once_with("SHIFT_LEFT")
        self.assertEqual(phone.text.call_count,6)
        self.assertEqual(phone.capture.call_count,3)


    def test_search_from_verified_native_chat_returns_to_main_once(self):
        from phoneflow.device.android import LayoutUnavailable
        phone=Mock();phone.control.remaining.return_value=30;phone.keyboard_visible.return_value=False
        phone.focused_component.return_value=(b"0",b"com.tencent.mm.ui.chatting.variants.ChattingMainUI")
        png=bytes(16)+(1216).to_bytes(4)+(2688).to_bytes(4)
        phone.capture.side_effect=[LayoutUnavailable(),png,png,png]
        local=Mock();local.locations.side_effect=[[],[("微信",(606,178))],[("Demo_x",(310,210))],[("联系人",(113,379)),("群聊",(91,720))],[("Demo_x",(311,535))]]
        with patch.dict("sys.modules",{"phoneflow.device.windows_ocr":local}):
            rows,_=search(phone,"Demo_x","contact",{})
        self.assertEqual(rows[0].name,"Demo_x")
        phone.key.assert_called_once_with("BACK");phone.start.assert_not_called()
