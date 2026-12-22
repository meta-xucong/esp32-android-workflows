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
