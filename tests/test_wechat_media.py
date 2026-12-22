import unittest
from pathlib import Path
from unittest.mock import Mock,patch
from tempfile import TemporaryDirectory
from phoneflow.assistant import wechat_media as media,model
from phoneflow.device.android import LayoutUnavailable
from phoneflow.device.commands import Control
from phoneflow.console.catalog import RequestError

def text(role,value):return {"speaker":role,"text":value}
def image(role="customer"):return {"speaker":role,"type":"image","text":None}


class MediaTests(unittest.TestCase):
    def setUp(self):
        self.current={"messages":[image("operator"),text("customer","test"),image()],
                      "current_view_start":0,"current_turn_start":1,"unclassified_lines":0}

    def test_unique_current_visible_customer_thumbnail_only(self):
        self.assertEqual(media.image_index(self.current),2)
        self.assertIsNone(media.image_index({**self.current,"messages":self.current["messages"]+[image()]}))
        self.assertIsNone(media.image_index({**self.current,"unclassified_lines":1}))
        self.assertIsNone(media.image_index({**self.current,"messages":[image(),text("operator","done"),text("customer","new")]}))
        self.assertIsNone(media.image_index({**self.current,"current_view_start":3}))

    def test_old_unreadable_bubble_does_not_block_unique_current_image(self):
        unknown={"speaker":"customer","type":"unreadable","text":None}
        rows=[unknown,text("operator","done"),text("customer","new"),image()]
        record={"messages":rows,"unclassified_lines":1}
        self.assertEqual(media.image_index(record),3)
        self.assertIsNone(media.image_index({**record,"unclassified_lines":2}))
        self.assertIsNone(media.image_index({"messages":[text("operator","done"),unknown,image()],"unclassified_lines":1}))
        from phoneflow.assistant.wechat_reply import customer_text_ready
        self.assertFalse(customer_text_ready(record))

    def test_content_match_rejects_flat_or_different_images(self):
        w,h=120,240
        def pattern(invert=False,flat=False):
            out=bytearray()
            for y in range(h):
                for x in range(w):
                    v=128 if flat else 45+((x//14+y//21)%4)*55
                    if invert:v=255-v
                    out.extend((v,v,v,255))
            return bytes(out)
        rect=(0,0,w,h)
        self.assertTrue(media.same_preview(w,pattern(),rect,w,pattern(),rect))
        self.assertFalse(media.same_preview(w,pattern(),rect,w,pattern(invert=True),rect))
        self.assertFalse(media.same_preview(w,pattern(flat=True),rect,w,pattern(flat=True),rect))
        self.assertFalse(media.same_preview(w,pattern(),rect,w,pattern(),(0,0,w,100)))

    def test_native_viewer_load_transition_keeps_one_tap_and_restores_chat(self):
        import sys
        from types import SimpleNamespace
        phone=Mock();phone.control=Control();phone.focused_component.return_value=(b"0",b"Wechat")
        phone.capture.side_effect=[b"loading",b"image",b"chat"]
        jpeg=b"\xff\xd8high"
        codec=SimpleNamespace(pixels=Mock(return_value=(120,240,b"pixels")),
            locations=Mock(return_value=[("test",(1,1))]),region_jpeg=Mock(return_value=jpeg))
        with patch.dict(sys.modules,{"phoneflow.device.windows_ocr":codec}), \
             patch.object(media,"viewer_bounds",return_value=(0,0,120,240)), \
             patch.object(media,"same_preview",side_effect=[False,True]):
            self.assertEqual(media.opened_image(phone,120,240,b"tile",(10,10,60,100),"test"),jpeg)
        phone.tap.assert_called_once_with(35,55)
        phone.key.assert_called_once_with("BACK")
        self.assertEqual(phone.capture.call_count,3)
        self.assertTrue(codec.region_jpeg.call_args.kwargs["detailed"])

    def test_unknown_same_activity_not_assumed_to_be_viewer(self):
        import sys
        from types import SimpleNamespace
        phone=Mock();phone.control=Control();phone.focused_component.return_value=(b"0",b"Wechat")
        phone.capture.return_value=b"unrecognized"
        codec=SimpleNamespace(pixels=Mock(return_value=(120,240,b"pixels")),locations=Mock(return_value=[]),
                              region_jpeg=Mock())
        with patch.dict(sys.modules,{"phoneflow.device.windows_ocr":codec}), \
             patch.object(media,"viewer_bounds",return_value=(0,0,120,240)), \
             patch.object(media,"same_preview",return_value=False):
            with self.assertRaises(LayoutUnavailable):media.opened_image(phone,120,240,b"tile",(10,10,60,100),"test")
        phone.tap.assert_called_once();phone.key.assert_not_called();codec.region_jpeg.assert_not_called()

    def test_capture_only_exact_visible_chat_and_crop(self):
        phone=Mock();phone.control=Control()
        encoder=Mock(return_value=b"\xff\xd8test")
        boxes=[("operator",200,300,"image"),("customer",350,400,None),("customer",450,600,"image")]
        def read(*args,**kw):
            kw["latest_view"](400,800,b"pixels",self.current["messages"],0,boxes)
            return {"messages":self.current["messages"]}
        with patch.object(media.wechat_context_visual,"read",side_effect=read):
            i,visual,detail=media.capture(phone,None,None,"main","test",{},self.current,encoder=encoder)
        self.assertEqual(i,2);self.assertEqual(detail,"thumbnail");self.assertTrue(visual.startswith("data:image/jpeg;base64,"))
        self.assertEqual(encoder.call_args.args[3],(56,450,308,601))
        def stale(*args,**kw):
            kw["latest_view"](400,800,b"pixels",[text("customer","changed"),image()],0,boxes)
        encoder.reset_mock()
        with patch.object(media.wechat_context_visual,"read",side_effect=stale):
            with self.assertRaises(LayoutUnavailable):media.capture(phone,None,None,"main","test",{},self.current,encoder=encoder)
        encoder.assert_not_called()

    def test_one_shot_opt_in_preserves_draft_and_never_submits(self):
        from phoneflow.adapters import wechat_inbox as store
        from phoneflow.console import one_shot,wechat_inbox as wx
        from console_device import fixture_phone
        with TemporaryDirectory() as tmp:
            work=Path(tmp);app,_=fixture_phone(self,work)
            body={"device":"test","name":"fixture","confirmed":True}
            wx.save(app,{"device":"test","names":["fixture"]})
            ident,account,name=wx.selected(app,body)
            revision=store.store_context(work,ident,account,name,self.current)
            body.update(revision=revision,expected_draft=store.get_context(work,ident,account,name)["draft"])
            cfg={"endpoint":"local://harness","provider":"harness","model":"fixture","allow_private":True}
            model.save_settings(work,cfg)
            provider=Mock();provider.complete.return_value={"items":[{"number":1,"text":"test image suggestion","reply_kind":"clarification"}]}
            with patch.object(model,"create_provider",return_value=provider),patch.object(wx,"capture_thumbnail",return_value=(2,"data:image/jpeg;base64,ZmFrZQ==","viewer")) as capture:
                one_shot.generate(app,body,private=True);capture.assert_not_called()
                req=provider.complete.call_args.args[0];self.assertNotIn("image",req)
                result=one_shot.generate(app,{**body,"inspect_image":True},private=True)
                self.assertEqual(result["text"],"test image suggestion")
                self.assertEqual(result["image_preview"],"viewer")
                req=provider.complete.call_args.args[0];self.assertIn("image",req)
                self.assertEqual(req["items"][0]["visual_preview_message_index"],2)
                self.assertEqual(req["items"][0]["visual_preview_resolution"],"viewer")
                self.assertEqual(store.get_context(work,ident,account,name)["draft"],body["expected_draft"])
                self.assertIsNone(wx.submission(app,ident,account,name,revision))
                self.assertEqual(capture.call_count,1)
                model.save_settings(work,{**cfg,"allow_private":False})
                with self.assertRaises(RequestError):one_shot.generate(app,{**body,"inspect_image":True},private=True)
                self.assertEqual(capture.call_count,1)

    def test_real_http_sends_image_only_in_multimodal_content(self):
        import json,time
        from threading import Thread
        from http.server import ThreadingHTTPServer,BaseHTTPRequestHandler
        seen=[]
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*args):pass
            def do_POST(self):
                seen.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
                data=json.dumps({"choices":[{"message":{"content":json.dumps({"items":[{"number":1,"text":"draft"}]})}}]}).encode()
                self.send_response(200);self.send_header("Content-Length",str(len(data)));self.end_headers();self.wfile.write(data)
        with ThreadingHTTPServer(("127.0.0.1",0),Handler) as server:
            thread=Thread(target=server.serve_forever,daemon=True);thread.start()
            try:
                cfg=model.settings({"endpoint":f"http://127.0.0.1:{server.server_port}","model":"fixture","allow_private":True})
                req={"phase":"wechat","private":True,"items":[{"number":1,"visual_preview_message_index":0}],"image":"data:image/jpeg;base64,ZmFrZQ=="}
                self.assertEqual(model.OpenAIModel(cfg).complete(req,time.monotonic()+5)["items"][0]["text"],"draft")
                content=seen[0]["messages"][1]["content"]
                self.assertNotIn("image",json.loads(content[0]["text"]))
                self.assertEqual(content[1]["image_url"]["url"],req["image"])
            finally:server.shutdown();thread.join(2)

if __name__=="__main__":unittest.main()
