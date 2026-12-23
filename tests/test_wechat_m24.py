import sys
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch
from phoneflow.adapters import wechat_message_meta as meta, wechat_context_visual as visual
from phoneflow.assistant import wechat_document as doc, wechat_voice as voice, wechat_media as media, wechat_reply as reply


def row(kind, **metadata):
    return {"speaker":"customer", "type":kind, "text":None, **metadata}


class M24Test(unittest.TestCase):
    def test_filename_exact_and_complete(self):
        self.assertEqual(meta.filename(["材料（1）·pdf"]),"材料(1).pdf")
        for bad in ["a...pdf", "x/y.pdf", "x\\y.pdf", "a.exe", "a…pdf"]:
            self.assertIsNone(meta.filename([bad]))
        self.assertIsNone(meta.filename(["a.pdf","b.pdf"]))
        self.assertFalse(meta.readable_file("a.zip"))
        self.assertEqual(meta.duration(["6″"]),6)
        self.assertIsNone(meta.duration(["6″","7″"]))

    def test_attachment_selection_is_unique_current_and_safe(self):
        rows=[row("file",filename="old.pdf"),{"speaker":"operator","type":"text","text":"ok"},row("voice"),row("file",filename="new.pdf")]
        self.assertEqual(media.attachment_index({"messages":rows},"file"),3)
        self.assertEqual(media.attachment_index({"messages":rows},"voice"),2)
        self.assertIsNone(media.attachment_index({"messages":rows+[row("file",filename="x.pdf")]},"file"))
        self.assertIsNone(media.attachment_index({"messages":[row("file",filename="archive.zip")]},"file"))
        self.assertIsNone(media.attachment_index({"messages":rows,"current_view_start":3},"voice"))

    def test_native_voice_cue_and_menu(self):
        self.assertEqual(voice.cue_point([(voice.CUE,(60,30))],100,25,35),(60,30))
        self.assertIsNone(voice.cue_point([(voice.CUE,(60,30)),(voice.CUE,(61,31))],100,25,35))
        self.assertIsNone(voice.convert_menu([(voice.CONVERT,(60,30))]))
        menu=[(word,(1,2)) for word in voice.MENU]
        self.assertEqual(voice.convert_menu(menu+[(voice.CONVERT,(60,30))]),(60,30))

    def test_existing_native_transcript_is_reused_no_gesture(self):
        r=row("voice",transcript="请总结文件")
        phone=Mock(); current={"messages":[r]}
        def read(*a,**k):
            k["latest_view"](100,200,b"",[r],0,[("customer",25,35,"voice")]);return {"messages":[r]}
        with patch.object(visual,"read",side_effect=read),patch.object(voice,"convert") as convert:
            index,evidence=voice.capture(phone,None,None,"a","test",{},current)
        self.assertEqual(index,0);self.assertEqual(evidence["text"],r["transcript"])
        self.assertFalse(evidence["new_conversion"]);convert.assert_not_called();phone.tap.assert_not_called()

    def test_voice_direct_cue_converts_without_playback(self):
        phone=Mock();phone.control.remaining.return_value=40;phone.focused_component.return_value=(b"same",b"chat")
        codec=SimpleNamespace(locations=Mock(return_value=[(voice.CUE,(60,30))]),pixels=Mock(return_value=(100,200,b"pixels")))
        result=[row("voice",transcript="native")]
        with patch.dict(sys.modules,{"phoneflow.device.windows_ocr":codec}),patch.object(voice,"current_chat",return_value=b"chat"),patch.object(visual,"extract",return_value=(result,0,[("customer",25,35,"voice")])):
            self.assertEqual(voice.convert(phone,100,200,b"",25,35,"test"),"native")
        phone.tap.assert_called_once_with(60,30);phone.swipe.assert_not_called()

    def test_page_footer_and_green_button(self):
        self.assertEqual(doc.page_markers([("1 / 6",(50,90)),("7/6",(50,90)),("2/6",(15,90))],100),[(1,6,90)])
        w,h=100,200; data=bytearray(bytes((0,0,0,255))*w*h)
        for y in range(120,137):
            for x in range(18,82):data[4*(w*y+x):4*(w*y+x)+4]=bytes((20,200,30,255))
        self.assertIsNotNone(doc.green_button(w,h,data))
        for y in range(150,165):
            for x in range(18,82):data[4*(w*y+x):4*(w*y+x)+4]=bytes((20,200,30,255))
        self.assertIsNone(doc.green_button(w,h,data))

    def test_numbered_page_coverage_and_truncation(self):
        phone=Mock();phone.control.remaining.return_value=80
        def locations(png,region,*args):
            if args[-1]=="en-US":return [(f"{png}/2",(50,135))]
            return [("x"*(4600 if png==1 else 40),(50,80))]
        codec=SimpleNamespace(locations=locations,pixels=Mock(return_value=(100,200,b"data")))
        with patch.dict(sys.modules,{"phoneflow.device.windows_ocr":codec}),patch.object(doc,"confirmed_view",side_effect=[1,2]),patch.object(doc,"white_bands",return_value=[(45,140)]):
            result=doc.collect_preview(phone)
        self.assertEqual(result["coverage"],"all_numbered_pages")
        self.assertEqual(result["truncated_text_pages"],[1]);self.assertEqual(len(result["pages"][0]["text"]),4500)
        with patch.dict(sys.modules,{"phoneflow.device.windows_ocr":codec}),patch.object(doc,"confirmed_view",return_value=1),patch.object(doc,"white_bands",return_value=[(45,140)]):
            result=doc.collect_preview(phone,max_screens=1)
        self.assertEqual(result["coverage"],"partial_visible_pages")

    def test_numbered_page_gap_triggers_bounded_reverse_scroll(self):
        phone=Mock();phone.control.remaining.return_value=80
        def locations(png,region,*args):
            if args[-1]=="en-US":return [(f"{png}/3",(50,135))]
            return [("真实可见正文"*20,(50,80))]
        codec=SimpleNamespace(locations=locations,pixels=Mock(return_value=(100,200,b"data")))
        with patch.dict(sys.modules,{"phoneflow.device.windows_ocr":codec}),patch.object(doc,"confirmed_view",side_effect=[1,3,2]),patch.object(doc,"white_bands",return_value=[(45,140)]):
            result=doc.collect_preview(phone)
        self.assertEqual([p["number"] for p in result["pages"]],[1,2,3]);self.assertEqual(result["missing_pages"],[])
        calls=phone.swipe.call_args_list;self.assertEqual(len(calls),2)
        self.assertGreater(calls[0].args[1],calls[0].args[3]);self.assertLess(calls[1].args[1],calls[1].args[3])
        phone.reset_mock();phone.control.remaining.return_value=80
        with patch.dict(sys.modules,{"phoneflow.device.windows_ocr":codec}),patch.object(doc,"confirmed_view",side_effect=[1,3,3,3,3]),patch.object(doc,"white_bands",return_value=[(45,140)]):
            result=doc.collect_preview(phone,max_screens=5)
        self.assertEqual(result["coverage"],"partial_visible_pages");self.assertEqual(result["missing_pages"],[2])
        self.assertEqual(sum(c.args[1]<c.args[3] for c in phone.swipe.call_args_list),2)

    def test_transcript_and_quote_attach_to_original(self):
        rows=[row("voice"),row("text",text="转写"),row("text",text="这是啥"),row("text",text="张三：旧链接")]
        boxes=[("customer",20,35,"voice"),("customer",36,50,"text"),("customer",80,91,"text"),("customer",92,108,"text")]
        with patch.object(visual,"avatar_at",return_value=False),patch.object(visual,"tone",side_effect=[(44,44,44),(44,44,44),(44,44,44),(36,36,36)]):
            out,_,_=visual.attach_supplements(100,200,b"",rows,boxes,0)
        self.assertEqual(len(out),2); self.assertEqual(out[0]["transcript"],"转写");self.assertEqual(out[1]["quote_text"],"张三：旧链接")
        request,_=reply.build_request({"messages":out},{})
        self.assertEqual(request["items"][0]["messages"][1]["quoted_reference"],"张三：旧链接")
        self.assertFalse(reply.customer_text_ready({"messages":out}))
