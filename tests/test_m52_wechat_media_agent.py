"""Actual shared Commander, scheduler and native WeChat attachment contracts; fake phone only."""
import base64
import json
import time
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock,patch
import test_m52_wechat_agent as fixtures
from test_m52_orchestrator import Provider,decision
from phoneflow.assistant import wechat_agent_media as m,model,scheduler,wechat_watch
from phoneflow.adapters import wechat_inbox as wx
from phoneflow.device.android import LayoutUnavailable
from phoneflow.device.commands import PhoneOwnerActive
from phoneflow.publishing import TargetUnavailable

JPEG="data:image/jpeg;base64,"+base64.b64encode(b"\xff\xd8synthetic-original\xff\xd9").decode()
OTHER="data:image/jpeg;base64,"+base64.b64encode(b"\xff\xd8different-original\xff\xd9").decode()


def source(kind):
    row={"speaker":"customer","type":kind,"text":""}
    if kind=="voice":row.update(transcript="native phrase",duration_seconds=3)
    if kind=="file":row.update(filename="test.pdf")
    if kind=="video":row.update(duration_seconds=12)
    return {"messages":[row],"unclassified_lines":0,"current_view_start":0}


def native(kind,index=0,*,partial=False):
    if kind=="image":return index,JPEG,"thumbnail" if partial else "viewer"
    if kind=="voice":return index,{"kind":"native_voice_transcript","text":"native phrase","new_conversion":False}
    if kind=="video":return index,{"coverage":"verified_timed_samples","duration_seconds":12,"frame_positions":[1,4],"frames":[JPEG,OTHER],"poster_digest":"a"*64,"visual_complete":False,"audio_coverage":"unavailable"}
    return index,{"kind":"file_preview","filename":"test.pdf","coverage":"partial_visible_excerpt" if partial else "all_numbered_pages",
                  "pages":[{"number":1,"text":"original document"}],"total_pages":1,"missing_pages":[],"truncated_text_pages":[]}


def agent_draft(req,text="verified reply",clarification=False):
    return decision(req,("conversation.draft",{"text":text,"grounded":False,"clarification":clarification,"auto_eligible":True}))


