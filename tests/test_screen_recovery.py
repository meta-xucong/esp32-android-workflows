import json
import tempfile
import time
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from threading import Thread
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from unittest.mock import Mock,patch
from phoneflow.assistant import screen_recovery as r,model,harness
from phoneflow.device.android import LayoutUnavailable
from phoneflow.device.commands import Control,PhoneCallActive
from phoneflow.publishing import TargetUnavailable
from phoneflow.runner import Runner,Action

P=r.PACKAGES["xhs"]
LATER="\u7a0d\u540e\u518d\u8bf4"


def page(words,point=200,editor=False):
    tree=ET.Element("hierarchy")
    root=ET.SubElement(tree,"node",{"package":P,"bounds":"[0,0][1000,2000]"})
    for i,word in enumerate(words):
        ET.SubElement(root,"node",{"package":P,"class":"android.widget.TextView","text":word,
            "clickable":"true","enabled":"true","bounds":f"[{point},{100+i*150}][{point+200},{200+i*150}]"})
    if editor:ET.SubElement(root,"node",{"package":P,"class":"android.widget.EditText","bounds":"[0,1500][800,1600]"})
    return tree


class Phone:
    def __init__(self,*trees):
        self.pages=iter(trees);self.control=Control(run_timeout=90);self.taps=[];self.keys=[]
    def guard_call(self,**kw):pass
    def require_focus(self,package):assert package==P
    def layout(self,**kw):return next(self.pages)
    def tap(self,*pt):self.taps.append(pt)
    def key(self,key):self.keys.append(key)
    def pause(self,_):pass


def answer(choice,label=None):
    item={"number":1,"choice":choice,"reason":"test"}
    if label is not None:item["label"]=label
    return {"items":[item]}


