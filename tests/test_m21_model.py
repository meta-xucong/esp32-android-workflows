import json
import time
import unittest
from http.server import ThreadingHTTPServer,BaseHTTPRequestHandler
from threading import Thread
from phoneflow.assistant import model

class ModelTests(unittest.TestCase):
    def test_loopback_real_protocol_and_privacy(self):
        requests=[]
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*args):pass
            def do_POST(self):
                obj=json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                requests.append(obj)
                out=json.dumps({"choices":[{"message":{"content":json.dumps({"items":[{"number":1,"choice":"skip","reason":"无关"}]})}}]}).encode()
                self.send_response(200);self.send_header("Content-Length",str(len(out)));self.end_headers();self.wfile.write(out)
        server=ThreadingHTTPServer(("127.0.0.1",0),Handler)
        thread=Thread(target=server.serve_forever,daemon=True);thread.start()
        try:
            cfg=model.settings({"endpoint":f"http://127.0.0.1:{server.server_port}/v1/chat/completions","model":"fake"})
            adapter=model.OpenAIModel(cfg,key="")
            self.assertRaises(model.ModelUnavailable,adapter.complete,{"private":True},time.monotonic()+3)
            self.assertEqual(requests,[])
            r=adapter.complete({"phase":"discover","private":False,"items":[{"number":1}]},time.monotonic()+5)
            self.assertEqual(model.validate(r,"discover",{1})[0]["choice"],"skip")
            self.assertEqual(requests[0]["model"],"fake")
            self.assertFalse(requests[0]["stream"])
        finally:server.shutdown();server.server_close();thread.join(1)

    def test_validation_rejects_actions_and_remote_plaintext(self):
        with self.assertRaises(ValueError):model.settings({"endpoint":"http://example.com/v1/chat/completions","model":"test"})
        with self.assertRaises(model.ModelInvalid):model.validate({"items":[{"number":1,"text":"草稿","permit":"yes"}]},"draft",{1})
        with self.assertRaises(model.ModelInvalid):model.validate({"items":[{"number":1,"text":"草稿"}]},"draft",{1,2})


class ConnectionProbeTests(unittest.TestCase):
    def setUp(self):
        self.requests=[];seen=self.requests
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*args):pass
            def do_POST(self):
                obj=json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                seen.append((self.path,obj))
                kind=self.path.split("/")[1]
                if kind.isdigit():status=int(kind);body=b"SENSITIVE_PROVIDER_BODY"
                elif kind=="redirect":
                    self.send_response(302);self.send_header("Location","/ok/chat/completions");self.end_headers();return
                elif kind=="invalid":status=200;body=b"invalid"
                else:
                    status=200;decision={"items":[{"number":1,"text":"你好"}]} if kind=="ok" else {"items":[{"number":2,"text":"wrong"}]}
                    body=json.dumps({"choices":[{"message":{"content":json.dumps(decision)}}]}).encode()
                self.send_response(status);self.send_header("Content-Length",str(len(body)));self.end_headers();self.wfile.write(body)
        self.server=ThreadingHTTPServer(("127.0.0.1",0),Handler)
        self.thread=Thread(target=self.server.serve_forever,daemon=True);self.thread.start()
        self.addCleanup(self.server.server_close);self.addCleanup(self.thread.join,3);self.addCleanup(self.server.shutdown)
    def configuration(self,kind="ok"):
        return {"endpoint":f"http://127.0.0.1:{self.server.server_port}/{kind}/chat/completions","model":"fixture","allow_private":True}
    def test_probe_real_protocol_returns_only_safe_categorization(self):
        cases={"ok":"ok","401":"auth","403":"auth","402":"quota","404":"not_found","408":"timeout","429":"rate_limit","503":"upstream","422":"request","invalid":"invalid","wrong":"invalid","redirect":"redirect"}
        for kind,expected in cases.items():
            with self.subTest(kind=kind):
                before=len(self.requests);result=model.probe(model.settings(self.configuration(kind)))
                self.assertEqual(result["code"],expected);self.assertEqual(result["ok"],expected=="ok")
                self.assertEqual(len(self.requests),before+1);self.assertNotIn("SENSITIVE_PROVIDER_BODY",str(result))
                self.assertGreaterEqual(result["elapsed_ms"],0)
        for _,body in self.requests:
            sample=json.loads(body["messages"][1]["content"]);self.assertFalse(sample["private"])
            self.assertEqual(sample["items"][0]["messages"][0]["text"],"你好，这是虚构测试。")
            self.assertEqual(body["max_tokens"],200);self.assertFalse(body["stream"])
    def test_harness_missing_key_and_timeout_do_not_leak(self):
        import os
        from unittest.mock import patch
        cfg=model.settings({"endpoint":"local://harness","model":"fixture","provider":"harness"})
        self.assertEqual(model.probe(cfg)["code"],"harness")
        with patch.dict(os.environ,{model.KEY_ENV:""}):
            cfg=model.settings({"endpoint":"https://example.invalid/v1/chat/completions","model":"fixture"})
            self.assertEqual(model.probe(cfg)["code"],"missing_key")
        with patch.object(model.OpenAIModel,"complete",side_effect=model.ModelTimeout()):
            self.assertEqual(model.probe(model.settings(self.configuration()))["code"],"timeout")
        self.assertEqual(self.requests,[])
    def test_console_http_probe_requires_explicit_authorization_and_preserves_settings(self):
        from tempfile import TemporaryDirectory
        from pathlib import Path
        from urllib.request import Request,urlopen
        from urllib.error import HTTPError
        from phoneflow.console.__main__ import Desktop
        from phoneflow.assistant.scheduler import Scheduler
        with TemporaryDirectory() as tmp:
            work=Path(tmp);original=model.save_settings(work,{"endpoint":"local://harness","provider":"harness","model":"existing"})
            with Desktop(work,[],0) as desktop:
                thread=Thread(target=desktop.serve_forever,daemon=True);thread.start()
                def post(authorized):
                    body={"authorized":authorized,"configuration":self.configuration()}
                    req=Request(f"http://127.0.0.1:{desktop.server_port}/api/model-probe",data=json.dumps(body).encode(),headers={"Content-Type":"application/json","X-PhoneFlow":"console"})
                    with urlopen(req,timeout=15) as resp:return json.load(resp)
                try:
                    with self.assertRaises(HTTPError):post(False)
                    self.assertEqual(self.requests,[])
                    self.assertTrue(post(True)["ok"]);self.assertEqual(len(self.requests),1)
                    self.assertEqual(model.load_settings(work),original);self.assertEqual(Scheduler(work).list(),[])
                finally:desktop.shutdown();thread.join(3)
