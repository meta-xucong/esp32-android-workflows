import json,subprocess,sys,time
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from threading import Thread
from test_m194 import TaskCase
from phoneflow.assistant import scheduler as s,model
from phoneflow.resident_keepalive import background_python

class ResidentWorker(TaskCase):
    def test_real_background_process_synthetic_loopback_model(self):
        self.make(policy="draft",limit=2)
        calls=[]
        class Fake(BaseHTTPRequestHandler):
            def log_message(self,*args):pass
            def do_POST(self):
                payload=json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                request=json.loads(payload["messages"][1]["content"])
                calls.append(request["phase"])
                output={"items":[({"number":r["number"],"choice":"candidate","reason":"test","priority":r["number"]}
                                  if request["phase"]=="discover" else {"number":r["number"],"text":"测试草稿"})
                                 for r in request["items"]]}
                raw=json.dumps({"choices":[{"message":{"content":json.dumps(output,ensure_ascii=False)}}]}).encode()
                self.send_response(200);self.send_header("Content-Length",str(len(raw)));self.end_headers();self.wfile.write(raw)
        http=ThreadingHTTPServer(("127.0.0.1",0),Fake);thread=Thread(target=http.serve_forever,daemon=True);thread.start()
        p=None
        try:
            config=model.save_settings(self.work,{"endpoint":f"http://127.0.0.1:{http.server_port}/v1/chat/completions","model":"fake"})
            scheduler=s.Scheduler(self.work)
            plan=scheduler.create({"task":self.task["id"],"max_items":20,"seconds":40})
            scheduler.enable(plan["id"],True,authorized=True,configuration=config)
            exe,flags=background_python()
            p=subprocess.Popen([exe,"-B","-m","phoneflow.assistant_worker","--work-dir",str(self.work)],stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,**flags)
            until=time.monotonic()+12
            while time.monotonic()<until and scheduler.get(plan["id"])["enabled"]:time.sleep(.25)
            self.assertEqual(scheduler.get(plan["id"])["state"],"completed")
            self.assertEqual(calls,["discover","draft"])
            self.assertEqual(self.read("show")["phase"],"review")
            p.wait(16)
        finally:
            if p is not None and p.poll() is None:p.terminate();p.wait(6)
            http.shutdown();http.server_close();thread.join(2)