class AgentMediaTests(TestCase):
    def fixture(self,root,st,kind,*,partial=False,ready=lambda:True):
        sch,p,clock,flags,reads,sent,identity=fixtures.WechatAgentTests.fixture(self,root,st,source(kind),ready=ready)
        reader=st.enter_context(patch.object(m.READERS[kind],"capture",return_value=native(kind,partial=partial)))
        def captured(sch,run,stop,name,current,index):
            return m.capture_on_phone(Mock(),Mock(),Mock(),identity[1],name,{},current,index)
        cap=st.enter_context(patch.object(m,"capture",side_effect=captured))
        receipts=[]
        def send(sch,run,name,revision,text,stop,seconds):
            receipts.extend(wx.draft_media_receipts(root,*identity,revision) or [])
            sent.append(text);wx.finish(root,*identity,revision,"submitted")
            return "submitted"
        st.enter_context(patch.object(wechat_watch,"send_approved",side_effect=send))
        return sch,p,clock,flags,sent,identity,reader,cap,receipts

    def test_image_voice_document_use_native_selection_and_same_occurrence(self):
        for kind in ("image","voice","file"):
            with self.subTest(kind=kind),TemporaryDirectory() as d,ExitStack() as st:
                root=Path(d);sch,p,clock,flags,sent,identity,reader,cap,receipts=self.fixture(root,st,kind)
                def select(req):
                    self.assertEqual(req["context"]["available_attachments"][0]["index"],0)
                    return decision(req,("wechat.attachment.inspect",{"index":0}))
                def vision(req):
                    self.assertEqual(req["purpose"],"image_observation")
                    self.assertEqual(req["image"],JPEG)
                    self.assertEqual(req["private_scope"],"wechat")
                    return {"items":[{"number":1,"text":"clear original image"}]}
                def finish(req):
                    self.assertNotIn("data:image/jpeg",json.dumps(req))
                    self.assertIn({"image":"clear original image","voice":"native phrase","file":"original document"}[kind],str(req["last_result"]))
                    return agent_draft(req)
                provider=Provider(select,*([vision] if kind=="image" else []),finish)
                result=sch.tick(lambda _:provider)
                self.assertEqual(sent,["verified reply"],result)
                self.assertEqual(reader.call_count,1);self.assertEqual(reader.call_args.kwargs["selected"],0)
                self.assertIs(reader.call_args.kwargs["list_only"],True);self.assertEqual(cap.call_count,1)
                self.assertEqual(sch.get(p["id"])["last"]["used_calls"],3 if kind=="image" else 2)
                self.assertEqual(sch.get(p["id"])["last"]["used_items"],1)
                self.assertEqual(len(receipts),1)
                self.assertEqual(receipts[0]["kind"],kind)
                self.assertNotIn("data:image/jpeg",json.dumps(receipts))
                self.assertEqual(sch.get(p["id"])["send_status"],{"submitted":1})

    def test_thumbnail_partial_document_hold_substantive_reply(self):
        for kind in ("image","file"):
            with self.subTest(kind=kind),TemporaryDirectory() as d,ExitStack() as st:
                root=Path(d);sch,p,clock,flags,sent,identity,reader,cap,receipts=self.fixture(root,st,kind,partial=True)
                provider=Provider(lambda req:decision(req,("wechat.attachment.inspect",{"index":0})),
                    *([lambda req:{"items":[{"number":1,"text":"thumbnail only"}]}] if kind=="image" else []),
                    lambda req:agent_draft(req))
                result=sch.tick(lambda _:provider)
                self.assertEqual(sent,[],result)
                self.assertEqual(sch.get(p["id"])["sent_attempts"],0)
                self.assertEqual(wx.get_context(root,*identity)["draft"],"verified reply")

    def test_invalid_index_and_repeated_index_do_not_read_again(self):
        with TemporaryDirectory() as d,ExitStack() as st:
            root=Path(d);sch,p,clock,flags,sent,identity,reader,cap,receipts=self.fixture(root,st,"image")
            provider=Provider(lambda req:decision(req,("wechat.attachment.inspect",{"index":8})),
                lambda req:decision(req,("wechat.attachment.inspect",{"index":0})),
                lambda req:{"items":[{"number":1,"text":"original"}]},
                lambda req:decision(req,("wechat.attachment.inspect",{"index":0})),
                lambda req:agent_draft(req))
            result=sch.tick(lambda _:provider)
            self.assertEqual(sent,["verified reply"],result)
            self.assertEqual(cap.call_count,1);self.assertEqual(reader.call_count,1)
            self.assertEqual(sch.get(p["id"])["last"]["used_calls"],5)
            self.assertEqual(len(receipts),1)

    def test_owner_activity_aborts_attachment_before_draft(self):
        with TemporaryDirectory() as d,ExitStack() as st:
            root=Path(d);sch,p,clock,flags,sent,identity,reader,cap,receipts=self.fixture(root,st,"file")
            cap.side_effect=PhoneOwnerActive()
            provider=Provider(lambda req:decision(req,("wechat.attachment.inspect",{"index":0})))
            result=sch.tick(lambda _:provider)
            self.assertEqual(sent,[],result)
            self.assertEqual(sch.get(p["id"])["sent_attempts"],0)
            self.assertFalse(wx.get_context(root,*identity).get("draft"))
            self.assertEqual(reader.call_count,0)

    def test_source_revision_changed_after_media_before_send_is_reconsidered(self):
        with TemporaryDirectory() as d,ExitStack() as st:
            root=Path(d);data=source("voice");data["messages"][0].pop("transcript")
            sch,p,clock,flags,reads,sent,identity=fixtures.WechatAgentTests.fixture(self,root,st,data)
            read=st.enter_context(patch.object(m.wechat_voice,"capture",return_value=(0,{"kind":"native_voice_transcript","text":"native phrase","new_conversion":True})))
            st.enter_context(patch.object(m,"capture",side_effect=lambda sch,run,stop,name,current,index:m.capture_on_phone(Mock(),Mock(),Mock(),identity[1],name,{},current,index)))
            attempts=[]
            def send(sch,run,name,revision,text,stop,seconds):
                attempts.append(revision)
                if len(attempts)==1:
                    # Native converter has now altered the actual transcript;
                    # native send rejects old revision before touching Send.
                    data["messages"][0]["transcript"]="native phrase"
                    wx.store_context(root,*identity,data)
                    read.return_value=(0,{"kind":"native_voice_transcript","text":"native phrase","new_conversion":False})
                    return "not_submitted"
                sent.append(text);wx.finish(root,*identity,revision,"submitted")
                return "submitted"
            st.enter_context(patch.object(wechat_watch,"send_approved",side_effect=send))
            lookup=lambda req:decision(req,("wechat.attachment.inspect",{"index":0}))
            provider=Provider(lookup,lambda req:agent_draft(req),lookup,lambda req:agent_draft(req))
            sch.tick(lambda _:provider)
            self.assertEqual(sent,[])
            clock[0]+=60
            result=sch.tick(lambda _:provider)
            self.assertEqual(sent,["verified reply"],result)
            self.assertEqual(len(set(attempts)),2)
            self.assertEqual(read.call_count,2)

    def test_invalid_vision_result_allows_safe_clarification(self):
        with TemporaryDirectory() as d,ExitStack() as st:
            root=Path(d);sch,p,clock,flags,sent,identity,reader,cap,receipts=self.fixture(root,st,"image")
            provider=Provider(lambda req:decision(req,("wechat.attachment.inspect",{"index":0})),
                lambda req:{"invalid":"not observation"},
                lambda req:agent_draft(req,"could you describe the image",True))
            result=sch.tick(lambda _:provider)
            self.assertEqual(sent,["could you describe the image"],result)
            self.assertEqual(receipts,[])
            self.assertEqual(sch.get(p["id"])["last"]["used_calls"],3)

    def test_real_loopback_model_image_observation_uses_actual_image_payload(self):
        from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
        from threading import Thread
        bodies=[]
        class Server(BaseHTTPRequestHandler):
            def do_POST(self):
                bodies.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
                reply=json.dumps({"choices":[{"message":{"content":json.dumps({"items":[{"number":1,"text":"visible image"}]})}}]}).encode()
                self.send_response(200);self.send_header("Content-Type","application/json");self.end_headers();self.wfile.write(reply)
            def log_message(self,*a):pass
        server=ThreadingHTTPServer(("127.0.0.1",0),Server);thread=Thread(target=server.serve_forever,daemon=True);thread.start()
        try:
            cfg=model.Settings("http://127.0.0.1:"+str(server.server_port)+"/v1/chat/completions","fake",allow_private=True)
            reply=model.OpenAIModel(cfg,key="").complete({"phase":"wechat","private":True,"private_scope":"wechat","purpose":"image_observation",
                "image":JPEG,"items":[{"number":1,"index":0,"coverage":"viewer"}]},time.monotonic()+10)
            self.assertEqual(reply["items"][0]["text"],"visible image")
            msg=bodies[0]["messages"]
            self.assertIn("Do not draft a customer reply",msg[0]["content"])
            self.assertEqual(msg[1]["content"][1]["image_url"]["url"],JPEG)
            self.assertNotIn("base64",msg[1]["content"][0]["text"])
        finally:
            server.shutdown();server.server_close();thread.join(2)

    def test_native_send_rechecks_media_and_invalidates_changed_source(self):
        for changed in (False,True):
            with self.subTest(changed=changed),TemporaryDirectory() as d,ExitStack() as st:
                root=Path(d);device,account,name="device","main","contact"
                settings={"profile":"main","search_mode":"windows_ocr","allowed_recipients":[name]}
                wx.save_scope(root,device,account,[name])
                wx.mark(root,device,account,{name:(1,"unread")})
                data=source("image")
                revision=wx.store_context(root,device,account,name,data)
                current=wx.get_context(root,device,account,name)
                reader=st.enter_context(patch.object(m.wechat_media,"capture",return_value=(0,JPEG,"viewer")))
                _,receipt=m.capture_on_phone(Mock(),Mock(),Mock(),account,name,settings,current,0)
                wx.save_draft(root,device,account,name,revision,"reply",[],auto_intent={"plan":"plan","epoch":1,"reply_kind":"general","media_receipts":[receipt]})
                reader.return_value=(0,OTHER if changed else JPEG,"viewer")
                dispatch=Mock();prepare=Mock(return_value=dispatch)
                ctx=SimpleNamespace(output_dir=root/".local"/"run")
                st.enter_context(patch("phoneflow.adapters.wechat_context_visual.read",return_value=data))
                action=wx.send_action(Mock(),Mock(),settings,device,prepare)
                if changed:
                    with self.assertRaises(TargetUnavailable):
                        action.execute(ctx,account=account,target=name,revision=revision,text="reply",list_only=True)
                    prepare.assert_not_called();dispatch.assert_not_called()
                    self.assertTrue(wx.get_context(root,device,account,name)["refresh_required"])
                else:
                    submit=action.execute(ctx,account=account,target=name,revision=revision,text="reply",list_only=True)
                    submit();dispatch.assert_called_once()
                self.assertEqual(reader.call_count,2)


    def test_video_samples_are_visible_evidence_not_complete_video_or_audio(self):
        with TemporaryDirectory() as d,ExitStack() as st:
            root=Path(d);sch,p,clock,flags,sent,identity,reader,cap,receipts=self.fixture(root,st,"video")
            def select(req):
                self.assertEqual(req["context"]["available_attachments"],[{"kind":"video","index":0,"duration_seconds":12}])
                return decision(req,("wechat.attachment.inspect",{"index":0}))
            def observe(req):
                self.assertEqual(req["purpose"],"video_observation")
                self.assertEqual(req["images"],[JPEG,OTHER])
                self.assertEqual([x["playback_position_seconds"] for x in req["items"]],[1,4])
                self.assertNotIn("audio",req)
                return {"items":[{"number":1,"text":"a cat appears"},{"number":2,"text":"cat knocks a cup"}]}
            def finish(req):
                evidence=req["last_result"][0]["evidence"]
                self.assertEqual(evidence["audio_coverage"],"unavailable")
                self.assertIs(evidence["visual_complete"],False)
                self.assertNotIn("frames",evidence)
                self.assertNotIn("data:image/jpeg",json.dumps(req))
                self.assertEqual(evidence["observations"][1]["visible"],"cat knocks a cup")
                return agent_draft(req,"this cat is chaos")
            provider=Provider(select,observe,finish)
            outcome=sch.tick(lambda _:provider)
            self.assertEqual(sent,["this cat is chaos"],outcome)
            self.assertEqual(sch.get(p["id"])["last"]["used_calls"],3)
            self.assertEqual(sch.get(p["id"])["last"]["used_items"],1)
            self.assertEqual(receipts[0]["kind"],"video")
            self.assertEqual(receipts[0]["digest"],"a"*64)
            self.assertIs(receipts[0]["complete"],False)
            cur=wx.get_context(root,*identity)
            self.assertFalse(m.valid_receipts(cur,[{**receipts[0],"complete":True}]))
            with patch.object(m.wechat_video,"verify_poster",return_value="a"*64) as verify,patch.object(m,"capture_on_phone",side_effect=AssertionError("never replay video")):
                self.assertTrue(m.verify_on_phone(Mock(),Mock(),Mock(),identity[1],identity[2],{},cur,receipts));verify.assert_called_once()
            with patch.object(m.wechat_video,"verify_poster",return_value="b"*64):
                self.assertFalse(m.verify_on_phone(Mock(),Mock(),Mock(),identity[1],identity[2],{},cur,receipts))

    def test_invalid_video_evidence_never_promotes_to_media_receipt(self):
        with TemporaryDirectory() as d,ExitStack() as st:
            root=Path(d);sch,p,clock,flags,sent,identity,reader,cap,receipts=self.fixture(root,st,"video")
            def corrupt(index=0):
                idx,data=native("video",index)
                return idx,{**data,"frame_positions":[1,1]}
            reader.return_value=corrupt()
            provider=Provider(lambda req:decision(req,("wechat.attachment.inspect",{"index":0})),
                              lambda req:agent_draft(req,"what part did you mean",True))
            result=sch.tick(lambda _:provider)
            self.assertEqual(sent,["what part did you mean"],result)
            self.assertEqual(receipts,[])
            self.assertEqual(sch.get(p["id"])["last"]["used_calls"],2)

    def test_loopback_video_transport_preserves_numbered_images_without_audio_claim(self):
        from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
        from threading import Thread
        bodies=[]
        class Server(BaseHTTPRequestHandler):
            def do_POST(self):
                bodies.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
                reply=json.dumps({"choices":[{"message":{"content":json.dumps({"items":[{"number":1,"text":"scene 1"},{"number":2,"text":"scene 2"}]})}}]}).encode()
                self.send_response(200);self.send_header("Content-Type","application/json");self.end_headers();self.wfile.write(reply)
            def log_message(self,*a):pass
        server=ThreadingHTTPServer(("127.0.0.1",0),Server);thread=Thread(target=server.serve_forever,daemon=True);thread.start()
        try:
            cfg=model.Settings("http://127.0.0.1:"+str(server.server_port)+"/v1/chat/completions","fake",allow_private=True)
            req={"phase":"wechat","private":True,"private_scope":"wechat","purpose":"video_observation",
                "images":[JPEG,OTHER],"items":[{"number":1,"playback_position_seconds":1},{"number":2,"playback_position_seconds":3}]}
            response=model.OpenAIModel(cfg,key="").complete(req,time.monotonic()+10)
            self.assertEqual(len(model.validate(response,"wechat",{1,2})),2)
            msgs=bodies[0]["messages"]
            self.assertIn("never complete video or audio",msgs[0]["content"])
            self.assertEqual([r["image_url"]["url"] for r in msgs[1]["content"] if "image_url" in r],[JPEG,OTHER])
            self.assertNotIn("base64",msgs[1]["content"][0]["text"])
        finally:server.shutdown();server.server_close();thread.join(2)


    def test_video_request_cannot_bypass_private_scope_even_as_public_probe(self):
        cfg=model.Settings("local://harness","test",provider="harness",allow_private=False)
        req={"phase":"wechat","purpose":"video_observation","images":[JPEG,OTHER],"items":[{"number":1},{"number":2}]}
        for partial in ({},{"private":False,"private_scope":"wechat"},{"private":True},{"private":True,"private_scope":"social"}):
            with self.assertRaises(model.ModelInvalid):model.authorize_request(cfg,{**req,**partial})
        with self.assertRaises(model.ModelUnavailable):
            model.authorize_request(cfg,{**req,"private":True,"private_scope":"wechat"})


    def test_dense_video_frames_split_into_shared_metered_batches(self):
        with TemporaryDirectory() as d,ExitStack() as st:
            root=Path(d);sch,p,clock,flags,sent,identity,reader,cap,receipts=self.fixture(root,st,"video")
            frame="data:image/jpeg;base64,"+base64.b64encode(b"\xff\xd8"+b"x"*39800).decode()
            _,data=native("video")
            reader.return_value=(0,{**data,"frames":[frame]*4,"frame_positions":[1,3,6,9]})
            def select(req):return decision(req,("wechat.attachment.inspect",{"index":0}))
            def observe(req):
                self.assertLessEqual(len(json.dumps(req).encode()),model.MAX_INPUT-4096)
                self.assertEqual(req["purpose"],"video_observation")
                return {"items":[{"number":i["number"],"text":"scene "+str(i["sample_index"])} for i in req["items"]]}
            def finish(req):
                evidence=req["last_result"][0]["evidence"]
                self.assertEqual([o["visible"] for o in evidence["observations"]],["scene 0","scene 1","scene 2","scene 3"])
                self.assertFalse(evidence["visual_complete"])
                return agent_draft(req,"visible scene")
            provider=Provider(select,observe,observe,finish)
            result=sch.tick(lambda _:provider)
            self.assertEqual(sent,["visible scene"],result)
            self.assertEqual(sch.get(p["id"])["last"]["used_calls"],4)