class RecoveryTests(unittest.TestCase):
    def run_case(self,p,choice,label=None,error=None):
        provider=Mock();provider.complete.return_value=answer(choice,label)
        cap=Mock(return_value="data:image/jpeg;base64,ZmFrZQ==")
        recover=r.ScreenRecovery(p,Path("."),provider=provider,capture=cap)
        result=recover("xhs.forward",error or LayoutUnavailable())
        return result,provider,cap,recover

    def test_known_upgrade_no_ai_and_one_action(self):
        p=Phone(page(sorted(r.UPGRADE)),page(sorted(r.UPGRADE)))
        result,provider,cap,recover=self.run_case(p,"hold")
        self.assertTrue(result);self.assertEqual(len(p.taps),1)
        cap.assert_not_called();provider.complete.assert_not_called()
        self.assertFalse(recover("xhs.forward",LayoutUnavailable()))

    def test_unknown_dismiss_only_fresh_exact_candidate(self):
        p=Phone(page([LATER]),page([LATER]))
        result,provider,cap,_=self.run_case(p,"dismiss",LATER)
        self.assertTrue(result);self.assertEqual(p.taps,[(300,150)])
        req=provider.complete.call_args.args[0]
        self.assertEqual(req["phase"],"screen_recovery")
        self.assertTrue(req["private"]);self.assertIn("image",req)
        p=Phone(page([LATER]),page([LATER],point=400))
        self.assertFalse(self.run_case(p,"dismiss",LATER)[0]);self.assertFalse(p.taps)

    def test_model_no_arbitrary_click_or_back_when_editing(self):
        p=Phone(page([LATER]),page([LATER]))
        self.assertFalse(self.run_case(p,"dismiss","send")[0]);self.assertFalse(p.taps)
        p=Phone(page(["other"],editor=True),page(["other"],editor=True))
        self.assertFalse(self.run_case(p,"back")[0]);self.assertFalse(p.keys)
        p=Phone(page(["other"]),page(["other"]))
        self.assertTrue(self.run_case(p,"back")[0]);self.assertEqual(p.keys,["BACK"])

    def test_hold_no_gestures_and_privacy_gate(self):
        p=Phone(page(["other"]))
        self.assertFalse(self.run_case(p,"hold")[0]);self.assertFalse(p.taps)
        p=Phone(page(["other"]))
        cap=Mock()
        with patch.object(model,"load_settings",return_value=model.Settings("local://harness","test",provider="harness")):
            self.assertFalse(r.ScreenRecovery(p,Path("."),capture=cap)("xhs.forward",LayoutUnavailable()))
        cap.assert_not_called()

    def test_call_active_no_model_and_normal_error(self):
        p=Phone();p.guard_call=Mock(side_effect=PhoneCallActive())
        provider=Mock();recover=r.ScreenRecovery(p,Path("."),provider=provider,capture=Mock())
        with self.assertRaises(PhoneCallActive):recover("xhs.forward",LayoutUnavailable())
        provider.complete.assert_not_called()
        self.assertFalse(recover("xhs.forward",ValueError()))

    def test_runner_only_retries_failed_preparation(self):
        runner=object.__new__(Runner);runner.control=Control();runner.recover_screen=Mock(return_value=True)
        dispatch=Mock();execute=Mock(side_effect=[TargetUnavailable(),dispatch])
        action=Action(execute,device=True,publish=True)
        fn=runner.invoke({"action":"xhs.forward"},action,None,{})
        self.assertIs(fn,dispatch);dispatch.assert_not_called()
        self.assertEqual(execute.call_count,2);runner.recover_screen.assert_called_once()
        runner.recover_screen.reset_mock()
        self.assertEqual(runner.invoke({"action":"xhs.read"},Action(lambda ctx:{"status":"ok"},device=True),None,{}),{"status":"ok"})
        runner.recover_screen.assert_not_called()

    def test_visual_wait_releases_lock_and_rechecks_full_screen(self):
        p=Phone(page([LATER,"old"]),page([LATER,"changed"]))
        events=[]
        lease=Mock()
        lease.release.side_effect=lambda:events.append("release")
        lease.acquire.side_effect=lambda c:events.append("acquire")
        provider=Mock()
        def complete(*args):
            events.append("model")
            return answer("dismiss",LATER)
        provider.complete.side_effect=complete
        recovery=r.ScreenRecovery(p,Path("."),provider=provider,capture=lambda *_:"data:image/jpeg;base64,ZmFrZQ==",foreground=lease)
        self.assertFalse(recovery("xhs.forward",LayoutUnavailable()))
        self.assertEqual(events,["release","model","acquire"])
        self.assertFalse(p.taps)

    def test_wechat_customer_recovery_never_dismisses_existing_owner_keyboard(self):
        from phoneflow.device.commands import PhoneOwnerActive
        p=Mock();p.control=Control(run_timeout=90);p.keyboard_visible.return_value=True
        provider=Mock();cap=Mock()
        with self.assertRaises(PhoneOwnerActive):r.ScreenRecovery(p,Path("."),provider=provider,capture=cap)("wechat.inbox_scan",LayoutUnavailable())
        p.key.assert_not_called();p.tap.assert_not_called();cap.assert_not_called();provider.complete.assert_not_called()

    def test_keyboard_dismiss_only_when_visible_and_same_activity(self):
        p=Phone(page(["editor"],editor=True))
        p.keyboard_visible=Mock(side_effect=[True,True,False])
        p.focused_component=Mock(return_value=(b"0",b"Chat"))
        result,provider,cap,recover=self.run_case(p,"hold")
        self.assertTrue(result);self.assertEqual(p.keys,["BACK"])
        self.assertEqual(p.control.metrics["screen_keyboard_recoveries"],1)
        provider.complete.assert_not_called();cap.assert_not_called()
        self.assertFalse(recover("xhs.forward",LayoutUnavailable()))

    def test_keyboard_uncertain_transition_never_replays(self):
        p=Phone(page(["editor"],editor=True))
        p.keyboard_visible=Mock(side_effect=[True,False])
        p.focused_component=Mock(return_value=(b"0",b"Chat"))
        result,provider,cap,_=self.run_case(p,"hold")
        self.assertFalse(result);self.assertFalse(p.keys)
        provider.complete.assert_not_called()
        p=Phone(page(["editor"],editor=True))
        p.keyboard_visible=Mock(side_effect=[True,True,False])
        p.focused_component=Mock(side_effect=[(b"0",b"Chat"),(b"0",b"Chat"),(b"0",b"Other")])
        self.assertFalse(self.run_case(p,"hold")[0]);self.assertEqual(p.keys,["BACK"])
        self.assertEqual(p.control.metrics["screen_keyboard_recoveries"],0)

    def test_keyboard_failure_after_key_never_repeats_same_recovery(self):
        p=Phone(page(["editor"],editor=True))
        p.keyboard_visible=Mock(side_effect=[True,True])
        p.focused_component=Mock(side_effect=[(b"0",b"Chat"),(b"0",b"Chat"),LayoutUnavailable()])
        result,provider,cap,recovery=self.run_case(p,"hold")
        self.assertFalse(result);self.assertEqual(p.keys,["BACK"])
        self.assertFalse(recovery("xhs.forward",LayoutUnavailable()))
        self.assertEqual(p.keys,["BACK"])

    def test_wechat_unsupported_only_explicit_marker_recovers(self):
        from phoneflow.runner import RecoverableLayout
        runner=object.__new__(Runner);runner.control=Control();runner.recover_screen=Mock(return_value=True)
        execute=Mock(side_effect=[RecoverableLayout(count=0,unsupported=1),{"count":2}])
        action=Action(execute,device=True,retry_safe=False)
        outcome=runner.invoke({"action":"wechat.inbox_scan"},action,None,{})
        self.assertEqual(outcome,{"count":2});self.assertEqual(execute.call_count,2)
        self.assertIsInstance(runner.recover_screen.call_args.args[1],LayoutUnavailable)
        self.assertEqual(runner.control.metrics["screen_resume_completed"],1)
        execute=Mock(return_value=RecoverableLayout(count=0,unsupported=1))
        self.assertEqual(runner.invoke({"action":"wechat.inbox_context"},Action(execute,device=True,retry_safe=False),None,{}),{"count":0,"unsupported":1})
        self.assertEqual(execute.call_count,2)
        self.assertEqual(runner.control.metrics["screen_resume_failed"],1)
        runner.recover_screen.reset_mock()
        execute=Mock(return_value={"count":0,"unsupported":1})
        runner.invoke({"action":"wechat.inbox_context"},Action(execute,device=True,retry_safe=False),None,{})
        runner.recover_screen.assert_not_called()

    def test_harness_roundtrip_scrubs_request(self):
        with tempfile.TemporaryDirectory() as tmp:
            work=Path(tmp);config=model.Settings("local://harness","test",allow_private=True,provider="harness")
            req={"phase":"screen_recovery","private":True,"image":"data:image/jpeg;base64,ZmFrZQ==","items":[{"number":1}]}
            results=[]
            worker=Thread(target=lambda:results.append(harness.HarnessModel(work,config).complete(req,time.monotonic()+8)))
            worker.start()
            for _ in range(40):
                if pending:=harness.pending(work):break
                time.sleep(.05)
            self.assertTrue(pending)
            ident=pending[0]["id"]
            self.assertEqual(harness.read(work,ident)["request"]["image"],req["image"])
            harness.respond(work,ident,answer("hold"));worker.join(4)
            self.assertEqual(results,[answer("hold")])
            with harness.database(work) as db:
                row=db.execute("SELECT state,payload,response FROM requests WHERE id=?",(ident,)).fetchone()
                self.assertEqual(tuple(row),("consumed","{}",None))

    def test_real_http_multimodal_and_strict_response(self):
        captured=[]
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*a):pass
            def do_POST(self):
                obj=json.loads(self.rfile.read(int(self.headers["Content-Length"])));captured.append(obj)
                raw=json.dumps({"choices":[{"message":{"content":json.dumps(answer("hold"))}}]}).encode()
                self.send_response(200);self.send_header("Content-Length",str(len(raw)));self.end_headers();self.wfile.write(raw)
        with ThreadingHTTPServer(("127.0.0.1",0),Handler) as server:
            worker=Thread(target=server.serve_forever,daemon=True);worker.start()
            try:
                config=model.settings({"endpoint":f"http://127.0.0.1:{server.server_port}","model":"mock","allow_private":True})
                req={"phase":"screen_recovery","private":True,"image":"data:image/jpeg;base64,ZmFrZQ==","items":[{"number":1}]}
                self.assertEqual(model.OpenAIModel(config).complete(req,time.monotonic()+8),answer("hold"))
                self.assertEqual(captured[0]["messages"][1]["content"][1]["image_url"]["url"],req["image"])
                self.assertNotIn("image",json.loads(captured[0]["messages"][1]["content"][0]["text"]))
            finally:server.shutdown();worker.join(2)
        for invalid in (answer("send"),answer("dismiss"),{"items":[{"number":1,"choice":"hold","reason":"x","command":"tap"}]}):
            with self.assertRaises(model.ModelInvalid):model.validate(invalid,"screen_recovery",{1})

if __name__=="__main__":unittest.main()
