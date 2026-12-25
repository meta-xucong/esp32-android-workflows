"""M22.2: beginner API setup, OS-bound secret and endpoint isolation."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from phoneflow.assistant import model
from phoneflow.console import plans
import test_m21_scheduler as fixtures
from test_m194 import TaskCase

class SetupTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.work=Path(self.tmp.name)
        self.cfg={"endpoint":"https://example.invalid/v1/","model":"fixture"}
        # Reversible test stand-in, deliberately not a usable encryption implementation.
        def fake(data,endpoint,*,decrypt=False):
            marker=("test:"+endpoint+":").encode()
            if decrypt:
                if not data.startswith(marker):raise model.ModelUnavailable("wrong scope")
                return data[len(marker):][::-1]
            return marker+data[::-1]
        self.protector=patch.object(model,"dpapi",side_effect=fake)
        self.protector.start();self.addCleanup(self.protector.stop)

    def test_base_url_and_full_url(self):
        for base in ("https://example.invalid","https://example.invalid/v1/","https://example.invalid/v1/chat/completions/"):
            self.assertEqual(model.settings({"endpoint":base,"model":"x"}).endpoint,
                             "https://example.invalid/v1/chat/completions")
        with self.assertRaises(ValueError):model.settings({"endpoint":"https://example.invalid/other","model":"x"})

    def test_saved_key_is_write_only_and_exactly_bound(self):
        saved=model.save_settings(self.work,self.cfg,api_key="fixture-secret-1234")
        raw=model.config_path(self.work).read_text(encoding="utf-8")
        self.assertNotIn("fixture-secret-1234",raw)
        self.assertNotIn("fixture-secret-1234",str(model.status(self.work)))
        self.assertEqual(model.status(self.work)["key_source"],"saved")
        self.assertEqual(model.create_provider(self.work,saved).key,"fixture-secret-1234")
        preserved=model.save_settings(self.work,{**self.cfg,"model":"new"})
        self.assertEqual(preserved.credential_revision,saved.credential_revision)
        self.assertEqual(model.configured_key(self.work,preserved),"fixture-secret-1234")
        with patch.dict(os.environ,{model.KEY_ENV:"old-environment-key"}):
            changed=model.save_settings(self.work,{"endpoint":"https://other.invalid/v1","model":"new"})
            self.assertFalse(model.status(self.work)["ready"])
            self.assertEqual(model.configured_key(self.work,changed),"")
            with self.assertRaises(model.ModelUnavailable):model.configured_key(self.work,saved)
        self.assertNotIn("protected_key",model.config_path(self.work).read_text(encoding="utf-8"))

    def test_clear_and_probe_never_reuse_key_for_different_service(self):
        original=model.save_settings(self.work,self.cfg,api_key="fixture-original")
        app=SimpleNamespace(work=self.work)
        with patch.object(model,"probe",return_value={"ok":True}) as probe:
            plans.probe(app,{"configuration":self.cfg,"authorized":True})
            self.assertEqual(probe.call_args.kwargs["key"],"fixture-original")
            plans.probe(app,{"configuration":{"endpoint":"https://other.invalid","model":"test"},"authorized":True})
            self.assertEqual(probe.call_args.kwargs["key"],"")
            plans.probe(app,{"configuration":self.cfg,"authorized":True,"api_key":"fixture-new"})
            self.assertEqual(probe.call_args.kwargs["key"],"fixture-new")
        self.assertEqual(model.load_settings(self.work),original)
        with patch.dict(os.environ,{model.KEY_ENV:"do-not-reuse"}):
            cleared=model.save_settings(self.work,self.cfg,clear_key=True)
            self.assertEqual(model.configured_key(self.work,cleared),"")
            self.assertFalse(model.status(self.work)["ready"])
        self.assertNotIn("protected_key",model.config_path(self.work).read_text(encoding="utf-8"))

    def test_new_remote_endpoint_requires_explicit_environment_reuse(self):
        app=SimpleNamespace(work=self.work)
        with patch.dict(os.environ,{model.KEY_ENV:"fixture-env"}),patch.object(model,"probe",return_value={"ok":True}) as probe:
            old=model.save_settings(self.work,self.cfg)
            self.assertEqual(model.configured_key(self.work,old),"fixture-env")
            new={"endpoint":"https://other.invalid","model":"fixture"}
            plans.probe(app,{"configuration":new,"authorized":True})
            self.assertEqual(probe.call_args.kwargs["key"],"")
            plans.probe(app,{"configuration":new,"authorized":True,"use_environment":True})
            self.assertEqual(probe.call_args.kwargs["key"],"fixture-env")
            changed=model.save_settings(self.work,new,use_environment=False)
            self.assertEqual(model.configured_key(self.work,changed),"")
            opt_in=model.save_settings(self.work,new,use_environment=True)
            self.assertEqual(model.configured_key(self.work,opt_in),"fixture-env")

    def test_key_error_leaves_previous_settings_unchanged(self):
        before=model.save_settings(self.work,self.cfg,api_key="fixture-first")
        with patch.object(model,"dpapi",side_effect=model.ModelUnavailable("not available")):
            with self.assertRaises(model.ModelUnavailable):model.save_settings(self.work,self.cfg,api_key="fixture-second")
        self.assertEqual(model.load_settings(self.work),before)
        for key in ("","invalid key","header\r\ninjected"):
            with self.assertRaises(ValueError):model.save_settings(self.work,self.cfg,api_key=key)

class CredentialPlanTests(TaskCase):
    setup_plan=fixtures.SchedulerTests.setup_plan
    def test_credential_revision_invalidates_already_enabled_plan(self):
        p=self.setup_plan()
        cfg={"endpoint":fixtures.CONFIG.endpoint,"model":"synthetic"}
        with patch.object(model,"dpapi",return_value=b"fixture ciphertext"):
            old=model.save_settings(self.work,cfg,api_key="fixture-a")
            self.sch.enable(p["id"],True,authorized=True,configuration=old)
            claimed=self.sch.claim()
            self.assertTrue(self.sch.configuration_valid(claimed))
            new=model.save_settings(self.work,cfg,api_key="fixture-b")
            self.assertNotEqual(old.credential_revision,new.credential_revision)
            self.assertFalse(self.sch.configuration_valid(claimed))
            self.sch.pause_changed_model()
            self.assertFalse(self.sch.get(p["id"])["enabled"])
            self.assertNotIn("fixture-a",json.dumps(self.sch.spec(p["id"])))
            self.assertNotIn("fixture ciphertext",json.dumps(self.sch.spec(p["id"])))

@unittest.skipUnless(os.name=="nt","Windows current-user DPAPI")
class RealWindowsProtectionTest(unittest.TestCase):
    def test_actual_console_and_model_transport_with_synthetic_key(self):
        from http.server import ThreadingHTTPServer,BaseHTTPRequestHandler
        from threading import Thread
        from urllib.request import Request,urlopen
        from phoneflow.console.__main__ import Desktop
        seen=[]
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*args):pass
            def do_POST(self):
                request=json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                seen.append((self.path,self.headers.get("Authorization"),request["model"]))
                decision={"choices":[{"message":{"content":json.dumps({"items":[{"number":1,"text":"mock reply"}]})}}]}
                raw=json.dumps(decision).encode()
                self.send_response(200);self.send_header("Content-Length",str(len(raw)));self.end_headers();self.wfile.write(raw)
        upstream=ThreadingHTTPServer(("127.0.0.1",0),Handler)
        worker=Thread(target=upstream.serve_forever,daemon=True);worker.start()
        self.addCleanup(upstream.server_close);self.addCleanup(worker.join,2);self.addCleanup(upstream.shutdown)
        key="synthetic-key-never-real"
        with tempfile.TemporaryDirectory() as tmp:
            work=Path(tmp)
            previous=model.save_settings(work,{"endpoint":"local://harness","provider":"harness","model":"existing"})
            cfg={"endpoint":f"http://127.0.0.1:{upstream.server_port}/v1","model":"fixture"}
            with Desktop(work,[],0) as desktop:
                t=Thread(target=desktop.serve_forever,daemon=True);t.start()
                def call(path,body=None):
                    request=Request(f"http://127.0.0.1:{desktop.server_port}/api/{path}",
                                    data=json.dumps(body).encode() if body is not None else None,
                                    headers={"Content-Type":"application/json","X-PhoneFlow":"console"})
                    with urlopen(request,timeout=15) as response:return json.load(response)
                try:
                    self.assertTrue(call("model-probe",{"configuration":cfg,"api_key":key,"authorized":True})["ok"])
                    self.assertEqual(model.load_settings(work),previous)
                    result=call("plans",{"op":"model","configuration":cfg,"api_key":key})
                    self.assertEqual(result["model"]["key_source"],"saved")
                    self.assertNotIn(key,str(result));self.assertNotIn(key,str(call("plans")))
                    self.assertTrue(call("model-probe",{"configuration":cfg,"authorized":True})["ok"])
                    self.assertEqual(len(seen),2)
                    self.assertTrue(all(item==("/v1/chat/completions","Bearer "+key,"fixture") for item in seen))
                    self.assertNotIn(key,model.config_path(work).read_text(encoding="utf-8"))
                    call("plans",{"op":"model","configuration":cfg,"clear_key":True})
                    self.assertEqual(call("plans")["model"]["key_source"],"none")
                finally:desktop.shutdown();t.join(3)

    def test_roundtrip_and_endpoint_mismatch(self):
        key=b"synthetic-dpapi-test-only"
        endpoint="https://fixture.invalid/v1/chat/completions"
        sealed=model.dpapi(key,endpoint)
        self.assertNotIn(key,sealed)
        self.assertEqual(model.dpapi(sealed,endpoint,decrypt=True),key)
        with self.assertRaises(model.ModelUnavailable):model.dpapi(sealed,"https://other.invalid",decrypt=True)

class OneShotWechatTests(unittest.TestCase):
    def test_one_shot_requires_scope_and_private_consent_and_leaves_draft_unchanged(self):
        from phoneflow.adapters import wechat_inbox as wx
        from phoneflow.console import one_shot,wechat_inbox as console
        from unittest.mock import Mock
        from console_device import fixture_phone
        from phoneflow.console.catalog import RequestError
        with tempfile.TemporaryDirectory() as tmp:
            work=Path(tmp);app,_=fixture_phone(self,work)
            body={"device":"test","name":"fixture","confirmed":True}
            console.save(app,{"device":"test","names":["fixture"]})
            ident,acct,name=console.selected(app,body)
            revision=wx.store_context(work,ident,acct,name,{"messages":[{"speaker":"customer","text":"虚构问题"}]})
            body.update(revision=revision,expected_draft=wx.get_context(work,ident,acct,name)["draft"])
            cfg={"endpoint":"local://harness","provider":"harness","model":"fixture"}
            model.save_settings(work,cfg)
            provider=Mock();provider.complete.return_value={"items":[{"number":1,"text":"测试建议","reply_kind":"general"}]}
            with patch.object(model,"create_provider",return_value=provider),patch.object(app,"_enqueue",side_effect=AssertionError("phone task")):
                with self.assertRaises(RequestError):one_shot.generate(app,body,private=True)
                provider.complete.assert_not_called()
                model.save_settings(work,{**cfg,"allow_private":True})
                self.assertEqual(one_shot.generate(app,body,private=True)["text"],"测试建议")
                self.assertTrue(provider.complete.call_args.args[0]["private"])
                self.assertNotIn("fixture",provider.complete.call_args.args[0]["items"][0])
                self.assertEqual(wx.get_context(work,ident,acct,name)["draft"],body["expected_draft"])
                from phoneflow.assistant import knowledge
                doc=knowledge.stage(work,"fixture-scope","发货","虚构",facts=[{"key":"发货时间","value":"星期四"}])
                knowledge.change(work,"fixture-scope",doc["id"],"confirm")
                provider.complete.reset_mock()
                provider.complete.side_effect=[{"items":[{"number":1,"fact":"发货时间"}]},
                    {"items":[{"number":1,"text":"星期四发货","reply_kind":"grounded"}]}]
                from phoneflow.assistant import reply_context
                from phoneflow.console.ai_settings import settings
                old=reply_context.for_alias(app,"test")
                reply_context.bind(work,settings(app,"test"),profile_name=old["profile_name"],knowledge_scope="fixture-scope",expected_revision=old["revision"])
                draft=one_shot.generate(app,body,private=True)
                self.assertEqual(provider.complete.call_count,2)
                self.assertEqual(draft["text"],"星期四发货")
                self.assertTrue(knowledge.references_valid(work,draft["knowledge_refs"]))
                self.assertEqual(wx.get_context(work,ident,acct,name)["draft"],body["expected_draft"])
